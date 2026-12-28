"""Low-cardinality, read-only Prometheus exposition. No identifiers or tokens."""
import math
import re

class Expo:
    def __init__(self):self.families={}
    def add(self,name,help_,kind,value,**labels):
        if type(value) is bool:value=int(value)
        if type(value) not in (int,float):return
        if isinstance(value,float) and not math.isfinite(value):return
        name='dualsky_'+name
        if kind=='counter' and not name.endswith('_total'):name+='_total'
        if kind=='counter' and value<0:return
        # All label keys and values supplied below are fixed enum values.
        if not all(re.fullmatch(r'[A-Za-z0-9_]+',str(v)) for v in labels.values()):raise ValueError('Invalid metric label')
        suffix='{'+','.join(f'{k}="{v}"' for k,v in sorted(labels.items()))+'}' if labels else ''
        family=self.families.setdefault(name,(help_,kind,{}))
        if family[:2]!=(help_,kind):raise ValueError('Inconsistent metric definition')
        family[2][suffix]=value
    def render(self):
        return ''.join(f'# HELP {name} {help_}\n# TYPE {name} {kind}\n'+''.join(f'{name}{labels} {value}\n' for labels,value in values.items()) for name,(help_,kind,values) in self.families.items())

def exposition(s):
    e=Expo()
    def g(n,h,v,**labels):e.add(n,h,'gauge',v,**labels)
    def c(n,h,v,**labels):e.add(n,h,'counter',v,**labels)
    g('up','Manager running.',1);g('demo','Simulated data, not RF.',s.get('demo',False))
    g('process_uptime_seconds','Manager uptime.',s.get('uptime'))
    for i,r in enumerate(s.get('receivers',[])[:2]):
        lab={'receiver':f'RX{i+1}'}
        for k,n,h in [('frames','received_frames','Beast ingress frames'),('bytes','received_bytes','Beast ingress bytes'),('connections','connections','Beast connections'),('restarts','restarts','Decoder restarts'),('selected','selected_frames','Frames selected for combined output')]:
            c('receiver_'+n,h+'.',r.get(k),**lab)
        for k,n,h in [('rate','frames_per_second','Current Beast frame rate'),('aircraft','aircraft','Visible aircraft'),('positions','positions','Visible aircraft with direct range'),('p95_nm','range_p95_nautical_miles','Current 95th percentile direct range'),('max_live_nm','range_max_nautical_miles','Current maximum direct range'),('peak_nm','range_session_peak_nautical_miles','Session peak direct range'),('signal','signal_dbfs','Decoder reported signal'),('noise','noise_dbfs','Decoder reported noise'),('avg_beast_dbfs','beast_amplitude_dbfs','Mean Beast amplitude, not calibrated RF power'),('http_age','telemetry_age_seconds','Age of decoder HTTP response'),('last_frame_age','last_frame_age_seconds','Time since last Beast frame')]:
            g('receiver_'+n,h+'.',r.get(k),**lab)
        for k in ('samples_dropped','samples_processed','accepted_clean','accepted_repaired','bad','unknown_icao','strong_signals'):
            g('receiver_decoder_window_'+k,'Decoder rolling window '+k.replace('_',' ')+', not a cumulative counter.',r.get(k),**lab)
        g('receiver_online','Receiver online.',r.get('state')=='online',**lab)
        g('receiver_identity_verified','Physical SDR identity verified.',r.get('identity_verified',False),**lab)
        for p in ('full','eco','standby'):g('receiver_profile','One-hot current profile.',r.get('profile')==p,profile=p,**lab)
        for name,v in r.get('formats',{}).items():
            if re.fullmatch(r'DF(?:[0-9]|[12][0-9]|3[01])',name):c('receiver_format_frames','Beast ingress frames by downlink format.',v,format=name,**lab)
    comp=s.get('comparison',{});merge=s.get('merge',{})
    for k in ('union','shared','gain_over_best'):g('aircraft_'+k,'Current aircraft '+k.replace('_',' ')+'.',comp.get(k))
    for i,v in enumerate(comp.get('only',[])[:2]):g('aircraft_exclusive','Aircraft observed by one receiver only.',v,receiver=f'RX{i+1}')
    for k in ('frames','duplicates','overload'):c('merge_'+k,'Combined output '+k+'.',merge.get(k))
    for k in ('rate','queue'):g('merge_'+k,'Combined output '+k+'.',merge.get(k))
    for i,o in enumerate(s.get('outputs',[])[:4]):
        lab={'stream':('combined','rx1','rx2','mlat')[i]}
        g('output_clients','Connected output clients.',len(o.get('clients',[])),**lab)
        for k in ('frames','bytes','heartbeats','slow_clients_disconnected'):c('output_'+k,'Output '+k.replace('_',' ')+'.',o.get(k),**lab)
    m=s.get('mlat',{})
    g('mlat_source','Elected hardware clock: 0 none, 1 RX1, 2 RX2.',0 if m.get('selected') not in (0,1) else m['selected']+1)
    g('mlat_settling','Clock is settling.',m.get('settling',False))
    for k in ('source_changes','clock_jumps','heartbeats','invalid_timestamps'):c('mlat_'+k,'MLAT '+k.replace('_',' ')+'.',m.get(k))
    for i,r in enumerate(m.get('clock_health',[])[:2]):
        for k in ('backward_events','quarantined_frames','large_backward_events','confirmed_resets'):c('mlat_clock_'+k,'Clock '+k.replace('_',' ')+'.',r.get(k),receiver=f'RX{i+1}')
        g('mlat_clock_max_backward_seconds','Largest observed backward jump.',r.get('max_backward_seconds'),receiver=f'RX{i+1}')
    t=s.get('timing',{})
    for i,v in enumerate(t.get('first',[])[:3]):c('arrival_order_matches','Cross-receiver host arrival order, not RF time of arrival.',v,first=('rx1','rx2','tie')[i])
    for k in ('median_ms','p05_ms','p95_ms','max_abs_ms'):g('arrival_'+k.replace('_ms','_seconds'),'Host arrival latency statistic in seconds.',t[k]/1000 if isinstance(t.get(k),(int,float)) else None)
    cap=s.get('capture',{})
    for k in ('written','dropped','events_dropped','evicted','io_failures','recoveries'):c('capture_'+k,'Capture '+k.replace('_',' ')+'.',cap.get(k))
    for k in ('bytes','disk_free','queued','unsealed_records'):g('capture_'+k,'Capture '+k.replace('_',' ')+'.',cap.get(k))
    f=s.get('feeder',{})
    g('adsbim_enabled','Optional feeder add-on enabled.',f.get('state')!='disabled')
    g('adsbim_fresh','Feeder aircraft data current.',f.get('state') in ('online','partial'))
    for k in ('aircraft','positions','mlat_positions','shared','local_only','feeder_only','age_seconds'):g('adsbim_'+k,'Feeder '+k.replace('_',' ')+'.',f.get(k))
    rf=s.get('rf_lab',{})
    trial=rf.get('trial') or {}
    g('gain_trial_active','Supervised gain experiment running.',trial.get('active',False))
    for r in rf.get('conditional',{}).get('rows',[]):
        if r.get('format')!='all' or not r.get('eligible'):continue
        for i,v in enumerate(r['conditional_detection_ratio']):g('conditional_detection_ratio','Conditional detection among observed union payload events, not total RF detection.',v,receiver=f'RX{i+1}')
    for i,rows in enumerate(s.get('cooperative',{}).get('candidates',[])[:2]):
        for k in ('received','accepted','rejected','softbit_candidates','peer_cache_candidates'):c('cooperative_candidates_'+k,'Diagnostic candidate '+k.replace('_',' ')+'.',rows.get(k),receiver=f'RX{i+1}')
        for k in ('network_evaluated','network_clean_corroborated','network_unmatched_expired','network_overflow','network_interrupted','network_one_bit_evaluated','network_one_bit_clean_corroborated'):
            c('shadow_'+k,'Shadow evidence '+k.replace('_',' ')+', never transmitted.',rows.get(k),receiver=f'RX{i+1}')
    spatial=s.get('spatial',{})
    g('spatial_enabled','Spatial recording enabled.',spatial.get('enabled'))
    g('spatial_queue','Queued spatial snapshots.',spatial.get('queued'))
    for k in ('recorded_session','dropped_session'):c('spatial_'+k.removesuffix('_session'),'Spatial snapshots '+k+'.',spatial.get(k))
    recorder=s.get('flight_recorder',{})
    g('flight_recorder_enabled','Aggregate flight recorder enabled.',recorder.get('enabled'))
    g('flight_recorder_active','Incident window collecting.',recorder.get('active'))
    for k in ('saved_session','dropped_session'):c('flight_recorder_'+k.removesuffix('_session'),'Incident windows '+k+'.',recorder.get(k))
    for i,link in enumerate(s.get('cooperative',{}).get('decoders',[])[:2]):
        cache=link.get('peer_cache') or {}
        g('native_peer_cache_entries','Fresh native shadow ICAO cache entries.',cache.get('cached'),receiver=f'RX{i+1}')
        for k in ('updates','checks','hits'):
            c('native_peer_cache_'+k,'Native shadow cache '+k+'; decoder-process counter.',cache.get(k),receiver=f'RX{i+1}')
    return e.render()
