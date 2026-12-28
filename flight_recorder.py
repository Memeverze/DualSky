"""Bounded aggregate diagnostics; no raw frames, aircraft, credentials or URLs."""
import collections
from contextlib import closing
import json
import math
from pathlib import Path
import queue
import re
import secrets
import threading
import time
from admin_auth import atomic_private
from enrichment import finite

SAMPLE_SEC=5
PRE_SEC=120
POST_SEC=120
MAX_INCIDENTS=32
MAX_BYTES=8*1024*1024
MAX_AGE=14*86400
DEFAULT={'enabled':True}
ID=re.compile(r'^[0-9a-f]{24}$')
BAD_STATES={'retrying','mismatch','discovery_error','missing','ambiguous','unbound'}
STATES=BAD_STATES|{'online','silent','standby','stopped','starting','connecting','verifying'}

def validate_recorder(cfg):
    v=cfg.setdefault('flight_recorder',{})
    if not isinstance(v,dict) or set(v)-{'enabled'}:raise ValueError('Invalid flight recorder settings.')
    v.setdefault('enabled',True)
    if type(v['enabled']) is not bool:raise ValueError('Invalid flight recorder enable setting.')
    return cfg

def nums(row,keys):
    return {k:row.get(k) if finite(row.get(k)) else None for k in keys}

def telemetry(snap):
    """Safe even when unexpected nested metadata is added later."""
    rx=[]
    for r in snap.get('receivers',[])[:2]:
        rx.append({**nums(r,('rate','aircraft','positions','signal','noise','accepted_clean','accepted_repaired','samples_dropped','samples_processed','restarts','connections','frames','http_age','last_frame_age')),
                   'state':r.get('state') if r.get('state') in STATES else 'unknown',
                   'profile':r.get('profile') if r.get('profile') in ('full','eco','standby') else 'unknown'})
    m=snap.get('mlat',{});m_fields=nums(m,('source_changes','clock_jumps','heartbeats','invalid_timestamps'))
    m_fields['selected']=m.get('selected') if type(m.get('selected')) is int and m['selected'] in (0,1) else None
    m_fields['settling']=m.get('settling') is True
    cap=nums(snap.get('capture',{}),('written','dropped','events_dropped','io_failures','evicted','queued'))
    outputs=[{'clients':len(o.get('clients',[])),**nums(o,('frames','slow_clients_disconnected'))} for o in snap.get('outputs',[])[:4]]
    cand=snap.get('cooperative',{}).get('candidates',[])
    return {'ts':snap['ts'],'rx':rx,'mlat':m_fields,'capture':cap,'outputs':outputs,
            'merge':nums(snap.get('merge',{}),('frames','rate','duplicates','overload','queue')),
            'comparison':nums(snap.get('comparison',{}),('union','shared')),
            'research':[nums(x,('received','rejected','network_ap_matches','network_one_bit_hypotheses','network_clean_corroborated','network_unmatched_expired')) for x in cand[:2]]}

def transitions(previous,current):
    if previous is None:return [],[]
    events=[];triggers=[]
    def event(name,trigger=False):
        events.append(name)
        if trigger:triggers.append(name)
    def increased(a,b,k):
        return finite(a.get(k)) and finite(b.get(k)) and b[k]>a[k]
    for i,(a,b) in enumerate(zip(previous['rx'],current['rx'])):
        if a['state']!=b['state']:event(f'RX{i+1} {a["state"]} → {b["state"]}',b['state'] in BAD_STATES and a['state'] in ('online','silent','connecting','verifying'))
        if a['profile']!=b['profile']:event(f'RX{i+1} profile {a["profile"]} → {b["profile"]}')
        for k in ('restarts','connections'):
            if increased(a,b,k):event(f'RX{i+1} {k} increased',k=='restarts' or a['state']=='online' and b['state']=='online')
    a,b=previous['mlat'],current['mlat']
    if a['selected']!=b['selected']:event('MLAT source changed',a['selected'] is not None and b['selected'] is None)
    if increased(a,b,'clock_jumps'):event('MLAT clock discontinuity',True)
    for k in ('dropped','events_dropped','io_failures'):
        if increased(previous['capture'],current['capture'],k):event('Capture '+k+' increased',True)
    if increased(previous['merge'],current['merge'],'overload'):event('Merge queue overflow',True)
    for i,(a,b) in enumerate(zip(previous['outputs'],current['outputs'])):
        if a['clients']>0 and b['clients']==0:event(('Combined','RX1','RX2','MLAT')[i]+' clients disconnected',i in (0,3))
        if increased(a,b,'slow_clients_disconnected'):event('Slow output client disconnected',i in (0,3))
    return events,triggers

