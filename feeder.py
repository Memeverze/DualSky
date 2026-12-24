"""Read-only ADSB.im / readsb companion, never a feeder or MLAT input."""
import http.client
import ipaddress
import json
import math
import re
import time
from urllib.parse import urlsplit

DEFAULT = {'enabled': False, 'url': 'http://127.0.0.1/tar1090', 'interval_seconds': 30}
LAN = tuple(ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','127.0.0.0/8'))
MAX_BODY = 4 * 1024 * 1024
HEX = re.compile(r'[0-9a-f]{6}\Z')

def endpoint(url):
    if not isinstance(url,str) or len(url)>250: raise ValueError('Invalid feeder URL')
    try:
        u=urlsplit(url)
        ip=ipaddress.IPv4Address(u.hostname or '')
        port=u.port or 80
    except (ValueError,TypeError) as exc: raise ValueError('Feeder URL must use a private IPv4 address') from exc
    if (u.scheme!='http' or not any(ip in net for net in LAN) or u.username is not None
        or u.password is not None or u.query or u.fragment or not 1<=port<=65535
        or not re.fullmatch(r'(/[A-Za-z0-9_-]+)*/?',u.path)):
        raise ValueError('Use a LAN HTTP URL such as http://10.0.0.43/tar1090 (no credentials, query or redirects)')
    return str(ip),port,u.path.rstrip('/')

def validate_feeder(cfg):
    f=cfg.setdefault('feeder',{})
    for k,v in DEFAULT.items(): f.setdefault(k,v)
    if type(f['enabled']) is not bool: raise ValueError('Feeder enabled must be boolean')
    endpoint(f['url'])
    if type(f['interval_seconds']) is not int or not 15<=f['interval_seconds']<=300:
        raise ValueError('Feeder poll interval must be 15–300 seconds')
    return cfg

def get_json(url, name):
    if name not in ('aircraft','receiver','stats'): raise ValueError('Unknown feeder endpoint')
    host,port,path=endpoint(url)
    c=http.client.HTTPConnection(host,port,timeout=2)
    try:
        c.request('GET',path+'/data/'+name+'.json',headers={'Accept':'application/json','Connection':'close'})
        r=c.getresponse()
        if r.status!=200: raise OSError(f'{name}.json HTTP {r.status}')
        deadline=time.monotonic()+3
        pieces=[];size=0
        while True:
            if time.monotonic()>deadline: raise OSError('Feeder response timeout')
            chunk=r.read1(min(65536,MAX_BODY+1-size))
            if not chunk: break
            pieces.append(chunk);size+=len(chunk)
            if size>MAX_BODY: raise OSError('Feeder response exceeds 4 MiB')
        doc=json.loads(b''.join(pieces))
        if not isinstance(doc,dict): raise ValueError('Expected JSON object')
        return doc
    finally: c.close()

def finite(value):
    try:return type(value) in (int,float) and math.isfinite(value)
    except OverflowError:return False

def poll(url, fetch=get_json, now=None):
    now=time.time() if now is None else now
    docs={};errors={}
    for key in ('aircraft','receiver','stats'):
        try:docs[key]=fetch(url,key)
        except (OSError,ValueError,http.client.HTTPException,TypeError) as exc:errors[key]=str(exc)[:200]
    d=docs.get('aircraft',{})
    rows=d.get('aircraft',[])
    if not isinstance(rows,list):
        errors['aircraft']='Invalid aircraft array';rows=[]
    stamp=d.get('now')
    age=round(now-stamp,1) if finite(stamp) else None
    active=set();mlat=set();pos=set()
    for a in rows[:50000]:
        if not isinstance(a,dict):continue
        h=str(a.get('hex','')).lower()
        if not HEX.fullmatch(h) or not finite(a.get('seen')) or not 0<=a['seen']<=60:continue
        active.add(h)
        if finite(a.get('lat')) and finite(a.get('lon')) and -90<=a['lat']<=90 and -180<=a['lon']<=180 and finite(a.get('seen_pos')) and 0<=a['seen_pos']<=60:
            pos.add(h)
            source=a.get('mlat')
            if a.get('type')=='mlat' or isinstance(source,list) and ('lat' in source or 'lon' in source):
                mlat.add(h)
    receiver=docs.get('receiver',{})
    stats=docs.get('stats',{})
    latest=stats.get('last1min',{})
    if not isinstance(latest,dict):latest={}
    messages=latest.get('messages')
    fresh='aircraft' in docs and 'aircraft' not in errors and age is not None and -10<=age<=120
    return {'updated':now,'state':'online' if fresh and not errors else 'partial' if fresh else 'stale' if 'aircraft' in docs and 'aircraft' not in errors else 'unreachable',
            'age_seconds':age,'aircraft':len(active) if fresh else None,'positions':len(pos) if fresh else None,
            'mlat_positions':len(mlat) if fresh else None,'version':str(receiver.get('version','Unknown'))[:120],
            'messages_last_minute':messages if finite(messages) and messages>=0 else None,
            'errors':errors,'hexes':sorted(active) if fresh else []}

def compare(doc, settings, local_hexes, now=None):
    now=time.time() if now is None else now
    if not settings['enabled']:return {'state':'disabled'}
    if not doc:return {'state':'waiting'}
    result={k:v for k,v in doc.items() if k!='hexes'}
    if now-doc['updated']>max(120,settings['interval_seconds']*3):
        result.update(state='stale',aircraft=None,positions=None,mlat_positions=None,messages_last_minute=None)
    if result['state'] in ('online','partial'):
        remote=set(doc['hexes']);local=set(h for h in local_hexes if HEX.fullmatch(h))
        result.update(shared=len(remote&local),local_only=len(local-remote),feeder_only=len(remote-local))
    return result
