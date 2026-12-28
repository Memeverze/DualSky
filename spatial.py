"""Private, bounded, read-only spatial analytics. Never imports RF output code.

One observation per ICAO per 30-second sample, not messages or unique flights.
The freshest local position is the shared spatial anchor; external positions
only supply anchors when no recent local position is available.
"""
import collections
from contextlib import closing
import gzip
import hashlib
import json
import math
from pathlib import Path
import queue
import sqlite3
import threading
import time

from enrichment import ICAO, finite, parse_positions
from geometry import range_bearing, sectors

STEP=30
HOUR=3600
RING_NM=10
MAX_RANGE=500
MAX_TRACKS=5000
DEFAULT={'enabled':True,'days':14,'max_mib':256}
PROFILES=('full','eco','standby')
SOURCES=('local','feeder_position','feeder_mlat','adsbfi_adsb','adsbfi_mlat','adsbfi_other',
         'adsblol_adsb','adsblol_mlat','adsblol_other','airplanes_adsb','airplanes_mlat','airplanes_other',
         'reference_live','reference_history')
METRICS=('union_n','rx1','rx2','both','direct1','direct2','reference',
         'rssi1_sum','rssi1_n','rssi2_sum','rssi2_n','snr1_sum','snr1_n','snr2_sum','snr2_n')

def validate_spatial(cfg):
    s=cfg.setdefault('spatial',{})
    if not isinstance(s,dict) or set(s)-set(DEFAULT):raise ValueError('Invalid spatial settings.')
    for k,v in DEFAULT.items():s.setdefault(k,v)
    if type(s['enabled']) is not bool or type(s['days']) is not int or not 1<=s['days']<=30 or type(s['max_mib']) is not int or not 32<=s['max_mib']<=1024:
        raise ValueError('Spatial retention must be 1–30 days and cap 32–1024 MiB.')
    return cfg

def site_key(site,identities):
    if not isinstance(site,dict) or not finite(site.get('latitude')) or not finite(site.get('longitude')) or not -90<=site['latitude']<=90 or not -180<=site['longitude']<=180:
        return None
    # Do not store station coordinates/USB serials in analytics DB.
    encoded=json.dumps([float(site['latitude']),float(site['longitude']),identities],sort_keys=True,separators=(',',':'))
    return hashlib.sha256(encoded.encode()).hexdigest()[:32]

def source_key(source):
    if source=='Feeder MLAT':return 'feeder_mlat'
    if source=='Feeder position':return 'feeder_position'
    for prefix,name in (('adsb.fi','adsbfi'),('adsb.lol','adsblol'),('Airplanes.live','airplanes')):
        if source==prefix+' ADS-B':return name+'_adsb'
        if source==prefix+' MLAT':return name+'_mlat'
        if source==prefix+' position':return name+'_other'
    return None

def altitude_bin(alt):
    if alt=='ground':return 1
    if not finite(alt):return 0
    return 1 if alt<10000 else 2 if alt<20000 else 3 if alt<30000 else 4

