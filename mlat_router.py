"""Continuous single-clock MLAT routing and matched Mode-S quality comparison."""
import collections
import math
import statistics
import threading
import time
import urllib.parse
from beast import Diversity

DEFAULT_MLAT={'port':30035,'mode':'auto','window_seconds':120,'hold_seconds':300,
              'cooldown_seconds':600,'min_pairs':60,'margin_db':2.0,'min_rate_ratio':.85,
              'min_win_fraction':.60,'failover_silence_seconds':30,
              'strategy':'shadow','score_margin':8.0,'feedback_url':'','feedback_max_age_seconds':10800}

def validate_mlat(cfg):
    m=cfg.setdefault('mlat',{})
    if not isinstance(m,dict):raise ValueError('Invalid MLAT configuration')
    for k,v in DEFAULT_MLAT.items():m.setdefault(k,v)
    if m['strategy'] not in ('legacy','shadow','composite'):raise ValueError('Invalid MLAT election strategy')
    url=m['feedback_url']
    if not isinstance(url,str) or len(url)>1000:raise ValueError('Invalid MLAT feedback URL')
    if url:
        u=urllib.parse.urlsplit(url)
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or u.fragment or u.query:raise ValueError('MLAT feedback requires HTTP(S) URL without credentials or query')
    if m['mode'] not in ('auto','rx1','rx2','off'):raise ValueError('Invalid MLAT source mode')
    if isinstance(m['port'],bool) or not isinstance(m['port'],int) or not 1<=m['port']<=65535:raise ValueError('Invalid MLAT port')
    for k,lo,hi in [('window_seconds',30,600),('hold_seconds',60,3600),('cooldown_seconds',60,7200),
                    ('min_pairs',10,100000),('margin_db',.5,15),('min_rate_ratio',.5,1.2),
                    ('min_win_fraction',.51,.95),('failover_silence_seconds',10,180),('score_margin',2,40),('feedback_max_age_seconds',1800,21600)]:
        n=m[k]
        if isinstance(n,bool) or not isinstance(n,(int,float)) or not math.isfinite(n) or not lo<=n<=hi:
            raise ValueError(f'Invalid MLAT {k} (expected {lo}–{hi})')
    return cfg

