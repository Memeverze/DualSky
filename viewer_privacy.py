"""Positive allowlist for every unprivileged dashboard response.

No raw aircraft, receiver coordinates/identities, output ports, names,
directional coverage, paths, IPs, precise location-bearing data or arbitrary
nested strings are copied. New admin snapshot fields are private by default.
"""
import math

def numeric(value,step=1):
    try:
        if type(value) not in (int,float) or not math.isfinite(value):return None
        return round(value/step)*step
    except (OverflowError,ValueError):return None

def fields(row, names):
    return {key:numeric(row.get(key),step) for key,step in names.items()}

RX_FIELDS={'aircraft':1,'rate':5,'p95_nm':10,'signal':1,'noise':1}
COMPARISON_FIELDS={'union':1,'shared':1,'gain_over_best':1}
MERGE_FIELDS={'rate':5,'frames':100,'duplicates':100}

def receiver(row,index):
    state=row.get('state')
    status='online' if state=='online' else 'idle' if state in ('silent','standby','stopped') else 'unavailable'
    return {'name':f'RX{index+1}','state':status,**fields(row,RX_FIELDS)}

def public_state(snap,version,days):
    c=snap.get('comparison',{})
    only=c.get('only',[])
    return {'version':version,'ts':numeric(snap.get('ts')),'uptime':numeric(snap.get('uptime'),60),'demo':False,
            'site':{'name':'Receiver station','latitude':None,'longitude':None},
            'receivers':[receiver(r,i) for i,r in enumerate(snap.get('receivers',[])[:2])],
            'aircraft':[],'outputs':[],
            'comparison':{**fields(c,COMPARISON_FIELDS),'only':[numeric(only[i]) if i<len(only) else None for i in range(2)]},
            'merge':fields(snap.get('merge',{}),MERGE_FIELDS),
            'config':{'retention_days':days}}

def public_history(rows):
    return [{'ts':numeric(r.get('ts')),'union':numeric(r.get('union')),'output_rate':numeric(r.get('output_rate'),5),
             'rx':[fields(x,RX_FIELDS) for x in r.get('rx',[])[:2]]} for r in rows]
