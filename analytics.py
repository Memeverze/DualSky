"""Forecast from historical, healthy full-power observations; conservative RX2 policy."""
import collections
import math
import statistics
import time
from network_enrichment import validate_providers

DEFAULT_CAPTURE={'max_gib':0,'reserve_gib':1}
DEFAULT_POWER={'mode':'off','max_rate':180,'max_aircraft':5,'quiet_minutes':2,
               'max_sleep_minutes':15,'probe_minutes':2,'min_days':3,'mlat_rx2':False,'mlat_rx1':False,'max_exclusive':1,'prewake_minutes':10,'protect_elected':True}
DEFAULT_ENRICH={'url':'','registry':'aircraft_registry.csv','max_age_seconds':30,'shadow_assist':False}

def validate_settings(cfg):
    for name,default in [('capture',DEFAULT_CAPTURE),('power',DEFAULT_POWER),('enrichment',DEFAULT_ENRICH)]:
        current=cfg.setdefault(name,{})
        if not isinstance(current,dict):raise ValueError(f'Invalid {name} configuration')
        for k,v in default.items():current.setdefault(k,v)
    c,p,e=(cfg[n] for n in ('capture','power','enrichment'))
    def bound(obj,key,lo,hi):
        v=obj[key]
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not lo<=v<=hi:
            raise ValueError(f'Invalid {key}: expected {lo}–{hi}')
    bound(c,'max_gib',0,10000);bound(c,'reserve_gib',.1,1000)
    if p['mode'] not in ('off','standby','eco','aggressive'):raise ValueError('Invalid power mode')
    for key,lo,hi in [('max_rate',1,10000),('max_aircraft',0,1000),('quiet_minutes',1,120),
                      ('max_sleep_minutes',5,120),('probe_minutes',1,60),('min_days',3,14)]:
        bound(p,key,lo,hi)
    bound(p,'max_exclusive',0,20);bound(p,'prewake_minutes',0,45)
    if type(p['protect_elected']) is not bool:raise ValueError('Invalid elected-clock protection')
    if not isinstance(p['mlat_rx2'],bool) or not isinstance(p['mlat_rx1'],bool):raise ValueError('Invalid MLAT lock')
    if not isinstance(e['url'],str) or len(e['url'])>1000 or (e['url'] and not e['url'].startswith(('http://','https://'))):raise ValueError('Enrichment requires an HTTP(S) URL')
    if not isinstance(e['registry'],str) or len(e['registry'])>500:raise ValueError('Invalid registry file')
    bound(e,'max_age_seconds',5,60)
    e['providers']=validate_providers(e.get('providers',{}))
    if type(e['shadow_assist']) is not bool:raise ValueError('Invalid network shadow assist setting')
    cfg['retention_days']=max(14,cfg['retention_days'])
    return cfg

def quantile(v,q):
    v=sorted(v)
    return round(v[math.ceil(q*len(v))-1],2) if v else None

def forecast(rows,now=None):
    """Hourly typical values by local hour, with day coverage, P90 and RX2 benefit."""
    now=time.time() if now is None else now
    by=collections.defaultdict(list)
    for row in rows:
        ts=row.get('ts',0)
        if not now-14*86400<=ts<=now:continue
        rx=row.get('rx',[])
        if len(rx)!=2:continue
        # Require simultaneous healthy observations with both at normal tuning.
        # Silent-but-connected is acceptable: otherwise quiet hours are biased.
        if any(r.get('state') not in ('online','silent') or r.get('profile','full')!='full' or r.get('http_age',0) is None or r.get('http_age',0)>10 for r in rx):
            continue
        if not all(isinstance(r.get('rate'),(int,float)) and isinstance(r.get('aircraft'),(int,float)) for r in rx):continue
        tm=time.localtime(ts)
        by[(tm.tm_hour,tm.tm_year,tm.tm_yday)].append((ts,rx[0]['rate'],rx[0]['aircraft'],row['only'][1],row['union'],rx[0].get('p95_nm'),rx[1].get('p95_nm'),rx[1]['rate'],rx[1]['aircraft'],row['only'][0]))
    hourly=[]
    for hour in range(24):
        days=[]
        for key,items in by.items():
            if key[0]!=hour:continue
            # Require at least fifteen minutes of actual observations; gaps
            # cannot masquerade as full coverage. ~30s default cadence.
            times=sorted(x[0] for x in items)
            coverage=sum(min(60,max(0,b-a)) for a,b in zip(times,times[1:]))
            if coverage<15*60:continue
            days.append(items)
        samples=[r for day in days for r in day]
        def pct(i,q):return quantile([r[i] for r in samples if r[i] is not None],q)
        hourly.append({'hour':hour,'days':len(days),'samples':len(samples),
                       'rate_p50':pct(1,.5),'rate_p90':pct(1,.9),'aircraft_p90':pct(2,.9),
                       'rx2_only_p90':pct(3,.9),'union_p50':pct(4,.5),
                       'rx1_range_p50':pct(5,.5),'rx2_range_p50':pct(6,.5),
                       'rx2_rate_p90':pct(7,.9),'rx2_aircraft_p90':pct(8,.9),'rx1_only_p90':pct(9,.9),'union_p90':pct(4,.9)})
    return hourly