def cell(site,pos):
    lat,lon=pos.get('lat'),pos.get('lon')
    if not finite(lat) or not finite(lon) or not -90<=lat<=90 or not -180<=lon<=180:return None
    d,b=range_bearing(site['latitude'],site['longitude'],lat,lon)
    if not 0<=d<=MAX_RANGE:return None
    return sectors(b),min(MAX_RANGE//RING_NM-1,int(d//RING_NM))

def valid_position(row,now,max_age,local=False):
    if not row:return False
    ts=row.get('pos_ts' if local else 'ts')
    return finite(ts) and 0<=now-ts<=max_age and finite(row.get('lat')) and finite(row.get('lon'))

def build_sample(site,identities,receivers,external,now,max_age=30):
    """Use decoded aircraft snapshots only; no candidate-only ICAOs."""
    key=site_key(site,identities)
    if not key:return None
    eligible=[];available=[];profiles=[];truncated=0
    for rx in receivers[:2]:
        age=rx.get('http_age')
        healthy=rx.get('state') in ('online','silent') and rx.get('identity_verified') is True and finite(age) and 0<=age<=10
        available.append(int(healthy))
        profiles.append(rx.get('profile') if rx.get('profile') in PROFILES else 'unknown')
        observed={}
        if healthy:
            rows=rx.get('aircraft_data',{})
            truncated+=max(0,len(rows)-MAX_TRACKS)
            for i,(icao,row) in enumerate(rows.items()):
                if i>=MAX_TRACKS:break
                if not ICAO.fullmatch(icao) or icao in ('000000','ffffff') or not finite(row.get('seen')) or not 0<=row['seen']+age<=max_age or not finite(row.get('messages')) or row['messages']<2:continue
                observed[icao]=row
        eligible.append(observed)
    while len(eligible)<2:eligible.append({});available.append(0);profiles.append('unknown')
    phase='full' if all(available) and profiles==['full','full'] else 'other'
    cells=collections.defaultdict(lambda:[0]*len(METRICS))
    count=collections.Counter()
    for icao in set(eligible[0])|set(eligible[1]):
        pair=[e.get(icao) for e in eligible];count['observed']+=1
        direct=[r if valid_position(r,now,max_age,True) and r.get('range_nm') is not None else None for r in pair]
        choices=[r for r in direct if r and cell(site,r) is not None]
        if choices:
            pos=max(choices,key=lambda r:r['pos_ts']);source='local'
        else:
            pos=external.get(icao);source=source_key(pos.get('source')) if pos else None
            if not source or not valid_position(pos,now,max_age):continue
        location=cell(site,pos)
        if location is None:continue
        # Only use local altitude when observed; avoid network-derived telemetry
        # being counted as locally decoded altitude.
        altitude=next((r.get('altitude') for r in sorted((r for r in pair if r),key=lambda r:r['seen']) if altitude_bin(r.get('altitude'))),None)
        k=(source,altitude_bin(altitude),*location)
        v=cells[k];v[0]+=1;count['mapped']+=1
        for i,r in enumerate(pair):
            if not r:continue
            v[1+i]+=1
            # The anchor is shared; flag direct evidence only when that RX's
            # own recent position falls in the same sector/range cell.
            if direct[i] and cell(site,direct[i])==location:v[4+i]+=1
            rssi=r.get('rssi')
            if finite(rssi) and -160<=rssi<=20:
                base=7+i*2;v[base]+=rssi;v[base+1]+=1
                noise=receivers[i].get('noise')
                if finite(noise) and -160<=noise<=20:
                    base=11+i*2;v[base]+=rssi-noise;v[base+1]+=1
        if pair[0] and pair[1]:v[3]+=1
    # Feeder positions are a second, explicitly non-independent layer.
    truncated+=max(0,len(external)-MAX_TRACKS)
    for i,(icao,row) in enumerate(external.items()):
        if i>=MAX_TRACKS:break
        if source_key(row.get('source')) not in ('feeder_position','feeder_mlat') or not valid_position(row,now,max_age):continue
        location=cell(site,row)
        if location is None:continue
        cells[('reference_live',altitude_bin(row.get('altitude')),*location)][6]+=1;count['reference']+=1
    return {'epoch':key,'slot':int(now//STEP)*STEP,'phase':phase,'cells':dict(cells),
            'available':available,'observed':count['observed'],'mapped':count['mapped'],'reference':count['reference'],'truncated':truncated}

def history_sample(site,identities,doc,max_age=30,now=None):
    """Structured readsb history_N.json snapshot, not version-dependent heatmap.bin."""
    t=doc.get('now') if isinstance(doc,dict) else None
    if not finite(t):raise ValueError('Missing snapshot timestamp.')
    if t>1e12:t/=1000
    now=time.time() if now is None else now
    if not now-30*86400<=t<=now+STEP:raise ValueError('Snapshot is outside supported history.')
    key=site_key(site,identities)
    if not key:raise ValueError('Set station coordinates first.')
    positions=parse_positions(doc,max_age,t)
    if len(positions)>MAX_TRACKS:raise ValueError('Snapshot has too many positions.')
    cells=collections.defaultdict(lambda:[0]*len(METRICS))
    for row in positions.values():
        location=cell(site,row)
        if location is not None:cells[('reference_history',altitude_bin(row.get('altitude')),*location)][6]+=1
    return {'epoch':key,'slot':int(t//STEP)*STEP,'phase':'history','cells':dict(cells),
            'available':[0,0],'observed':0,'mapped':0,'reference':sum(v[6] for v in cells.values()),'truncated':0}

def read_snapshot(path):
    path=Path(path)
    if not path.is_file():raise ValueError('Snapshot file missing.')
    with (gzip.open(path,'rb') if path.suffix=='.gz' else path.open('rb')) as f:
        data=f.read(8*1024*1024+1)
    if len(data)>8*1024*1024:raise ValueError('Snapshot exceeds 8 MiB uncompressed.')
    return json.loads(data)

class SpatialStore:
    def __init__(self,directory,settings=None):
        self.path=Path(directory)/'spatial.sqlite3'
        self.settings=dict(settings or DEFAULT)
        self.queue=queue.Queue(maxsize=4);self.stop=threading.Event();self.thread=None
        self.lock=threading.Lock();self.error=None;self.last=None;self.dropped=0;self.recorded=0
        self.next_cleanup=0
        try:
            with closing(self.connect()) as c,c:
                c.execute('PRAGMA journal_mode=WAL')
                c.execute('''CREATE TABLE IF NOT EXISTS scans(epoch TEXT,slot INTEGER,phase TEXT,rx1 INTEGER,rx2 INTEGER,observed INTEGER,mapped INTEGER,reference INTEGER,truncated INTEGER,PRIMARY KEY(epoch,slot,phase)) WITHOUT ROWID''')
                c.execute('''CREATE TABLE IF NOT EXISTS cells(epoch TEXT,bucket INTEGER,phase TEXT,source TEXT,alt INTEGER,sector INTEGER,ring INTEGER,'''+','.join(k+' REAL NOT NULL' for k in METRICS)+''',PRIMARY KEY(epoch,bucket,phase,source,alt,sector,ring)) WITHOUT ROWID''')
                c.execute('CREATE INDEX IF NOT EXISTS scans_retention ON scans(slot)')
                c.execute('CREATE INDEX IF NOT EXISTS cells_retention ON cells(bucket)')
        except (OSError,sqlite3.Error):self.error='Spatial database unavailable; RF operation unaffected.'

    def connect(self):
        c=sqlite3.connect(self.path,timeout=.5)
        try:
            c.execute('PRAGMA busy_timeout=500')
            c.execute('PRAGMA wal_autocheckpoint=200')
            c.execute('PRAGMA journal_size_limit=8388608')
            page=c.execute('PRAGMA page_size').fetchone()[0]
            c.execute('PRAGMA max_page_count='+str(max(1,self.settings['max_mib']*1024*1024//page)))
            return c
        except Exception:c.close();raise

    def start(self):
        if not self.thread:
            self.thread=threading.Thread(target=self.run,daemon=True,name='spatial-store');self.thread.start()

    def offer(self,site,identities,receivers,external,now,max_age):
        if not self.settings['enabled'] or not site_key(site,identities):return
        try:self.queue.put_nowait((site,identities,receivers,external,now,max_age))
        except queue.Full:
            with self.lock:self.dropped+=1

    def cleanup(self,c,now):
        cutoff=int((now-self.settings['days']*86400)//HOUR)*HOUR
        c.execute('DELETE FROM scans WHERE slot<?',(cutoff,))
        c.execute('DELETE FROM cells WHERE bucket<?',(cutoff,))
        c.commit()
        self.next_cleanup=now+300

    def run(self):
        while not self.stop.is_set() or not self.queue.empty():
            try:args=self.queue.get(timeout=.25)
            except queue.Empty:
                if self.path.is_file() and time.time()>=self.next_cleanup:
                    try:
                        with closing(self.connect()) as c:self.cleanup(c,time.time())
                    except (OSError,sqlite3.Error):
                        self.next_cleanup=time.time()+300
                        with self.lock:self.error='Spatial retention cleanup failed.'
                continue
            try:
                if self.settings['enabled']:
                    sample=build_sample(*args)
                    if sample:self.record(sample)
            except (OSError,sqlite3.Error,ValueError,TypeError,KeyError,OverflowError):
                with self.lock:self.error='Spatial sample failed (database unavailable, full or invalid).';self.dropped+=1

    def record(self,sample,now=None):
        now=time.time() if now is None else now
        if not sample or not now-self.settings['days']*86400<=sample['slot']<=now+STEP:return False
        epoch,slot,phase=sample['epoch'],sample['slot'],sample['phase']
        with closing(self.connect()) as c,c:
            # Free aged rows before attempting writes (also recovers from cap).
            if now>=self.next_cleanup:
                self.cleanup(c,now)
            # Both live phases share a unique sample slot; importing history is
            # independent, and duplicate imports for a slot are idempotent.
            if c.execute('SELECT 1 FROM scans WHERE epoch=? AND slot=? AND (phase=\'history\')=?',(epoch,slot,phase=='history')).fetchone():return False
            c.execute('INSERT INTO scans VALUES(?,?,?,?,?,?,?,?,?)',(epoch,slot,phase,*sample['available'],sample['observed'],sample['mapped'],sample['reference'],sample['truncated']))
            sql='INSERT INTO cells VALUES('+','.join('?' for _ in range(7+len(METRICS)))+') ON CONFLICT DO UPDATE SET '+','.join(k+'='+k+'+excluded.'+k for k in METRICS)
            c.executemany(sql,[(epoch,slot//HOUR*HOUR,phase,*key,*v) for key,v in sample['cells'].items()])
        with self.lock:self.last=now;self.error=None;self.recorded+=1
        return True

    def info(self):
        with self.lock:
            return {'enabled':self.settings['enabled'],'days':self.settings['days'],'max_mib':self.settings['max_mib'],
                    'last':self.last,'error':self.error,'queued':self.queue.qsize(),'dropped_session':self.dropped,'recorded_session':self.recorded}

    def report(self,epoch,hours=24,alt=-1,source='all',phase='all',now=None):
        if type(hours) is not int or not 1<=hours<=self.settings['days']*24 or type(alt) is not int or alt not in (-1,0,1,2,3,4) or source not in ('all','local','correlated','feeder','network','mlat','reference_live','reference_history') or phase not in ('all','full','other'):
            raise ValueError('Invalid spatial time/altitude/source/profile filter.')
        now=time.time() if now is None else now
        # Cells are UTC-hour aggregates. Use the same aligned cutoff for scans.
        start=int((now-hours*HOUR)//HOUR)*HOUR
        result={'start':start,'end':now,'range_bin_nm':RING_NM,'max_range_nm':MAX_RANGE,'sectors':16,'rows':[],
                'samples':0,'expected_samples':max(0,int(now//STEP)-start//STEP+1),'rx_available':[0,0],
                'mapped':0,'observed':0,'reference_live_samples':0,'history_samples':0,'truncated':0,'status':self.info()}
        if not epoch or not self.path.is_file():return result
        args=[epoch,start,int(now//HOUR)*HOUR]
        where='epoch=? AND bucket>=? AND bucket<=?'
        if alt!=-1:where+=' AND alt=?';args.append(alt)
        if phase!='all':
            where+=' AND phase=?';args.append(phase)
        choice={'local':('local',),'correlated':SOURCES[1:12],'feeder':('feeder_position','feeder_mlat'),
                'network':SOURCES[3:12],'mlat':tuple(x for x in SOURCES if x.endswith('_mlat')),
                'reference_live':('reference_live',),'reference_history':('reference_history',)}
        if source!='all':
            select=choice[source];where+=' AND source IN ('+','.join('?' for _ in select)+')';args.extend(select)
        # Correctly distinguish the two feeder reference layers.
        select_cols=','.join('sum('+k+')' for k in METRICS)
        with closing(self.connect()) as c:
            c.execute('PRAGMA query_only=ON')
            sums=c.execute('SELECT count(*),coalesce(sum(rx1),0),coalesce(sum(rx2),0),coalesce(sum(mapped),0),coalesce(sum(observed),0),coalesce(sum(truncated),0),coalesce(sum(reference>0),0) FROM scans WHERE epoch=? AND slot>=? AND slot<=? AND phase<>\'history\''+(' AND phase=?' if phase!='all' else ''),(epoch,start,now,*([phase] if phase!='all' else []))).fetchone()
            result.update(samples=sums[0],rx_available=[sums[1],sums[2]],mapped=sums[3],observed=sums[4],truncated=sums[5],reference_live_samples=sums[6])
            result['history_samples']=c.execute("SELECT count(*) FROM scans WHERE epoch=? AND slot>=? AND slot<=? AND phase='history'",(epoch,start,now)).fetchone()[0]
            sql='SELECT sector,ring,'+select_cols+",sum(CASE WHEN source='reference_live' THEN reference ELSE 0 END),sum(CASE WHEN source='reference_history' THEN reference ELSE 0 END) FROM cells WHERE "+where+' GROUP BY sector,ring ORDER BY sector,ring'
            for row in c.execute(sql,args):
                sec,ring,*values=row
                v=dict(zip(METRICS,values))
                result['rows'].append({'sector':sec,'ring':ring,'union':int(v['union_n']),'rx1':int(v['rx1']),'rx2':int(v['rx2']),'both':int(v['both']),
                    'only1':int(v['rx1']-v['both']),'only2':int(v['rx2']-v['both']),'direct1':int(v['direct1']),'direct2':int(v['direct2']),
                    'reference_live':int(values[-2]),'reference_history':int(values[-1]),
                    **{k:round(v[k+'_sum']/v[k+'_n'],1) if v[k+'_n'] else None for k in ('rssi1','rssi2','snr1','snr2')},
                    **{k+'_n':int(v[k+'_n']) for k in ('rssi1','rssi2','snr1','snr2')}})
        return result

    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(3)