class FlightRecorder:
    def __init__(self,directory,enabled=True):
        self.directory=Path(directory)/'flight-recorder'
        self.enabled=enabled;self.lock=threading.RLock()
        self.ring=collections.deque(maxlen=PRE_SEC//SAMPLE_SEC+2)
        self.timeline=collections.deque(maxlen=250)
        self.previous=None;self.active=None;self.next=0.;self.last_trigger=-1e9
        self.queue=queue.Queue(4);self.stop=threading.Event();self.thread=None
        self.dropped=0;self.saved=0;self.error=None
    def start(self):
        if self.thread is None:
            self.thread=threading.Thread(target=self.run,daemon=True,name='flight-recorder');self.thread.start()
    def configure(self,enabled):
        with self.lock:
            self.enabled=enabled
            if not enabled:self.ring.clear();self.active=None;self.previous=None;self.timeline.clear()
    def observe(self,snap,mono=None):
        mono=time.monotonic() if mono is None else mono
        with self.lock:
            if not self.enabled or mono<self.next:return
            self.next=mono+SAMPLE_SEC
            sample=telemetry(snap)
            events,triggers=transitions(self.previous,sample)
            self.previous=sample
            for name in events:self.timeline.appendleft({'ts':sample['ts'],'event':name})
            if self.active:
                self.active['samples'].append(sample)
                self.active['events'].extend({'ts':sample['ts'],'event':name} for name in events)
                self.active['triggers']=list(dict.fromkeys(self.active['triggers']+triggers))[:32]
                if mono>=self.active['_deadline']:
                    self._finish(True)
            if triggers and not self.active and mono-self.last_trigger>=POST_SEC:
                self._begin(sample,triggers,mono)
            self.ring.append((mono,sample))
            while self.ring and mono-self.ring[0][0]>PRE_SEC:self.ring.popleft()
    def _begin(self,sample,triggers,mono):
        self.last_trigger=mono
        earliest=sample['ts']-PRE_SEC
        self.active={'id':secrets.token_hex(12),'trigger_ts':sample['ts'],'triggers':triggers[:32],
                     'samples':[s for _,s in self.ring]+[sample],
                     'events':[e for e in reversed(self.timeline) if e['ts']>=earliest],
                     '_deadline':mono+POST_SEC}
    def manual(self):
        with self.lock:
            if not self.enabled:raise ValueError('Flight recorder is disabled.')
            if not self.previous:raise ValueError('Wait for diagnostic samples.')
            if self.active:raise ValueError('An incident window is already collecting.')
            now=time.monotonic()
            if now-self.last_trigger<30:raise ValueError('Recorder is cooling down.')
            self._begin(self.previous,['Manual diagnostic snapshot'],now)
            return self.active['id']
    def _finish(self,complete):
        if not self.active:return
        item=self.active;self.active=None;item.pop('_deadline',None)
        item['complete']=complete
        try:self.queue.put_nowait(item)
        except queue.Full:self.dropped+=1
    def _files(self):
        if not self.directory.is_dir():return []
        return [p for p in self.directory.glob('*.json') if ID.fullmatch(p.stem) and p.is_file() and not p.is_symlink()]
    def _prune(self):
        now=time.time()
        paths=[]
        for p in self._files():
            stat=p.stat()
            if stat.st_mtime<now-MAX_AGE:p.unlink(missing_ok=True)
            else:paths.append((stat.st_mtime,stat.st_size,p))
        total=sum(x[1] for x in paths)
        for _,size,p in sorted(paths):
            if len(paths)<=MAX_INCIDENTS and total<=MAX_BYTES:break
            p.unlink(missing_ok=True);total-=size;paths= [x for x in paths if x[2]!=p]
    def run(self):
        try:self._prune()
        except OSError:
            with self.lock:self.error='Incident retention failed.'
        next_prune=time.monotonic()+600
        while not self.stop.is_set() or not self.queue.empty():
            if time.monotonic()>=next_prune:
                try:self._prune()
                except OSError:
                    with self.lock:self.error='Incident retention failed.'
                next_prune=time.monotonic()+600
            try:item=self.queue.get(timeout=.25)
            except queue.Empty:continue
            try:
                self.directory.mkdir(parents=True,exist_ok=True)
                atomic_private(self.directory/(item['id']+'.json'),item)
                self._prune()
                with self.lock:self.error=None;self.saved+=1
            except (OSError,ValueError,TypeError):
                with self.lock:self.error='Incident could not be saved.';self.dropped+=1
    def read(self,identifier):
        if not isinstance(identifier,str) or not ID.fullmatch(identifier):raise ValueError('Invalid incident ID.')
        p=self.directory/(identifier+'.json')
        if not p.is_file() or p.is_symlink() or p.stat().st_size>MAX_BYTES:raise ValueError('Incident unavailable.')
        doc=json.loads(p.read_text(encoding='utf-8'))
        if not isinstance(doc,dict) or doc.get('id')!=identifier:raise ValueError('Invalid incident file.')
        return doc
    def info(self):
        with self.lock:return {'enabled':self.enabled,'active':self.active is not None,'saved_session':self.saved,'dropped_session':self.dropped}
    def report(self):
        incidents=[]
        try:
            for p in sorted(self._files(),key=lambda p:p.stat().st_mtime,reverse=True)[:MAX_INCIDENTS]:
                try:
                    d=self.read(p.stem)
                    incidents.append({'id':p.stem,'trigger_ts':d['trigger_ts'],'triggers':d['triggers'],'complete':d['complete'],'samples':len(d['samples'])})
                except (OSError,ValueError,KeyError,TypeError):continue
        except OSError:pass
        with self.lock:
            return {'enabled':self.enabled,'pre_seconds':PRE_SEC,'post_seconds':POST_SEC,'active':{'id':self.active['id'],'trigger_ts':self.active['trigger_ts'],'triggers':list(self.active['triggers'])} if self.active else None,
                    'dropped':self.dropped,'error':self.error,'timeline':list(self.timeline),'incidents':incidents}
    def close(self):
        with self.lock:self._finish(False)
        self.stop.set()
        if self.thread:self.thread.join(3)