class PowerPolicy:
    def __init__(self):
        self.profile='full'
        self.reason='Power management disabled'
        self.quiet_since=None
        self.changed=0
        self.probe_until=0

    def update(self,now,cfg,snap,prediction,rx2_clients=0,manual_hold=False):
        rx1,rx2=snap['receivers']
        def wake(reason):
            self.quiet_since=None
            if self.profile!='full':
                self.profile='full';self.changed=now
                self.probe_until=now+cfg['probe_minutes']*60
            self.reason=reason
            return self.profile
        if cfg['mode']=='off':return wake('Power management disabled')
        if manual_hold:return wake('Manual override')
        if cfg['mlat_rx2'] or rx2_clients:return wake('RX2 individual feed / MLAT protected')
        if snap['merge']['mode']!='union':return wake('Only union feed is eligible')
        if not rx1['desired'] or not rx2['desired']:return wake('Both receivers must be requested')
        if not rx1['identity_verified'] or not rx1['connected'] or rx1['state']!='online' or rx1['http_age'] is None or rx1['http_age']>10:
            return wake('RX1 not healthy; restore RX2')
        # Protect any observed rise in traffic; don't rely on old forecasts.
        if rx1['rate']>cfg['max_rate'] or rx1['aircraft']>cfg['max_aircraft']:
            return wake('Live traffic above low-traffic thresholds')
        if not prediction or prediction['days']<cfg['min_days'] or prediction['rate_p90'] is None:
            return wake('Learning: insufficient healthy historical days')
        if prediction['rate_p90']>cfg['max_rate'] or prediction['aircraft_p90']>cfg['max_aircraft'] or prediction['rx2_only_p90']>0:
            return wake('Forecast indicates traffic or RX2 diversity benefit')
        target='standby' if cfg['mode']=='standby' else 'eco'
        if self.profile!='full':
            if self.profile!=target:return wake('Power profile changed')
            if now-self.changed>=cfg['max_sleep_minutes']*60:return wake('Scheduled full-power coverage probe')
            if self.profile=='eco' and (rx2['state'] in ('retrying','missing','mismatch','ambiguous','discovery_error') or snap['comparison']['only'][1]>0):
                return wake('RX2 reception/health requires full power')
            self.reason='Low traffic and historically low RX2 benefit'
            return self.profile
        if now<self.probe_until:return wake('Full-power coverage probe')
        if rx2['state'] not in ('online','silent') or not rx2['identity_verified'] or not rx2['connected'] or rx2['http_age'] is None or rx2['http_age']>10:
            return wake('RX2 not ready for comparison')
        if snap['comparison']['only'][1]>0:return wake('RX2 currently hears exclusive aircraft')
        if self.quiet_since is None:self.quiet_since=now
        if now-self.quiet_since<cfg['quiet_minutes']*60:
            self.reason='Observing sustained quiet period'
            return self.profile
        self.profile=target;self.changed=now;self.reason='Low traffic confirmed; RX1 remains full power'
        return self.profile

