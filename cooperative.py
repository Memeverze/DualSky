"""Shadow cooperation and bounded local telemetry from optional DualSky1090.

No code here has a reference to the Beast fan-out. Candidate data can only be
used for diagnostics; it cannot become a feeder message or a clock sample.
"""
from __future__ import annotations
import collections
import gzip
import hmac
import json
import math
import os
from pathlib import Path
import queue
import secrets
import socket
import threading
import time
from shadow_evidence import ShadowEvidence

DEFAULT = {'candidate_rate':200,'experimental_tuning':False,
           'candidate_capture':False,'candidate_cap_mib':256,'softbits':False,'peer_hints':False,
           'owner_hold_s':15,'owner_margin':8,'gain_trials':'off'}

def validate_cooperative(cfg):
    c=cfg.setdefault('cooperative',{})
    for k,v in DEFAULT.items(): c.setdefault(k,v)
    for k in ('experimental_tuning','candidate_capture','softbits','peer_hints'):
        if type(c[k]) is not bool: raise ValueError(f'{k} must be boolean')
    for k,lo,hi in [('candidate_rate',0,1000),('candidate_cap_mib',16,4096),
                    ('owner_hold_s',5,120),('owner_margin',1,50)]:
        if type(c[k]) is not int or not lo<=c[k]<=hi: raise ValueError(f'{k} out of range')
    if c['gain_trials'] not in ('off','shadow'): raise ValueError('Gain trials are off or shadow')
    return cfg

def modes_crc(data):
    """24-bit Mode S polynomial remainder, including transmitted parity."""
    r=0
    for byte in data:
        for s in range(7,-1,-1):
            bit=(r>>23)^((byte>>s)&1)
            r=(r<<1)&0xffffff
            if bit:r^=0xfff409
    return r

def explicit_icao(p):
    # Exclude DF18 non-ICAO addresses, repaired data and AP-only frames.
    if len(p)==14 and p[0]>>3==17 and modes_crc(p)==0:
        a=int.from_bytes(p[1:4],'big')
        return a if a not in (0,0xffffff) else None
    return None

def ap_address(p):
    df=p[0]>>3
    if (len(p)==7 and df in (0,4,5)) or (len(p)==14 and df in (16,20,21,24)):
        # Native checksum convention: remainder of data bytes XOR transmitted AP.
        return modes_crc(p[:-3]) ^ int.from_bytes(p[-3:],'big')
    return None

