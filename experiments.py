"""Supervised, fail-safe A/B/A gain trial on the non-elected receiver.

Controller is pure (no IO). App owns the lock, dispatches explicitly returned
commands, preserves the control SDR's clock, and never saves an experimental
gain. Any interrupted arm requests baseline restoration before releasing lease.
"""
from __future__ import annotations
import statistics
import math
from rf_lab import band

SETTLE_SECONDS=20
SAMPLE_SECONDS=5
ROLLBACK_TIMEOUT=30

def status(s,i):
    d=s.get('cooperative',{}).get('decoders',[{},{}])[i]
    return d.get('status') if d.get('available') else None

def healthy(s,i):
    r=s['receivers'][i]
    return (r['state']=='online' and r['profile']=='full' and r.get('identity_verified') and r.get('desired')
            and r.get('connected') and r.get('http_age') is not None and r['http_age']<=15
            and status(s,i) is not None)

def summarize(arms):
    """Compare A/B/A only in traffic bands represented in every arm."""
    by=[{} for _ in arms]
    for m,arm in zip(by,arms):
        for b,ratio in arm:m.setdefault(b,[]).append(ratio)
    common=set.intersection(*(set(b) for b in by)) if by else set()
    useful=[b for b in sorted(common) if all(len(m[b])>=4 for m in by)]
    rows=[]
    for b in useful:
        a,t,z=(statistics.median(m[b]) for m in by)
        if a<=0 or z<=0:continue
        drift=abs(a-z)/((a+z)/2)
        rows.append({'band':b,'baseline_ratio':round(a,4),'trial_ratio':round(t,4),'restored_ratio':round(z,4),
                     'delta_percent':round(100*(t/((a+z)/2)-1),2),'baseline_drift_percent':round(100*drift,2),
                     'samples':[len(m[b]) for m in by],'comparable':drift<=.15})
    valid=[r['delta_percent'] for r in rows if r['comparable']]
    return {'bands':rows,'median_relative_change_percent':round(statistics.median(valid),2) if valid else None,
            'status':'Observation only — gain not saved' if valid else 'Inconclusive: insufficient comparable windows or baseline drift'}

