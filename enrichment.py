"""Read-only position correlation and optional local CSV registry.
Never creates or feeds synthetic ADS-B / MLAT messages.
"""
import csv
import http.client
import json
import math
import re
import time
import urllib.parse
from pathlib import Path
from geometry import range_bearing

ICAO=re.compile(r'^[0-9a-f]{6}$')

def finite(v):
    try:return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)
    except OverflowError:return False

def registry_load(path):
    out={}
    with Path(path).open(encoding='utf-8-sig',newline='') as f:
        for r in csv.DictReader(f):
            key=(r.get('icao') or r.get('hex') or '').strip().lower()
            if ICAO.fullmatch(key):
                out[key]={k:str(r.get(k) or '')[:120] for k in ('registration','type','operator')}
    return out

def parse_positions(doc,max_age,now=None,provider=None):
    now=time.time() if now is None else now
    if not isinstance(doc,dict):raise ValueError('Expected a JSON object')
    source_time=doc.get('now')
    if not finite(source_time):raise ValueError('Position source requires a current now timestamp')
    if source_time>1e12:source_time/=1000
    if abs(now-source_time)>max_age:raise ValueError('Position source timestamp is stale')
    rows=doc.get('aircraft',doc.get('ac'))
    if not isinstance(rows,list):raise ValueError('Expected readsb aircraft JSON')
    out={}
    for r in rows:
        if not isinstance(r,dict):continue
        key=str(r.get('hex','')).lower()
        lat,lon,age=r.get('lat'),r.get('lon'),r.get('seen_pos')
        if not ICAO.fullmatch(key) or not all(finite(v) for v in (lat,lon,age)) or not -90<=lat<=90 or not -180<=lon<=180 or age<0 or age+max(0,now-source_time)>max_age:continue
        markers=r.get('mlat')
        kind='Feeder MLAT' if r.get('type')=='mlat' or (isinstance(markers,list) and any(x in ('lat','lon') for x in markers)) else 'Feeder position'
        if provider:
            # Distinguish network-derived positions from local RF telemetry.
            kind=provider+(' MLAT' if kind=='Feeder MLAT' else ' ADS-B' if r.get('type')=='adsb_icao' else ' position')
        out[key]={'lat':lat,'lon':lon,'ts':source_time-age,'source':kind,
                  'altitude':r.get('alt_baro') if finite(r.get('alt_baro')) or r.get('alt_baro')=='ground' else r.get('altitude') if finite(r.get('altitude')) else None,
                  'registration':str(r.get('r') or '')[:120],'type':str(r.get('t') or '')[:120]}
    return out

def fetch(url,max_age):
    u=urllib.parse.urlsplit(url)
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or u.fragment:
        raise ValueError('An explicit HTTP(S) URL without embedded credentials is required')
    conn=(http.client.HTTPSConnection if u.scheme=='https' else http.client.HTTPConnection)(u.hostname,u.port,timeout=4)
    try:
        conn.request('GET',(u.path or '/')+('?' + u.query if u.query else ''),headers={'Accept':'application/json','Connection':'close'})
        with conn.getresponse() as r:
            if r.status!=200:raise OSError(f'Position source HTTP {r.status}; redirects not followed')
            data=r.read(8*1024*1024+1)
            if len(data)>8*1024*1024:raise ValueError('Position source exceeded 8 MiB')
            return parse_positions(json.loads(data),max_age)
    finally:conn.close()

def correlate(aa,bb,external,site,registry,now,max_age):
    """Only add a separate correlated distance for a locally observed ICAO."""
    observed=(aa,bb)
    key=(aa or bb)['hex']
    result={'registry':registry.get(key,{}),'correlated_ranges_nm':[None,None],
            'correlated_sources':[None,None],'correlated_age_seconds':[None,None]}
    if not ICAO.fullmatch(key) or site['latitude'] is None:return result
    ext=external.get(key)
    for i,row in enumerate(observed):
        if row is None or row.get('range_nm') is not None:continue
        other=observed[1-i]
        pos=None
        if other and other.get('range_nm') is not None and finite(other.get('pos_ts')) and 0<=now-other['pos_ts']<=max_age:
            pos={'lat':other['lat'],'lon':other['lon'],'source':f'RX{2-i} ADS-B','ts':other['pos_ts']}
        elif ext and 0<=now-ext['ts']<=max_age:pos=ext
        if pos:
            distance,_=range_bearing(site['latitude'],site['longitude'],pos['lat'],pos['lon'])
            if distance<=500:
                result['correlated_ranges_nm'][i]=round(distance,2)
                result['correlated_sources'][i]=pos['source']
                result['correlated_age_seconds'][i]=round(now-pos['ts'],1)
    if ext and 0<=now-ext['ts']<=max_age and not result['registry']:
        result['registry']={'registration':ext.get('registration',''),'type':ext.get('type','')}
    return result