def _ap_syndromes():
    # AP is linear over GF(2). Precompute the address delta for each
    # non-header bit; testing a weak bit then needs only XOR and a lookup.
    result={}
    for length in (7,14):
        deltas={}
        for bit in range(5,length*8):
            mask=bytearray(length);mask[bit//8]=128>>(bit%8)
            deltas[bit]=modes_crc(mask[:-3]) ^ int.from_bytes(mask[-3:],'big')
        result[length]=deltas
    return result

AP_SYNDROMES=_ap_syndromes()

def _network_ap_proposal(raw, confidence, address, hints, now):
    """Private proposal bytes are used only for in-memory peer evidence comparison.

    An address match is not a CRC proof for an AP frame. The network can
    include our own feeder, so these counts are plausibility evidence only.
    """
    if address is None or len(raw) not in AP_SYNDROMES:return None
    if hints.get(address,0)>now:return 'network_ap_matches',raw
    if not confidence or len(confidence)!=len(raw)*8:return None
    # Exclude header changes, limit trials to four very weak bits. Scores are
    # packet-relative native softbits, not calibrated probabilities.
    weak=sorted((abs(v),i) for i,v in enumerate(confidence) if i>=5 and abs(v)<=12)[:4]
    matches=[i for _,i in weak if hints.get(address ^ AP_SYNDROMES[len(raw)][i],0)>now]
    if len(matches)==1:
        bit=matches[0];proposal=bytearray(raw);proposal[bit//8]^=128>>(bit%8)
        return 'network_one_bit_hypotheses',bytes(proposal)
    if len(matches)>1:return 'network_ambiguous_hypotheses',None
    return None

def network_ap_hypothesis(raw,confidence,address,hints,now):
    value=_network_ap_proposal(raw,confidence,address,hints,now)
    return value[0] if value else None

def candidate_parse(f):
    # C message: sequence, raw 12 MHz ticks, actual whole bits, stage,
    # score/result, phase trial, corrected bits, bytes. Never infer missing bytes.
    if len(f) not in (8,9): raise ValueError('candidate field count')
    seq,ticks,bits,stage,metric,phase,corrected=(int(f[0]),int(f[1],16),*map(int,f[2:7]))
    raw=bytes.fromhex(f[7])
    if not (1<=seq<=0xffffffff and 0<=ticks<2**64 and bits in range(8,113,8)
            and len(raw)*8==bits and stage in (0,1,2,3)
            and -1<=phase<=10 and -1<=corrected<=2 and -100000<=metric<=100000):
        raise ValueError('invalid candidate')
    result={'seq':seq,'ticks':ticks,'bits':bits,'stage':stage,'metric':metric,
            'phase':phase,'corrected':corrected,'raw':raw}
    if len(f)==9:
        confidence=[v if v<128 else v-256 for v in bytes.fromhex(f[8])]
        if stage not in (0,1) or bits not in (56,112) or len(confidence)!=bits or any(v==-128 for v in confidence):
            raise ValueError('Invalid soft-bit confidence')
        if any((v>0)!=bool(raw[i//8]&(128>>(i%8))) for i,v in enumerate(confidence)):
            raise ValueError('Soft-bit signs disagree with hard candidate')
        result['confidence']=confidence
    return result

def recover_soft(a,b,ca,cb):
    """Shadow-only bounded vote. Confidence is packet-relative, not calibrated LLR.
    Reject ties, header mismatch, missing CRC or already-good input. Does not
    identify a physical transmission, and has no reference to either fan-out.
    """
    if not ca or not cb or len(a)!=14 or len(b)!=14 or len(ca)!=112 or len(cb)!=112 or a[:4]!=b[:4] or a[0]>>3!=17:
        return None
    if modes_crc(a)==0 or modes_crc(b)==0 or not 2<= (int.from_bytes(a,'big')^int.from_bytes(b,'big')).bit_count()<=4:return None
    out=bytearray(a)
    for i,(x,y) in enumerate(zip(ca,cb)):
        if (x>0)==(y>0):continue
        if abs(x)==abs(y):return None
        if (y>0)==(abs(y)>abs(x)):out[i//8]|=128>>(i%8)
        else:out[i//8]&=255^(128>>(i%8))
    return bytes(out) if explicit_icao(bytes(out)) is not None else None

def recover_pair(a,b):
    """Conservative experimental candidate consensus for complete DF17 only.

    Require identical explicit address/header, <=2 differences outside header,
    and one unique CRC-zero result. It is NOT evidence of an RF detection;
    candidates remain quarantined in shadow analysis.
    """
    if len(a)!=14 or len(b)!=14 or a[0]>>3!=17 or a[:4]!=b[:4] or a==b:return None
    if modes_crc(a)==0 or modes_crc(b)==0:return None
    x=int.from_bytes(a,'big');y=int.from_bytes(b,'big')
    diff=x^y
    if diff.bit_count()!=2:return None
    # Both independent original candidates fail CRC. Try one choice per
    # differing bit, accepting a unique parity-valid hypothesis only.
    low=diff&-diff
    options=[(x^low).to_bytes(14,'big'),(x^(diff^low)).to_bytes(14,'big')]
    good=[p for p in options if explicit_icao(p) is not None]
    return good[0] if len(good)==1 else None

class CandidateJournal:
    """Optional independent sampled candidate retention, never blocks ingress."""
    def __init__(self,directory,settings):
        self.directory=Path(directory);self.settings=settings
        self.queue=queue.Queue(4096);self.stop=threading.Event();self.thread=None
        self.dropped=0;self.written=0;self.error=None
    def start(self):
        if self.thread is None:
            self.thread=threading.Thread(target=self.run,name='candidate-journal',daemon=True);self.thread.start()
    def offer(self,record):
        if not self.settings.get('candidate_capture'):return
        try:self.queue.put_nowait(record)
        except queue.Full:self.dropped+=1
    def run(self):
        handle=None;path=None;bucket=None;cleanup=0
        def seal():
            nonlocal handle,path
            if handle is not None:
                h=handle;handle=None;h.close()
            if path is not None:
                p=path;path=None;os.replace(p,p.with_suffix(''))
        while not self.stop.is_set() or not self.queue.empty():
            try:r=self.queue.get(timeout=.2)
            except queue.Empty:r=None
            now=time.time()
            try:
                if now>=cleanup and (self.settings.get('candidate_capture') or self.directory.exists()):
                    self.directory.mkdir(parents=True,exist_ok=True)
                    if handle and now//300!=bucket:seal();bucket=None
                    # Active file is never deleted. Incomplete old files also count.
                    files=[]
                    for f in self.directory.glob('*.jsonl.gz*'):
                        if f==path:continue
                        st=f.stat()
                        if st.st_mtime<now-86400:f.unlink();continue
                        files.append((st.st_mtime,st.st_size,f))
                    total=sum(x[1] for x in files)+(path.stat().st_size if path and path.exists() else 0)
                    cap=self.settings['candidate_cap_mib']*1048576
                    for _,size,f in sorted(files):
                        if total<=cap:break
                        f.unlink();total-=size
                    cleanup=now+10
                if r is None:continue
                if not self.settings.get('candidate_capture'):self.dropped+=1;continue
                # 10s cleanup cadence, hard segment rotation cap is separate from primary capture.
                b=int(now//300)
                if b!=bucket or handle is None:
                    seal()
                    self.directory.mkdir(parents=True,exist_ok=True)
                    path=self.directory/f'{int(now)}-{secrets.token_hex(5)}.jsonl.gz.partial'
                    handle=gzip.open(path,'wt',compresslevel=1,encoding='utf-8');bucket=b
                handle.write(json.dumps(r,separators=(',',':'),allow_nan=False)+'\n');self.written+=1
                self.error=None
            except (OSError,ValueError) as exc:
                if r is not None:self.dropped+=1
                self.error=str(exc)
                if handle:
                    try:handle.close()
                    except OSError:pass
                handle=path=bucket=None
                self.stop.wait(.25)
        try:seal()
        except OSError as exc:self.error=str(exc)
    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(3)
    def info(self):
        return {'enabled':self.settings['candidate_capture'],'written':self.written,
                'dropped':self.dropped,'queued':self.queue.qsize(),'error':self.error}

class Cooperation:
    def __init__(self, journal=None):
        self.lock=threading.RLock();self.journal=journal
        self.owners={};self.handoffs=collections.deque(maxlen=100);self.handoff_count=0
        self.prev=[{},{}];self.rates=[{},{}];self.last_sample=0
        self.cache=[{},{}];self.pending=[collections.deque(maxlen=512),collections.deque(maxlen=512)]
        self.counts=[collections.Counter(),collections.Counter()]
        self.shadow_evidence=ShadowEvidence(self.counts)
        self.shadow_pairs=0;self.ambiguous=0;self.shadow_recovered=0
        self.soft_recovered=0;self.soft_seen={}
        self.network_hints={}
        self.recent=collections.deque(maxlen=100);self.shadow_seen={};self.next_cache_cleanup=0
    def reset_receiver(self,rx):
        with self.lock:
            self.cache[rx].clear();self.pending[rx].clear();self.shadow_evidence.reset()
            self.prev[rx].clear();self.rates[rx].clear()
    def peer_hints(self,rx,now=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            peer=self.cache[1-rx];local=self.cache[rx]
            return [(a,min(120,int(120-(now-t)))) for a,t in sorted(peer.items(),key=lambda x:-x[1])
                    if 0<=now-t<119 and now-local.get(a,-1000)>120][:16]
    def set_network_hints(self, positions, max_age, wall=None, mono=None):
        """These are never added to either native peer cache."""
        wall=time.time() if wall is None else wall
        mono=time.monotonic() if mono is None else mono
        hints={}
        for key,row in positions.items():
            age=wall-row['ts']
            if 0<=age<max_age and key not in ('000000','ffffff'):
                hints[int(key,16)]=mono+max_age-age
        with self.lock:
            if not hints and self.network_hints:self.shadow_evidence.reset()
            self.network_hints=hints

    def observe(self,rx,c,now=None):
        now=time.monotonic() if now is None else now
        raw=c['raw']; stage=c['stage']
        with self.lock:
            self.counts[rx]['received']+=1
            if c.get('confidence') is not None:self.counts[rx]['softbit_candidates']+=1
            self.counts[rx]['accepted' if stage==2 else 'rejected']+=1
            # Expire per receiver at 120s; cap independently; preserve provenance.
            if now>=self.next_cache_cleanup:
                self.next_cache_cleanup=now+1
                for cache in self.cache:
                    stale=[a for a,t in cache.items() if now-t>120]
                    for a in stale:del cache[a]
            if stage==2 and c['corrected']==0:
                if self.network_hints and ap_address(raw) is not None:self.shadow_evidence.accepted(rx,raw,now)
                a=explicit_icao(raw)
                if a is not None:
                    if len(self.cache[rx])>=4096: self.cache[rx].pop(next(iter(self.cache[rx])))
                    self.cache[rx][a]=now
            if stage!=2:
                ap=ap_address(raw)
                if stage in (0,1) and ap is not None and self.network_hints:
                    research=_network_ap_proposal(raw,c.get('confidence'),ap,self.network_hints,now)
                    if research:
                        kind,proposal=research
                        self.counts[rx][kind]+=1
                        if proposal is not None:self.shadow_evidence.propose(rx,proposal,kind,now)
                if ap is not None and now-self.cache[1-rx].get(ap,-1000)<=120 and now-self.cache[rx].get(ap,-1000)>120:
                    self.counts[rx]['peer_cache_candidates']+=1
                p=self.pending[1-rx]
                while p and now-p[0][0]>.12:p.popleft()
                if len(raw)==14 and raw[0]>>3==17 and any(now-cache.get(int.from_bytes(raw[1:4],'big'),-1000)<=120 for cache in self.cache):
                    matches=[];soft_matches=[]
                    # Deduplicate repeated phase trials yielding same hypothesis.
                    for t,b,confidence in p:
                        if not 0<=now-t<=.12 or b[:4]!=raw[:4]:continue
                        differences=(int.from_bytes(raw,'big')^int.from_bytes(b,'big')).bit_count()
                        if differences==2:
                            recovered=recover_pair(raw,b)
                            if recovered is not None:matches.append(recovered)
                        if 2<=differences<=4 and c.get('confidence') and confidence:
                            recovered=recover_soft(raw,b,c['confidence'],confidence)
                            if recovered is not None:soft_matches.append(recovered)
                    unique=set(matches)
                    if len(unique)>1:self.ambiguous+=1
                    elif len(unique)==1:
                        self.shadow_pairs+=1
                        h=next(iter(unique)).hex()
                        if len(self.shadow_seen)>=4096:self.shadow_seen.clear()
                        if now-self.shadow_seen.get(h,-1000)>.5:
                            self.shadow_seen[h]=now;self.shadow_recovered+=1
                            self.recent.appendleft({'ts':time.time(),'hex':h,'classification':'shadow CRC-consistent hypothesis'})
                    soft_unique=set(soft_matches)
                    if len(soft_unique)==1 and (not unique or unique==soft_unique):
                        h=next(iter(soft_unique)).hex()
                        if len(self.soft_seen)>=4096:self.soft_seen.clear()
                        if now-self.soft_seen.get(h,-1000)>.5:
                            self.soft_seen[h]=now;self.soft_recovered+=1
                            self.recent.appendleft({'ts':time.time(),'hex':h,'classification':'soft-bit CRC-consistent shadow hypothesis'})
                    self.pending[rx].append((now,raw,c.get('confidence')))
        if self.journal:
            self.journal.offer({'utc_ns':time.time_ns(),'host_mono_ns':time.monotonic_ns(),
                               'rx':rx,**{k:v for k,v in c.items() if k!='raw'},'raw':raw.hex()})
    @staticmethod
    def score(a,rate,noise):
        if a is None:return None
        seen=a.get('seen',99)
        if not isinstance(seen,(int,float)) or not math.isfinite(seen):return None
        s=max(0,35-7*seen)+min(35,8*math.log1p(max(0,rate)))
        if a.get('lat') is not None and isinstance(a.get('seen_pos'),(int,float)):s+=max(0,20-2*a['seen_pos'])
        rssi=a.get('rssi')
        if isinstance(rssi,(int,float)) and isinstance(noise,(int,float)) and math.isfinite(rssi) and math.isfinite(noise):
            s+=max(0,min(10,(rssi-noise)/3))
        return round(s,1)
    def update(self,aircraft,telemetry,settings,now=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            dt=now-self.last_sample if self.last_sample else 0
            if dt>=1 or self.last_sample==0:
                for i in (0,1):
                    current={k:v.get('messages',0) for k,v in aircraft[i].items() if isinstance(v.get('messages'),(int,float))}
                    self.rates[i]={k:max(0,(v-self.prev[i][k])/dt) if dt and k in self.prev[i] and v>=self.prev[i][k] else 0 for k,v in current.items()}
                    self.prev[i]=current
                self.last_sample=now
            keys=set(aircraft[0])|set(aircraft[1])
            for key in list(self.owners):
                if key not in keys:del self.owners[key]
            for key in keys:
                scores=[self.score(aircraft[i].get(key),self.rates[i].get(key,0),telemetry[i].get('noise')) for i in (0,1)]
                good=[i for i in (0,1) if scores[i] is not None]
                if not good:continue
                best=max(good,key=lambda i:scores[i])
                state=self.owners.get(key)
                if state is None:
                    self.owners[key]={'primary':best,'since':now,'candidate':None,'candidate_since':now,'scores':scores}
                    continue
                old=state['primary'];state['scores']=scores
                if scores[old] is None:reason='Primary no longer visible'
                elif best!=old and scores[best]-scores[old]>=settings['owner_margin']:
                    if state['candidate']!=best:state.update(candidate=best,candidate_since=now)
                    if now-state['candidate_since']<settings['owner_hold_s']:continue
                    reason='Sustained shadow quality advantage'
                else:
                    state['candidate']=None;continue
                if best!=old:
                    state.update(primary=best,since=now,candidate=None)
                    self.handoff_count+=1;self.handoffs.appendleft({'ts':time.time(),'hex':key,'from':old,'to':best,'reason':reason})
            return {k:{'primary':v['primary'],'scores':v['scores'][:],'dwell_s':round(max(0,now-v['since']),1)} for k,v in self.owners.items()}
    def info(self):
        now=time.monotonic()
        with self.lock:
            evidence=self.shadow_evidence.info(now)
            owners=[sum(v['primary']==i for v in self.owners.values()) for i in (0,1)]
            return {'mode':'shadow','ownership':owners,'handoffs':self.handoff_count,
                    'recent_handoffs':list(self.handoffs)[:12],'candidates':[dict(c) for c in self.counts],
                    'verified_cache':[sum(now-t<=120 for t in c.values()) for c in self.cache],
                    'network_hints':sum(t>now for t in self.network_hints.values()),'network_evidence':evidence,
                    'shadow_pairs':self.shadow_pairs,'shadow_recovered':self.shadow_recovered,'soft_recovered':self.soft_recovered,
                    'ambiguous':self.ambiguous,'hypotheses':list(self.recent)[:10],
                    'journal':self.journal.info() if self.journal else None}

class DecoderLink:
    """Per-process private UDP capability channel. Stock dump1090 ignores env."""
    def __init__(self,rx,settings,observe):
        self.rx=rx;self.settings=settings;self.observe=observe
        self.secret=secrets.token_hex(16);self.socket=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.socket.bind(('127.0.0.1',0));self.socket.settimeout(.2)
        self.stop=threading.Event();self.cv=threading.Condition();self.peer=None
        self.status=None;self.gains=[];self.seen=0;self.peer_cache=None;self.peer_cache_seen=0;self.last_seq=0;self.sequence_gaps=0;self.errors=0
        self.nonce=secrets.randbelow(1000000);self.pending=None;self.ack=None
        self.thread=threading.Thread(target=self.run,daemon=True,name=f'rx{rx+1}-candidate');self.thread.start()
    def env(self):
        return {**os.environ,'DUALSKY_TOKEN':self.secret,
                'DUALSKY_EVENT_PORT':str(self.socket.getsockname()[1]),
                'DUALSKY_CANDIDATE_RATE':str(self.settings['candidate_rate']),
                'DUALSKY_SOFTBITS':str(int(self.settings.get('softbits',False))),
                'DUALSKY_PEER_HINTS':str(int(self.settings.get('peer_hints',False))),
                'DUALSKY_EXPERIMENTAL_TUNING':str(int(self.settings['experimental_tuning']))}
    def run(self):
        while not self.stop.is_set():
            try:data,peer=self.socket.recvfrom(1024)
            except TimeoutError:continue
            except OSError:break
            try:
                f=data.decode('ascii').split()
                if len(f)<4 or f[0]!='DS1' or not hmac.compare_digest(f[1],self.secret) or peer[0]!='127.0.0.1':continue
                with self.cv:
                    if self.peer is not None and self.peer!=peer:continue
                if f[2]=='S' and len(f)==12:
                    gain,phase,range_nm,allowed,seq,rejected,accepted,limited,errors=map(int,f[3:])
                    if not (phase in (0,1) and allowed in (0,1) and 1<=range_nm<=500 and min(seq,rejected,accepted,limited,errors)>=0):raise ValueError('status')
                    with self.cv:
                        self.peer=peer;self.seen=time.monotonic()
                        self.status={'gain_db':gain/10,'phase_enhance':bool(phase),'range_nm':range_nm,
                                     'tuning_allowed':bool(allowed),'sequence':seq,'rejected_seen':rejected,
                                     'accepted_seen':accepted,'limited':limited,'send_errors':errors}
                elif f[2]=='G' and 4<=len(f)<=131:
                    gains=list(map(int,f[3:]))
                    if any(not -100<=g<=600 for g in gains):raise ValueError('gain steps')
                    with self.cv:
                        if self.peer==peer:self.gains=sorted(set(gains))
                elif f[2]=='P' and len(f)==7:
                    cached,updates,checks,hits=map(int,f[3:])
                    if not 0<=cached<=256 or min(updates,checks,hits)<0 or hits>checks:raise ValueError('Invalid peer diagnostic status')
                    with self.cv:
                        if self.peer==peer:
                            self.peer_cache={'cached':cached,'updates':updates,'checks':checks,'hits':hits}
                            self.peer_cache_seen=time.monotonic()
                elif f[2]=='C':
                    c=candidate_parse(f[3:])
                    with self.cv:
                        # Do not accept data before a capability status or from other processes.
                        if self.peer!=peer:continue
                        if c['seq']<=self.last_seq:continue
                        self.sequence_gaps+=max(0,c['seq']-self.last_seq-1)
                        self.last_seq=c['seq']
                    self.observe(self.rx,c)
                elif f[2]=='A' and len(f)==7:
                    ident=int(f[3]);op=f[4];rc=int(f[5]);actual=int(f[6])
                    with self.cv:
                        if self.peer==peer and self.pending==(ident,op):
                            self.ack={'rc':rc,'actual':actual,'op':op};self.cv.notify_all()
            except (ValueError,UnicodeError,TypeError,OverflowError):
                self.errors+=1
    def send_hints(self,hints):
        with self.cv:
            if self.pending or not self.peer or not self.peer_cache or time.monotonic()-self.peer_cache_seen>4:return
            for address,ttl in hints[:16]:
                if not 0<address<0xffffff or not 1<=ttl<=120:continue
                try:self.socket.sendto(f'DS1 {self.secret} H {address:06x} {ttl}'.encode('ascii'),self.peer)
                except OSError:break
    def request(self,op,value,timeout=3):
        if op not in ('gain','phase','range') or type(value) is not int:raise ValueError('Invalid control')
        with self.cv:
            if self.pending is not None:raise RuntimeError('Another command is pending')
            if not self.peer or time.monotonic()-self.seen>4 or not self.status['tuning_allowed']:
                raise RuntimeError('No fresh experimental decoder capability')
            self.nonce=(self.nonce+1)%2**31
            ident=self.nonce;self.pending=(ident,op);self.ack=None
            try:
                self.socket.sendto(f'DS1 {self.secret} Q {ident} {op} {value}'.encode('ascii'),self.peer)
                if not self.cv.wait_for(lambda:self.ack is not None or self.stop.is_set(),timeout) or not self.ack:
                    raise RuntimeError('Control acknowledgment timed out; actual hardware setting unknown')
                return dict(self.ack)
            finally:self.pending=None
    def info(self):
        with self.cv:
            age=time.monotonic()-self.seen if self.seen else None
            return {'available':age is not None and age<=4,'age_s':round(age,1) if age is not None else None,
                    'status':dict(self.status) if self.status else None,'gain_steps_db':[g/10 for g in self.gains],
                    'sequence_gaps':self.sequence_gaps,'parse_errors':self.errors,'peer_cache':dict(self.peer_cache) if self.peer_cache and time.monotonic()-self.peer_cache_seen<=4 else None}
    def close(self):
        self.stop.set()
        with self.cv:self.cv.notify_all()
        self.socket.close();self.thread.join(.5)

class GainStudy:
    """Observational paired-window ranking; no automatic tune or causal claim.
    Samples at most once per 30 seconds, after both reported gain epochs have
    settled. Group by aircraft-count band; match full/full healthy observation.
    """
    def __init__(self):
        self.lock=threading.RLock();self.last=0;self.signature=None;self.stable_since=0
        self.groups={};self.latest=None
    def update(self,snap,now=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            if snap['config']['cooperative']['gain_trials']!='shadow':
                self.latest={'status':'off','comparisons':[]};return
            rs=snap['receivers'];links=snap['cooperative']['decoders']
            if not all(r['state']=='online' and r['profile']=='full' and r['identity_verified'] and l['available'] and l['status'] for r,l in zip(rs,links)):
                self.signature=None;self.latest={'status':'Need two full-power, current decoder capability reports','comparisons':[]};return
            combo=tuple(l['status']['gain_db'] for l in links)
            signature=(combo,tuple(r['connections'] for r in rs))
            if signature!=self.signature:
                self.signature=signature;self.stable_since=now
            if now-self.stable_since<60:
                self.latest={'status':'Settling gain/connection epoch','gains_db':list(combo),'comparisons':[]};return
            union=snap['comparison']['union'];rate=snap['merge']['rate'];best=max(r['rate'] for r in rs)
            if union<1 or best<1 or snap['config']['beast']['mode']!='union':
                self.latest={'status':'Need traffic and combined diversity','comparisons':[]};return
            band=1 if union<=2 else 3 if union<=5 else 6 if union<=10 else 11 if union<=20 else 21
            if now-self.last>=30:
                self.last=now
                key=(band,combo)
                if key not in self.groups and len(self.groups)>=128:self.groups.pop(next(iter(self.groups)))
                g=self.groups.setdefault(key,collections.deque(maxlen=120))
                g.append((rate/best,rate/union))
            rows=[]
            for (b,gains),values in self.groups.items():
                if b!=band:continue
                rows.append({'gains_db':list(gains),'windows':len(values),
                             'mean_diversity_ratio':round(sum(v[0] for v in values)/len(values),3),
                             'mean_frames_per_aircraft':round(sum(v[1] for v in values)/len(values),2)})
            rows.sort(key=lambda x:(x['windows']>=4,x['mean_diversity_ratio']),reverse=True)
            self.latest={'status':'Observational only; no auto-tuning','traffic_band_min':band,
                         'gains_db':list(combo),'comparisons':rows[:12]}
    def info(self):
        with self.lock:return dict(self.latest or {'status':'Learning','comparisons':[]})