class GainTrial:
    def __init__(self):
        self.active=False;self.phase='idle';self.reason='No experiment started';self.last_result=None
        self.target=None;self.baseline=None;self.trial_gain=None;self.control=None;self.duration=0
        self.epochs=None;self.reference_gain=None;self.started=None;self.deadline=None
        self.samples=[[],[],[]];self.previous=None;self.cancel_reason=None
        self.restore_deadline=None;self.command=None;self.changed=False;self.restored=False
    def start(self,s,minutes,now):
        if self.active:raise ValueError('An experiment is already active')
        if type(minutes) is not int or not 2<=minutes<=15:raise ValueError('Arm duration must be 2–15 minutes')
        if s.get('demo') or not s['config']['cooperative']['experimental_tuning']:raise ValueError('Experimental tuning must be enabled on live hardware')
        if s['merge']['mode']!='union' or s['mlat']['selected'] not in (0,1):raise ValueError('Need combined output and one elected clock')
        if s['mlat'].get('settling') or any(s['cooperative'].get('tuning_exclusion_s',[])):raise ValueError('Wait for clock/tuning settling')
        control=s['mlat']['selected'];i=1-control
        if not all(healthy(s,j) for j in (0,1)):raise ValueError('Both receivers must be healthy/full-power with fresh telemetry')
        t=status(s,i);ref=status(s,control)
        if not t.get('tuning_allowed'):raise ValueError('Restart target with experimental tuning enabled')
        base=t.get('gain_db')
        steps=s['cooperative']['decoders'][i].get('gain_steps_db',[])
        if base!=s['receivers'][i]['gain'] or base not in steps or base is None or not 0<=base<=60:raise ValueError('Runtime target gain must match exact configured manual gain')
        if ref.get('gain_db') is None:raise ValueError('Control gain not reported')
        options=[x for x in steps if x<base and x>=0] or [x for x in steps if x>base and x<=60]
        if not options:raise ValueError('No adjacent gain step')
        trial=min(options,key=lambda x:abs(x-base))
        self.__init__()
        self.active=True;self.phase='baseline';self.reason='Baseline A; target excluded from MLAT for the trial'
        self.target=i;self.control=control;self.baseline=base;self.trial_gain=trial;self.reference_gain=ref['gain_db']
        self.duration=minutes*60;self.started=now;self.deadline=now+self.duration
        self.epochs=tuple(r['connections'] for r in s['receivers'])
    def cancel(self,reason='Operator cancelled'):
        if self.active and not self.cancel_reason:self.cancel_reason=reason
    def finish(self,phase,reason,restored,now):
        self.active=False;self.phase=phase;self.reason=reason;self.restored=restored;self.command=None
        self.last_result={'state':phase,'reason':reason,'receiver':self.target,'baseline_db':self.baseline,
                          'trial_db':self.trial_gain,'restored':restored,'duration_seconds':round(now-self.started,1),
                          'sample_counts':[len(x) for x in self.samples],**summarize(self.samples)}
    def issue(self,kind,gain,now):
        self.command=kind;self.phase='tuning' if kind=='test' else 'restoring';self.reason='Awaiting native '+kind+' acknowledgment'
        if kind=='test':self.changed=True
        else:self.restore_deadline=now+ROLLBACK_TIMEOUT
        return (kind,self.target,gain)
    def ack(self,kind,ack,now):
        if self.command!=kind:return
        self.command=None;want=self.trial_gain if kind=='test' else self.baseline
        ok=ack is not None and ack.get('rc')==0 and ack.get('actual')==round(want*10)
        self.previous=None
        if kind=='test':
            if not ok:self.cancel('Trial gain rejected or acknowledgment uncertain')
            self.phase='settle_trial';self.deadline=now+(SETTLE_SECONDS if ok else 0)
            self.reason='Settling trial gain' if ok else 'Trial acknowledgment uncertain; restoring baseline'
        elif ok:
            self.phase='settle_restore';self.deadline=now+SETTLE_SECONDS;self.reason='Baseline acknowledged; waiting for fresh telemetry'
        else:
            self.phase='rollback_wait';self.reason='Rollback acknowledgment uncertain; verify or restore by guarded restart'
    def step(self,s,now):
        if not self.active or self.command:return None
        i,j=self.target,self.control
        gains=[status(s,k) for k in (i,j)]
        same=tuple(r['connections'] for r in s['receivers'])==self.epochs
        stable=s['mlat']['selected']==j and same and all(healthy(s,k) for k in (i,j)) and gains[1]['gain_db']==self.reference_gain and s['merge']['mode']=='union'
        if not stable:self.cancel('Receiver/clock/control condition changed')
        if now-self.started>3*self.duration+4*SETTLE_SECONDS+ROLLBACK_TIMEOUT+60:self.cancel('Experiment reached time limit')
        actual=gains[0].get('gain_db') if gains[0] else None
        if self.phase=='rollback_wait':
            if actual==self.baseline and healthy(s,i) and (not same or now>self.restore_deadline-ROLLBACK_TIMEOUT+SETTLE_SECONDS):
                self.finish('cancelled','Baseline verified after uncertain rollback',True,now)
            elif now>=self.restore_deadline:
                self.finish('rollback_required','Baseline could not be verified; guarded restart requested if safe',False,now)
                return ('restart',i,self.baseline)
            return
        if self.phase=='settle_restore':
            if now<self.deadline:return
            if actual!=self.baseline or not healthy(s,i):
                self.cancel('Baseline acknowledgement not corroborated by fresh status')
                self.phase='rollback_wait';self.restore_deadline=now+ROLLBACK_TIMEOUT;return
            self.restored=True;self.changed=False
            if self.cancel_reason:self.finish('cancelled',self.cancel_reason,True,now);return
            self.phase='recovery';self.deadline=now+self.duration;self.previous=None;self.reason='Baseline A restored; confirming matched control'
        if self.cancel_reason:
            if not self.changed:self.finish('cancelled',self.cancel_reason,actual==self.baseline,now);return
            # Never tune an elected source, even while cancelling.
            if s['mlat']['selected']!=i and gains[0] and healthy(s,i) and same:return self.issue('restore',self.baseline,now)
            self.phase='rollback_wait';self.restore_deadline=now+ROLLBACK_TIMEOUT;self.reason='Waiting to verify baseline or restart safely';return
        if self.phase=='settle_trial':
            if now<self.deadline:return
            if actual!=self.trial_gain:self.cancel('Trial status does not match acknowledgement');return
            self.phase='trial';self.deadline=now+self.duration;self.previous=None;self.reason='Trial B; comparing to same-time control'
        if self.phase not in ('baseline','trial','recovery'):return
        expected=self.trial_gain if self.phase=='trial' else self.baseline
        if actual!=expected:self.cancel('Unexpected runtime gain');return
        arm=('baseline','trial','recovery').index(self.phase)
        rs=s['receivers'];u=s['comparison']['union']
        if self.previous is None:self.previous=(now,rs[i]['frames'],rs[j]['frames'])
        elif now-self.previous[0]>=SAMPLE_SECONDS:
            t,a,b=self.previous;da=rs[i]['frames']-a;db=rs[j]['frames']-b
            self.previous=(now,rs[i]['frames'],rs[j]['frames'])
            if now-t<=2*SAMPLE_SECONDS and da>=0 and db>=max(5,now-t) and u>0:
                self.samples[arm].append((band(u),da/db))
        if now>=self.deadline:
            if self.phase=='baseline':
                if len(self.samples[0])<4:self.finish('inconclusive','Insufficient baseline traffic; no gain changed',True,now);return
                return self.issue('test',self.trial_gain,now)
            if self.phase=='trial':return self.issue('restore',self.baseline,now)
            self.finish('complete','Baseline restored; experiment finished',True,now)
    def view(self,now):
        return {'active':self.active,'phase':self.phase,'reason':self.reason,'receiver':self.target,'control_receiver':self.control,
                'baseline_db':self.baseline,'trial_db':self.trial_gain,'remaining_seconds':max(0,round(self.deadline-now)) if self.active and self.deadline is not None else None,
                'sample_counts':[len(x) for x in self.samples],'cancel_requested':bool(self.cancel_reason),
                'last_result':self.last_result}
