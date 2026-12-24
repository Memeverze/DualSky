"""Observational RF reports; no hardware tuning, clock changes or packet injection."""
import collections
import math
import statistics
import time
from geometry import percentile

BEARINGS=('N','NE','E','SE','S','SW','W','NW')
RANGES=('0–25','25–50','50–100','100–150','150+')
ALTITUDES=('<10k','10–20k','20–30k','30k+')
def finite(v):return type(v) in (int,float) and math.isfinite(v)
def label_frame(f):
    if f.kind==0x31:return 'Mode A/C or heartbeat'
    if f.kind in (0x32,0x33) and f.payload:return 'DF'+str(f.payload[0]>>3)
    return 'Other'

def grouped(aircraft):
    def bucket(a,k):
        if k=='bearing' and finite(a.get('bearing')):return BEARINGS[int((a['bearing']+22.5)%360//45)]
        if k=='range' and finite(a.get('range_nm')) and a['range_nm']>=0:
            return RANGES[sum(a['range_nm']>=n for n in (25,50,100,150))]
        if k=='altitude' and finite(a.get('altitude')):return ALTITUDES[sum(a['altitude']>=n for n in (10000,20000,30000))]
        return 'Unknown'
    result={}
    for k,labels in [('bearing',BEARINGS),('range',RANGES),('altitude',ALTITUDES)]:
        groups={x:{'label':x,'only':[0,0],'shared':0,'delta':[],'ranges':[[],[]]} for x in (*labels,'Unknown')}
        for a in aircraft:
            g=groups[bucket(a,k)];r=a.get('receivers')
            for i,v in enumerate(a.get('range_by_receiver',[])[:2]):
                if r and r[i] and finite(v) and v>=0:g['ranges'][i].append(v)
            if r==[True,True]:
                g['shared']+=1
                if finite(a.get('delta_db')):g['delta'].append(a['delta_db'])
            elif r==[True,False]:g['only'][0]+=1
            elif r==[False,True]:g['only'][1]+=1
        for g in groups.values():
            g['median_delta_db']=percentile(g.pop('delta'),.5)
            rr=g.pop('ranges');g['range_p95_nm']=[percentile(v,.95) for v in rr];g['range_samples']=[len(v) for v in rr]
        result[k]=list(groups.values())
    return result

def healthy(row):
    rx=row.get('rx',[]);lab=row.get('rf_lab',{})
    if lab.get('trial',{}).get('active') or any(lab.get('tuning_exclusion_s',[])):return False
    return len(rx)==2 and all(r.get('state') in ('online','silent') and r.get('profile')=='full' and finite(r.get('http_age')) and 0<=r['http_age']<=10 and finite(r.get('rate')) and r['rate']>=0 for r in rx)

def band(n):return sum(n>=v for v in (3,6,11,21,41))
def report(rows,now=None):
    """Comparable traffic bands, full/full only, no gap interpolation.
    Baseline excludes latest 30 minutes. Alert needs >=10 recent, >=30 baseline
    and baseline samples from >=3 separate local dates, not just snapshots.
    """
    now=time.time() if now is None else now
    recent=collections.defaultdict(list);base=collections.defaultdict(list)
    periods={h:[] for h in (1,24,168,336)}
    geo=collections.defaultdict(lambda:{'only':[0,0],'shared':0,'p95':[[],[]],'range_samples':[0,0],'snapshots':0})
    for row in rows:
        ts=row.get('ts');n=row.get('union')
        if not finite(ts) or not finite(n) or not 0<=now-ts<=336*3600 or not healthy(row):continue
        rx=row['rx'];rates=[r['rate'] for r in rx]
        if n>0 and sum(rates)>0:
            sample=(ts,rates[0]/sum(rates),*[r.get('noise') for r in rx])
            (recent if now-ts<=1800 else base)[band(n)].append(sample)
        for k,groups in row.get('rf_lab',{}).get('groups',{}).items():
            labels={'bearing':BEARINGS,'range':RANGES,'altitude':ALTITUDES}.get(k)
            if labels is None:continue
            for item in groups:
                label=item.get('label')
                if label not in (*labels,'Unknown'):continue
                g=geo[(k,label)]
                only=item.get('only',[0,0]);shared=item.get('shared',0)
                if len(only)!=2 or not all(finite(x) and x>=0 for x in (*only,shared)):continue
                if sum(only)+shared==0:continue
                g['snapshots']+=1;g['shared']+=shared
                for i,v in enumerate(only):g['only'][i]+=v
                for i,v in enumerate(item.get('range_p95_nm',[])[:2]):
                    if finite(v):g['p95'][i].append(v)
                for i,v in enumerate(item.get('range_samples',[])[:2]):
                    if finite(v) and v>=0:g['range_samples'][i]+=v
        for h in periods:
            if now-ts<=h*3600:periods[h].append((ts,rates[0],rates[1],n))
    summary=[]
    for h,rs in periods.items():
        ns=len(rs)
        summary.append({'hours':h,'samples':ns,'coverage_minutes':round(sum(b[0]-a[0] for a,b in zip(rs,rs[1:]) if 0<b[0]-a[0]<=90)/60,1),
                        'median_rates':[percentile([r[i+1] for r in rs],.5) for i in (0,1)],
                        'median_union':percentile([r[3] for r in rs],.5)})
    alerts=[]
    for k,rs in recent.items():
        bs=base[k];days=len({time.strftime('%Y-%m-%d',time.localtime(r[0])) for r in bs})
        # Need observations spanning at least 5 minutes, not a rapid burst.
        if len(rs)<10 or len(bs)<30 or days<3 or max(x[0] for x in rs)-min(x[0] for x in rs)<300:continue
        p=statistics.median(r[1] for r in rs);q=statistics.median(r[1] for r in bs)
        if abs(p-q)>=.15:alerts.append({'kind':'relative frame share','receiver':0 if p<q else 1,'change':round(-abs(p-q)*100,1),'unit':'percentage points','band':k,'recent':len(rs),'baseline':len(bs),'days':days})
        for i in (0,1):
            a=[r[i+2] for r in rs if finite(r[i+2])];b=[r[i+2] for r in bs if finite(r[i+2])]
            if len(a)>=10 and len(b)>=30 and statistics.median(a)-statistics.median(b)>=6:
                alerts.append({'kind':'noise rise','receiver':i,'change':round(statistics.median(a)-statistics.median(b),1),'unit':'dB','band':k,'recent':len(a),'baseline':len(b),'days':days})
    groups=collections.defaultdict(list)
    for (k,label),g in sorted(geo.items()):
        groups[k].append({'label':label,'only':g['only'],'shared':g['shared'],'snapshots':g['snapshots'],
                          'range_samples':g['range_samples'],'median_snapshot_p95_nm':[percentile(v,.5) for v in g['p95']]})
    return {'updated':now,'periods':summary,'groups_14d':dict(groups),'alerts':alerts,'status':'Observational; full/full only; traffic matched; changes are not proof of hardware failure'}

def gain_plan(snap):
    selected=snap.get('mlat',{}).get('selected')
    if selected not in (0,1):return {'status':'Wait for an elected MLAT clock'}
    target=1-selected
    rx=snap['receivers'][target];link=snap['cooperative']['decoders'][target]
    if rx['state']!='online' or rx['profile']!='full' or not link.get('available') or not link.get('status'):return {'status':'Need healthy non-elected receiver and current tuner telemetry'}
    gain=link['status'].get('gain_db');steps=sorted(set(v for v in link.get('gain_steps_db',[]) if finite(v) and 0<=v<=60))
    if not finite(gain) or gain not in steps:return {'status':'Need exact manual gain step; auto-gain is not a stable baseline'}
    lower=[v for v in steps if v<gain]
    upper=[v for v in steps if v>gain]
    return {'status':'Manual A/B/A recommendation only','receiver':target,'baseline_db':gain,
            'trial_db':lower[-1] if lower else upper[0] if upper else None,
            'baseline_minutes':10,'trial_minutes':10,'rollback_minutes':10,
            'reason':'Try one adjacent gain step, then return to baseline; keep the other SDR and MLAT clock unchanged.'}

def operations(snap):
    """Explicitly separate clock health, power states and RF reception."""
    clocks=snap.get('mlat',{}).get('clock_health') or [{},{}]
    profiles=snap.get('analytics',{}).get('power',{}).get('profiles',[])
    pred=snap.get('analytics',{}).get('forecast',[])
    cfg=snap['config']['power']
    local=time.localtime(snap['ts']).tm_hour
    upcoming=[]
    for offset in range(1,7):
        row=next((x for x in pred if x.get('hour')==(local+offset)%24),None)
        if not row or row.get('days',0)<cfg['min_days']:continue
        rates=[row.get('rate_p90'),row.get('rx2_rate_p90')]
        if any(finite(v) and v>cfg['max_rate'] for v in rates) or any(finite(row.get(k)) and row[k]>cfg['max_aircraft'] for k in ('aircraft_p90','rx2_aircraft_p90','union_p90')):
            upcoming.append(row['hour'])
    return {'elected':snap.get('mlat',{}).get('selected'),
            'clock_health':clocks,'profiles':profiles,
            'next_busy_hour_local':upcoming[0] if upcoming else None,
            'forecast_note':'Advisory only; unknown hours are not classified as quiet',
            'power_note':'Profile states are not measured electrical watts; no power meter connected'}