class ModeSQuality:
    """Compare identical frames using host arrival matching, not hardware clock offsets."""
    def __init__(self):
        self.lock=threading.RLock()
        self.epochs=[None,None]
        self.last=[None,None]
        self.noise=[None,None]
        self.counts=collections.deque()
        self.pairs=collections.deque(maxlen=150000)
        self.matcher=Diversity(45,on_pair=self._pair)
        self.reset_time=None

    def reset_epoch(self,source,epoch,now=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            if self.epochs[source]==epoch:return
            self.epochs[source]=epoch
            self.last[source]=None
            self.noise=[None,None]
            self.counts.clear();self.pairs.clear()
            self.matcher=Diversity(45,on_pair=self._pair)
            self.reset_time=now

    def _pair(self,a,fa,b,fb,now):
        # Raw Beast signal bytes are equivalent amplitude codes within each
        # decoder but not laboratory-calibrated RF power across dongles.
        if not fa.signal or not fb.signal:return
        v=(20*math.log10(fb.signal/fa.signal))*(1 if a==0 else -1)
        snr=None
        n=self.noise
        if all(x is not None and 0<=now-x[0]<=15 for x in n):
            snr=v-(n[1][1]-n[0][1])
        self.pairs.append((now,v,snr))

    def update_noise(self,receivers,now):
        # Only fresh noise measurements from the same full-power clock epochs.
        # No SNR estimates are invented when noise measurement is disabled.
        with self.lock:
            for i,r in enumerate(receivers):
                v,age=r.get('noise'),r.get('http_age')
                if (r.get('profile')=='full' and r.get('connections')==self.epochs[i]
                    and r.get('identity_verified') and r.get('connected')
                    and isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and -100<=v<0
                    and isinstance(age,(int,float)) and 0<=age<=10):
                    self.noise[i]=(now-age,v)
                else:self.noise[i]=None

    def observe(self,rx,frame,now,epoch):
        if frame.kind not in (0x32,0x33) or frame.body[:6] in (b'\x00'*6,b'\xff\x00MLAT'):return
        with self.lock:
            if self.epochs[rx]!=epoch:return  # discard queued old-epoch measurements
            self.last[rx]=now
            sec=int(now)
            # Queue ordering across receivers can differ slightly. Assign
            # late frames to the latest arrival bucket, not another clock.
            if not self.counts or sec>self.counts[-1][0]:
                self.counts.append([sec,0,0])
            self.counts[-1][rx+1]+=1
            cutoff=now-600
            while self.counts and self.counts[0][0]<cutoff:self.counts.popleft()
            self.matcher.offer(rx,frame,now)

    def info(self,now,window):
        with self.lock:
            cutoff=now-window
            vals=[v for ts,v,snr in self.pairs if ts>=cutoff]
            snrs=[snr for ts,v,snr in self.pairs if ts>=cutoff and snr is not None]
            n=[sum(b[i+1] for b in self.counts if b[0]>=cutoff) for i in range(2)]
            span=min(window,max(1,now-self.reset_time)) if self.reset_time is not None else 1
            ages=[max(0,now-v) if v is not None else None for v in self.last]
        median=statistics.median(vals) if vals else None
        return {'pairs':len(vals),'median_delta_db':round(median,2) if median is not None else None,
                'win_fraction':[round(sum(v<0 for v in vals)/len(vals),4),round(sum(v>0 for v in vals)/len(vals),4)] if vals else [None,None],
                'mode_s_rate':[round(x/span,2) for x in n],
                'last_mode_s_age':[round(v,1) if v is not None else None for v in ages],
                'observation_seconds':round(span,1),
                'snr_pairs':len(snrs),
                'median_snr_delta_db':round(statistics.median(snrs),2) if snrs else None,
                'snr_win_fraction':[round(sum(v<0 for v in snrs)/len(snrs),4),round(sum(v>0 for v in snrs)/len(snrs),4)] if snrs else [None,None]}

class Selector:
    """Select one source, with sustained matched-pair advantage and cooldown."""
    def __init__(self):
        self.selected=None
        self.candidate=None
        self.since=None
        self.changed=float('-inf')
        self.reason='Waiting for receiver'
        self.strategy=None

    def decide(self,now,cfg,healthy,quality,selected,composite=None):
        mode=cfg['mode']
        strategy=cfg.get('strategy','legacy')
        if self.strategy!=strategy:
            self.strategy=strategy
            self.candidate=None;self.since=None
        def choose(target,reason):
            if target!=selected:self.changed=now
            self.candidate=None;self.since=None
            self.selected=target;self.reason=reason
            return target
        if mode=='off':return choose(None,'MLAT selector disabled')
        if mode in ('rx1','rx2'):
            i=0 if mode=='rx1' else 1
            return choose(i if healthy[i] else None,f'Pinned RX{i+1}' if healthy[i] else f'Pinned RX{i+1} unavailable')
        if selected not in (0,1) or not healthy[selected]:
            choices=[i for i in (0,1) if healthy[i]]
            # Initial startup stays deterministic; loss fails over without
            # waiting for a statistical comparison.
            return choose(choices[0] if choices else None,'Healthy single-clock source' if choices else 'No healthy receiver')
        other=1-selected
        if not healthy[other]:
            self.candidate=None;self.since=None
            self.reason='Only one healthy source'
            return selected
        ages=quality['last_mode_s_age']
        if (ages[selected] is None or ages[selected]>cfg['failover_silence_seconds']) and ages[other] is not None and ages[other]<5 and quality['mode_s_rate'][other]>=1 and quality['observation_seconds']>=cfg['failover_silence_seconds']:
            return choose(other,'Active source has sustained Mode-S silence')
        rates=quality['mode_s_rate']
        if strategy=='composite':
            evidence=composite or {}
            delta=evidence.get('delta')
            advantage=delta*(1 if other==1 else -1) if delta is not None else None
            viable=(evidence.get('ready',False) and advantage is not None and advantage>=cfg['score_margin']
                    and rates[other]>=rates[selected]*cfg['min_rate_ratio'])
            unit=' score points'
        else:
            delta=quality['median_delta_db']
            advantage=delta*(1 if other==1 else -1) if delta is not None else None
            wins=quality['win_fraction'][other]
            viable=(quality['pairs']>=cfg['min_pairs'] and quality['observation_seconds']>=min(30,cfg['window_seconds']) and
                    advantage is not None and advantage>=cfg['margin_db'] and wins is not None and wins>=cfg['min_win_fraction'] and
                    rates[other]>=rates[selected]*cfg['min_rate_ratio'])
            unit=' dB'
        if not viable:
            self.candidate=None;self.since=None
            self.reason='Retaining clock: insufficient sustained '+('composite' if strategy=='composite' else 'signal')+' advantage'
            return selected
        if self.candidate!=other:self.candidate=other;self.since=now
        if now-self.since>=cfg['hold_seconds'] and now-self.changed>=cfg['cooldown_seconds']:
            return choose(other,f'Sustained RX{other+1} '+('composite' if strategy=='composite' else 'matched-signal')+f' advantage ({advantage:.1f}{unit})')
        self.reason=f'RX{other+1} candidate: {advantage:.1f}{unit} advantage; holding clock'
        return selected

    def info(self,now):
        since=self.since
        return {'candidate':self.candidate,'candidate_seconds':round(max(0,now-since)) if since is not None else 0,
                'reason':self.reason}

CLOCK_HZ = 12_000_000
CLOCK_MODULUS = 1 << 48
HEARTBEAT_SECONDS = 30

def tick_delta(new, old):
    return (new-old+CLOCK_MODULUS//2)%CLOCK_MODULUS-CLOCK_MODULUS//2

class ClockMonitor:
    """Track each decoder independently. A delayed first message is not an epoch.

    dump1090 can release retained messages late. Quarantine suspicious backward
    frames from MLAT only; preserve the high-water mark and wait for a coherent
    displaced sequence before declaring a reset. Never alter Beast timestamps.
    """
    def __init__(self):
        self.epoch=None
        self.high=None
        self.high_at=None
        self.pending=None
        self.backward=0
        self.quarantined=0
        self.large_backward=0
        self.resets=0
        self.max_back=0.
        self.last_back=None
        self.last_reset=None

    def ensure_epoch(self,epoch):
        if epoch!=self.epoch:
            self.epoch=epoch
            self.high=None
            self.high_at=None
            self.pending=None

    def observe(self,epoch,ticks,now):
        self.ensure_epoch(epoch)
        if self.high is None:
            self.high=ticks;self.high_at=now
            return 'ok'
        delta=tick_delta(ticks,self.high)
        behind=delta < -CLOCK_HZ
        if behind:
            self.backward+=1
            seconds=-delta/CLOCK_HZ
            self.max_back=max(self.max_back,seconds)
            self.last_back=seconds
            if seconds>90:self.large_backward+=1
        # A coherent run displaced from the old clock must stay quarantined
        # even if it approaches the old high-water mark. A return to the old
        # clock progression, including wraparound, cancels a pending event.
        if self.pending is not None:
            first_at,first_ticks,last_at,last_ticks,n=self.pending
            span=now-first_at
            progress=tick_delta(ticks,first_ticks)/CLOCK_HZ
            step=tick_delta(ticks,last_ticks)/CLOCK_HZ
            elapsed=max(0,now-last_at)
            coherent=(now>=last_at and 0<=step<=elapsed+.5 and
                      progress>=0 and abs(progress-span)<=.75)
            old_clock_resumed=(delta>=-CLOCK_HZ and
                               abs(delta/CLOCK_HZ-max(0,now-self.high_at))<=.75)
            if coherent and not old_clock_resumed:
                self.pending=(first_at,first_ticks,now,ticks,n+(1 if step>0 else 0))
                if n+(1 if step>0 else 0)>=4 and span>=1 and progress>=.5:
                    self.resets+=1
                    self.last_reset=time.time()
                    self.high=ticks;self.high_at=now;self.pending=None
                    return 'reset'
                self.quarantined+=1
                return 'late'
            self.pending=None
        if behind:
            self.pending=(now,ticks,now,ticks,1)
            self.quarantined+=1
            return 'late'
        if delta>=0:
            self.high=ticks;self.high_at=now
        return 'ok'

    def info(self):
        return {'epoch':self.epoch,'backward_events':self.backward,
                'quarantined_frames':self.quarantined,'large_backward_events':self.large_backward,
                'max_backward_seconds':round(self.max_back,3),
                'last_backward_seconds':round(self.last_back,3) if self.last_back is not None else None,
                'confirmed_resets':self.resets,'pending':self.pending is not None,'last_reset':self.last_reset}

class MlatRouter:
    """Only original selected-clock Mode S bytes and protocol keepalives.

    Source and connection epoch changes still disconnect every client.
    """
    def __init__(self,fanout):
        self.fanout=fanout
        self.lock=threading.RLock()
        self.selected=None
        self.epoch=None
        self.ready_at=0
        self.switches=0
        self.source_changes=0
        self.reason='Awaiting eligible source'
        self.last_change=None
        self.last_output=None
        self.invalid_timestamps=0
        self.clock_jumps=0
        self.heartbeats=0
        self.clocks=[ClockMonitor(),ClockMonitor()]

    def select(self,source,epoch,reason,now=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            if (source,epoch)==(self.selected,self.epoch):return False
            self.fanout.disconnect_clients()
            if self.selected is not None or source is not None:
                self.switches+=1
                self.source_changes+=1
            self.selected=source;self.epoch=epoch
            if source is not None:self.clocks[source].ensure_epoch(epoch)
            self.reason=reason;self.last_change=time.time()
            self.ready_at=now+2 if source is not None else float('inf')
            self.last_output=now if source is not None else None
            return True

    def invalidate(self,source,epoch,reason):
        with self.lock:
            if (source,epoch)==(self.selected,self.epoch):
                return self.select(None,None,reason)
            return False

    def offer(self,source,epoch,frame,now=None):
        now=time.monotonic() if now is None else now
        if frame.kind not in (0x32,0x33):return False
        with self.lock:
            elected=source==self.selected and epoch==self.epoch
            if source==self.selected and not elected:return False
            if frame.body[:6] in (b'\x00'*6,b'\xff\x00MLAT'):
                if elected:self.invalid_timestamps+=1
                return False
            ticks=int.from_bytes(frame.body[:6],'big')
            outcome=self.clocks[source].observe(epoch,ticks,now)
            if not elected:return False
            if outcome=='late':return False
            if outcome=='reset':
                self.fanout.disconnect_clients()
                self.clock_jumps+=1
                self.switches+=1
                self.reason='Confirmed backward clock change; clients disconnected'
                self.last_change=time.time()
                self.ready_at=now+2
                self.last_output=now
                return False
            if now<self.ready_at:return False
            self.fanout.publish(frame)
            self.last_output=now
            return True

    def heartbeat(self,now=None):
        """Send only the documented zero-data Beast heartbeat during silence."""
        now=time.monotonic() if now is None else now
        with self.lock:
            if self.selected is None or now<self.ready_at or self.last_output is None:
                return False
            # A control-only heartbeat does not assert clock validity.
            # During quarantine no questionable RF frames are forwarded.
            if now-self.last_output<HEARTBEAT_SECONDS:return False
            self.fanout.publish_heartbeat()
            self.heartbeats+=1
            self.last_output=now
            return True

    def info(self):
        with self.lock:
            return {'selected':self.selected,'epoch':self.epoch,'switches':self.switches,
                    'source_changes':self.source_changes,'reason':self.reason,'router_reason':self.reason,
                    'last_change':self.last_change,'invalid_timestamps':self.invalid_timestamps,
                    'clock_jumps':self.clock_jumps,'heartbeats':self.heartbeats,
                    'clock_health':[x.info() for x in self.clocks],
                    'settling':self.selected is not None and time.monotonic()<self.ready_at}
