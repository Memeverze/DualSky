"""Experimental explainable receiver-quality score; never changes Beast bytes."""
import collections
import math
import statistics
import time
from mlat_feedback_bridge import finite

def clamp(v):return max(-1,min(1,v))
def med(values):
    v=[x for x in values if x is not None]
    return statistics.median(v) if v else None

def signed_fraction(a,b,scale=.2):
    return clamp((b-a)/(max(1,a,b)*scale))

class NetworkEvidence:
    """Only learn from the elected clock after a full statistics interval.
    Compare overlapping providers, comparable rates and fresh full-power epochs.
    No probing, no invented challenger observations; history is process-local.
    """
    def __init__(self):
        self.samples=[{},{}]
        self.signature=None
    def reset(self):
        self.samples=[{},{}]
    def update(self,doc,route,receivers,now,signature,max_age):
        if signature!=self.signature:
            self.signature=signature;self.reset()
        for i in (0,1):
            self.samples[i]={h:s for h,s in self.samples[i].items() if 0<=now-s['at']<=max_age}
        if doc and abs(now-doc['generated_at'])<=90:
            s=route.get('selected');since=route.get('last_change')
            if s in (0,1) and finite(since) and receivers[s].get('profile')=='full':
                r=receivers[s]
                if r.get('connected') and r.get('identity_verified') and r.get('connections')==route.get('epoch'):
                    for x in doc['networks']:
                        if x['at']<since+doc['stats_window_seconds']+90 or x['at']>now or x['message_rate']<=0:continue
                        prev=self.samples[s].get(x['host'])
                        if not prev or x['at']>prev['at']:
                            self.samples[s][x['host']]=dict(x)
        matched=[]
        for h in sorted(set(self.samples[0])&set(self.samples[1])):
            a,b=self.samples[0][h],self.samples[1][h]
            if min(a['peer_count'],b['peer_count'])<=0 or min(a['message_rate'],b['message_rate'])<1:continue
            if min(a['message_rate'],b['message_rate'])/max(a['message_rate'],b['message_rate'])<.67:continue
            # Same provider only; returned positions are traffic-dependent.
            # Cap its influence and normalize by observed input rate. Never
            # interpret peer counts as unique RF sites or score as accuracy.
            peer=signed_fraction(a['peer_count'],b['peer_count'],.5)
            out=clamp((a['outlier_percent']-b['outlier_percent'])/5)
            timeout=clamp((a['bad_sync_timeout']-b['bad_sync_timeout'])/60)
            pos=signed_fraction(a['positions_per_minute']/a['message_rate'],b['positions_per_minute']/b['message_rate'],.5)
            matched.append((h,.25*peer+.3*out+.3*timeout+.15*pos))
        ready=len(matched)>=2
        return {'ready':ready,'delta':round(10*statistics.median([v for _,v in matched]),2) if ready else None,
                'networks':[h for h,_ in matched],'counts':[len(x) for x in self.samples],
                'last_sample':[max((v['at'] for v in rows.values()),default=None) for rows in self.samples],
                'reason':'Comparable recent network evidence' if ready else 'Need full-interval samples on both elected receivers, with ≥2 common peers/providers and comparable traffic'}