class DualPowerPolicy:
    """Opt-in staged dual-receiver power policy. Never requests both standby."""
    def __init__(self):
        self.profiles=('full','full')
        self.reason='Power management disabled'
        self.quiet_since=None
        self.changed=None
        self.probe_until=0
        self.survivor=None
        self.last_mode=None

    def update(self,now,cfg,snap,pred,protected,selected,manual_hold=False):
        r=snap['receivers']
        def wake(reason):
            self.quiet_since=None
            if self.profiles!=('full','full'):
                self.changed=now
                self.probe_until=now+cfg['probe_minutes']*60
            self.profiles=('full','full');self.survivor=None;self.reason=reason
            return self.profiles
        old_mode=self.last_mode;self.last_mode=cfg['mode']
        if cfg['mode']=='off':return wake('Power management disabled')
        if old_mode is not None and old_mode!=cfg['mode']:return wake('Power mode changed; restore full profile first')
        if manual_hold:return wake('Manual override')
        if snap['merge']['mode']!='union':return wake('Non-union Beast feed protected')
        if not all(x['desired'] for x in r):return wake('Both receivers must be requested')
        def healthy(x):
            return x['identity_verified'] and x['connected'] and x['state'] in ('online','silent') and x['http_age'] is not None and x['http_age']<=15
        live=[i for i,x in enumerate(r) if healthy(x)]
        if not live:return wake('No healthy receiver — restore both')
        active=self.survivor if self.survivor is not None else selected if selected in live else live[0]
        if active not in live:
            # Expected transition from full to eco: the manager stages changes,
            # and temporarily retains the other source. Do not abort a plan
            # merely because a known profile restart is in progress.
            if r[active]['state'] in ('starting','verifying','connecting') and self.changed is not None and now-self.changed<45:
                self.reason='Waiting for staged profile restart'
                return self.profiles
            return wake('Active source not healthy — restore both')
        # Protect currently active individual output / static MLAT clients.
        if protected[0] and protected[1]:return wake('Both individual streams protected')
        # The common signal thresholds are configurable; aggressive mode uses
        # shorter dwell and permits cold-start live decisions.
        aggressive=cfg['mode']=='aggressive'
        if any(r[i]['rate']>cfg['max_rate'] or r[i]['aircraft']>cfg['max_aircraft'] for i in live):
            return wake('Live traffic exceeds low-traffic limits')
        if snap['comparison']['union']>cfg['max_aircraft']:
            return wake('Combined aircraft count exceeds limit')
        if pred is None or pred['days']<cfg['min_days'] or pred['rate_p90'] is None:
            if not aggressive:return wake('Learning: insufficient historical days')
        elif max(pred['rate_p90'],pred.get('rx2_rate_p90') or 0)>cfg['max_rate'] or max(pred['aircraft_p90'],pred.get('rx2_aircraft_p90') or 0,pred.get('union_p90') or 0)>cfg['max_aircraft']:
            return wake('Forecast indicates higher traffic')
        if self.profiles!=('full','full'):
            if any(p and self.profiles[i]!='full' for i,p in enumerate(protected)):
                return wake('Protected receiver client connected')
            if self.changed is not None and now-self.changed>=cfg['max_sleep_minutes']*60:
                return wake('Periodic full-power coverage probe')
            # Selected standby survivor must continue delivering Mode S; loss 
            # or silence is a reason for a full-power probe, not further saving.
            if self.survivor is not None and r[self.survivor]['state']=='silent' and not aggressive:
                return wake('Surviving receiver is silent — restore diversity')
            if cfg['mode']=='aggressive' and 'standby' not in self.profiles and now-self.changed>=cfg['quiet_minutes']*60:
                if len(live)!=2:return self.profiles
                # Elect current source (usually the stronger receiver). A
                # protected other receiver cannot be slept.
                keeper=selected if selected in live else max(live,key=lambda i:r[i]['rate'])
                if protected[1-keeper]:
                    self.reason='Eco retained: other individual output protected'
                    return self.profiles
                if snap['comparison']['only'][1-keeper]>cfg['max_exclusive']:
                    self.reason='Eco retained: secondary hears exclusive aircraft'
                    return self.profiles
                self.survivor=keeper
                self.profiles=tuple('full' if protected[i] else 'eco' if i==keeper else 'standby' for i in (0,1))
                self.changed=now
                self.reason='Aggressive standby: weaker/non-elected receiver asleep'
            else:
                self.reason='Low-traffic profile active; periodic coverage probe scheduled'
            return self.profiles
        if now<self.probe_until:return wake('Full-power coverage probe')
        if len(live)!=2:return wake('Waiting for paired comparison')
        if self.quiet_since is None:self.quiet_since=now
        if now-self.quiet_since<cfg['quiet_minutes']*60:
            self.reason='Observing sustained quiet traffic'
            return self.profiles
        keeper=selected if selected in live else max(live,key=lambda i:r[i]['rate'])
        if cfg['mode']=='standby':
            if protected[1-keeper]:return wake('Other receiver protected by an individual client')
            if snap['comparison']['only'][1-keeper]>cfg['max_exclusive']:return wake('Other receiver has exclusive targets')
            if pred and not aggressive and (pred.get('rx2_only_p90' if keeper==0 else 'rx1_only_p90') or 0)>cfg['max_exclusive']:
                return wake('Historical diversity benefit exceeds limit')
            self.survivor=keeper
            self.profiles=tuple('full' if protected[i] else 'eco' if i==keeper else 'standby' for i in (0,1))
        else:
            self.survivor=None
            self.profiles=tuple('full' if protected[i] else 'eco' for i in (0,1))
        self.changed=now
        self.reason='Quiet traffic confirmed: staged low-power operation'
        return self.profiles

def forecast_guard(prediction,forecast_time,ts,cfg):
    """Known impending busy hours always wake both, including aggressive mode.
    Unknown next hour stays advisory in aggressive mode; conservative modes
    require coverage. No interpolation, no claim to predict exact aircraft."""
    if len(prediction)!=24 or not forecast_time or not 0<=ts-forecast_time<600:return None,False
    tm=time.localtime(ts);hour=tm.tm_hour
    current=prediction[hour]
    lead=cfg.get('prewake_minutes',10)
    if lead and tm.tm_min>=60-lead:
        nxt=prediction[(hour+1)%24]
        sufficient=(nxt.get('days',0)>=cfg['min_days'] and nxt.get('rate_p90') is not None and nxt.get('aircraft_p90') is not None)
        if sufficient:
            rates=[nxt.get('rate_p90'),nxt.get('rx2_rate_p90')]
            aircraft=[nxt.get(k) for k in ('aircraft_p90','rx2_aircraft_p90','union_p90')]
            if any(v is not None and v>cfg['max_rate'] for v in rates) or any(v is not None and v>cfg['max_aircraft'] for v in aircraft):
                return current,True
        elif cfg['mode']!='aggressive':return None,False
    return current,False