class CompositeQuality:
    """A bounded rolling paired-telemetry comparison. Neutral missing components."""
    def __init__(self):
        self.rows=collections.deque(maxlen=150)
        self.epoch_sig=None
        self.last_sample=None
        self.connection_state=[None,None]
        self.connection_since=[None,None]
        self.health_rows=collections.deque(maxlen=750)
        self.health_at=None
        self.health_baseline=None
        self.tuning_signature=None
        self.network=NetworkEvidence()
        self.latest={'ready':False,'reason':'Waiting for paired full-power telemetry','scores':[None,None],
                     'delta':None,'components':{},'samples':0,'seconds':0,'preferred':None,
                     'network':{'ready':False,'counts':[0,0],'networks':[],'reason':'Not configured'}}
    def update(self,snap,quality,cfg,mono,feedback=None):
        r=snap['receivers'];wall=snap['ts']
        # A change of physical/tuning identity invalidates old network comparisons.
        settings=snap.get('config',{});tuning=settings.get('receivers',[])
        signature=str((settings.get('site'),tuning, cfg.get('feedback_url')))
        if signature!=self.tuning_signature:
            self.tuning_signature=signature;self.health_rows.clear();self.health_baseline=None;self.health_at=None
        full=all(x.get('profile')=='full' and x.get('desired',True) for x in r)
        if not full:self.health_baseline=None
        elif self.health_at is None or mono-self.health_at>=5:
            clocks=snap.get('mlat',{}).get('clock_health',[])
            counters=[(x.get('connections',0),x.get('restarts',0),
                       clocks[i].get('confirmed_resets',0) if len(clocks)>i else 0) for i,x in enumerate(r)]
            increments=[0,0] if self.health_baseline is None else [
                sum(max(0,a-b) for a,b in zip(counters[i],self.health_baseline[i])) for i in (0,1)]
            health=[bool(x.get('identity_verified') and x.get('connected') and x.get('state') in ('online','silent')
                         and finite(x.get('http_age')) and x['http_age']<=15) for x in r]
            self.health_rows.append((mono,health,increments))
            self.health_baseline=counters;self.health_at=mono
        while self.health_rows and self.health_rows[0][0]<mono-3600:self.health_rows.popleft()
        health_fraction=[sum(x[1][i] for x in self.health_rows)/len(self.health_rows) if self.health_rows else None for i in (0,1)]
        disruptions=[sum(x[2][i] for x in self.health_rows) for i in (0,1)]
        epoch_sig=tuple((x.get('connections'),x.get('profile'),x.get('identity_verified'),x.get('connected'),x.get('gain'),x.get('ppm')) for x in r)+(signature,)
        for i,x in enumerate(r):
            state=(x.get('connections'),x.get('connected'),x.get('restarts'))
            if state!=self.connection_state[i]:
                old=self.connection_state[i]
                self.connection_state[i]=state
                self.connection_since[i]=mono if old is not None else mono-min(300,max(0,x.get('uptime') or 0))
        if epoch_sig!=self.epoch_sig:
            self.epoch_sig=epoch_sig;self.rows.clear();self.last_sample=None
        good=all(x.get('profile')=='full' and x.get('identity_verified') and x.get('connected')
                 and x.get('state') in ('online','silent') and finite(x.get('http_age')) and 0<=x['http_age']<=10 for x in r)
        net=self.network.update(feedback if cfg.get('feedback_url') else None,snap['mlat'],r,wall,signature,cfg.get('feedback_max_age_seconds',10800))
        if not cfg.get('feedback_url'):net={**net,'reason':'Optional feedback bridge not configured'}
        if not good:
            self.rows.clear();self.last_sample=None
        elif self.last_sample is None or mono-self.last_sample>=5:
            clean=[];noise=[];stability=[]
            for i,x in enumerate(r):
                c,p=x.get('accepted_clean'),x.get('accepted_repaired')
                clean.append(c/(c+p) if finite(c) and finite(p) and c>=0 and p>=0 and c+p>=25 else None)
                n=x.get('noise');noise.append(n if finite(n) and -100<=n<0 else None)
                dropped,total=x.get('samples_dropped'),x.get('samples_processed')
                up=x.get('uptime')
                stability.append(max(0,min(1,up/300,(mono-self.connection_since[i])/300))*(1-min(1,100*dropped/max(1,total)))
                                 if all(finite(y) for y in (up,dropped,total)) and up>=0 and dropped>=0 and total>0 else None)
            counts=snap['comparison'].get('only',[0,0])
            union=snap['comparison'].get('union',0)
            cover=clamp((counts[1]-counts[0])/max(5,union)/.2)
            rr=[x.get('p95_nm') for x in r]
            range_adv=signed_fraction(*rr,.25) if all(finite(x) and x>0 for x in rr) and all(x.get('positions',0)>=5 for x in r) else None
            coverage=.6*cover+.4*range_adv if range_adv is not None else cover
            self.rows.append({'at':mono,'clean':clean,'noise':noise,'coverage':coverage,'stability':stability})
            self.last_sample=mono
        while self.rows and self.rows[0]['at']<mono-cfg['window_seconds']:self.rows.popleft()
        seconds=self.rows[-1]['at']-self.rows[0]['at'] if len(self.rows)>1 else 0
        clean=[med([x['clean'][i] for x in self.rows]) for i in (0,1)]
        noise=[med([x['noise'][i] for x in self.rows]) for i in (0,1)]
        stable=[med([x['stability'][i] for x in self.rows]) for i in (0,1)]
        stable=[.5*stable[i]+.25*health_fraction[i]+.25*max(0,1-.15*disruptions[i])
                if stable[i] is not None and health_fraction[i] is not None else None for i in (0,1)]
        snr=quality.get('median_snr_delta_db');wins=quality.get('snr_win_fraction',[None,None]);rates=quality['mode_s_rate']
        sv=(.75*clamp(snr/6)+.25*(wins[1]-wins[0])) if finite(snr) and all(finite(x) for x in wins) else None
        terms={'matched_snr':35*sv if sv is not None else None,
               'mode_s_rate':25*signed_fraction(*rates,.30) if max(rates)>0 else None,
               'clean_fraction':20*clamp((clean[1]-clean[0])/.05) if all(x is not None for x in clean) else None,
               'coverage':10*med([x['coverage'] for x in self.rows]) if self.rows else None,
               'stability':10*clamp((stable[1]-stable[0])/.5) if all(x is not None for x in stable) else None}
        usable=good and seconds>=25 and len(self.rows)>=6 and quality.get('snr_pairs',0)>=cfg['min_pairs'] and all(x is not None for x in noise+clean) and sv is not None
        local=sum(x or 0 for x in terms.values())
        # At most one tenth of score from actual comparable network feedback.
        # Feedback unavailable or stale => local-only score, no fake evidence.
        if net['ready'] and feedback is not None and now_fresh(feedback,wall):
            terms={k:(v*.9 if v is not None else None) for k,v in terms.items()}
            terms['network']=net['delta']
        else:terms['network']=None
        d=sum(x or 0 for x in terms.values())
        preferred=1 if d>=cfg['score_margin'] else 0 if d<=-cfg['score_margin'] else None
        if preferred is not None and rates[preferred]<rates[1-preferred]*cfg['min_rate_ratio']:preferred=None
        reason=('Paired full-power comparison ready' if usable else
                'Waiting for fresh full-power noise, clean-decode telemetry and matched SNR evidence')
        self.latest={'ready':bool(usable),'reason':reason,'scores':[round(50-d/2,1),round(50+d/2,1)] if usable else [None,None],
                     'delta':round(d,2) if usable else None,'local_delta':round(local,2) if usable else None,
                     'components':{k:round(v,2) if v is not None and usable else None for k,v in terms.items()},
                     'samples':len(self.rows),'seconds':round(seconds,1),'preferred':preferred if usable else None,
                     'clean_fraction':clean,'noise':noise,'stability':stable,'hour_health_fraction':health_fraction,'hour_disruptions':disruptions,'network':net}
        return self.latest

def now_fresh(feedback,wall):return 0<=wall-feedback['generated_at']<=90
