"""Opt-in, local-only Mode-S address lookups. No RF or feeder output imports."""
import copy
import email.utils
import http.client
import json
import os
import time
from pathlib import Path

from admin_auth import atomic_private
from enrichment import ICAO, finite, parse_positions

# Fixed HTTPS origins. Never follow redirects or send station coordinates.
PROVIDERS = {
    'adsbfi': ('adsb.fi', 'opendata.adsb.fi', '/api/v2/icao/', 32, 5760, 5760, None),
    'adsblol': ('adsb.lol', 'api.adsb.lol', '/v2/hex/', 1, 500, 7200, 'DUALSKY_ADSBLOL_API_KEY'),
    'airplanes': ('Airplanes.live', 'api.airplanes.live', '/v2/hex/', 32, 500, 7200, 'DUALSKY_AIRPLANES_API_KEY'),
}
MAX_BODY = 1024 * 1024
LOL_BYTES = 2_000_000_000

def defaults():
    return {name: {'enabled': False, 'daily_limit': spec[4]} for name, spec in PROVIDERS.items()}

def validate_providers(settings):
    if not isinstance(settings, dict) or set(settings)-set(PROVIDERS):
        raise ValueError('Unknown network position provider')
    out = defaults()
    for name, row in settings.items():
        if not isinstance(row, dict) or set(row)-{'enabled','daily_limit'}:
            raise ValueError('Invalid network provider configuration')
        out[name].update(row)
        r = out[name]
        if type(r['enabled']) is not bool or type(r['daily_limit']) is not int or not 1<=r['daily_limit']<=PROVIDERS[name][5]:
            raise ValueError('Invalid network provider request budget')
    return out

def eligible(receivers, feeder, now, max_age, poll_seconds, site):
    """Only current decoder tracks, never candidate-only/non-ICAO/network tracks."""
    if not finite(site.get('latitude')) or not finite(site.get('longitude')):
        return set()
    observed, positioned = set(), set()
    for rx in receivers:
        if (rx.get('state') not in ('online','silent') or not rx.get('identity_verified')
                or not finite(rx.get('http_age')) or not 0<=rx['http_age']<=max(10,3*poll_seconds)):
            continue
        for key, row in rx.get('aircraft_data',{}).items():
            if not ICAO.fullmatch(key) or not finite(row.get('seen')) or not 0<=row['seen']+rx['http_age']<=max_age:
                continue
            # Decoder accepted at least two messages for this address.
            if not finite(row.get('messages')) or row['messages']<2:
                continue
            observed.add(key)
            if row.get('range_nm') is not None and finite(row.get('pos_ts')) and 0<=now-row['pos_ts']<=max_age:
                positioned.add(key)
    return observed-positioned-{key for key, row in feeder.items() if 0<=now-row['ts']<=max_age}

def api_key(name):
    env = PROVIDERS[name][-1]
    key = os.environ.get(env,'').strip() if env else ''
    # Header value restricted to printable ASCII; never log the secret.
    return key if 0<len(key)<=1024 and all(33<=ord(c)<=126 for c in key) else ''

def retry_delay(raw, now):
    try:
        delay = float(raw)
    except (TypeError, ValueError):
        try:
            delay = email.utils.parsedate_to_datetime(raw).timestamp()-now
        except (TypeError, ValueError, OverflowError, AttributeError):
            delay = 900
    return max(30,delay) if finite(delay) and delay<10**9 else 86400

def request(name, ids, key):
    _, host, prefix, batch, *_ = PROVIDERS[name]
    if not ids or len(ids)>batch or any(not ICAO.fullmatch(i) for i in ids):
        raise ValueError('Invalid ICAO request')
    headers = {'Accept':'application/json','Connection':'close','User-Agent':'DualSky/1.4.4 (local reception analytics)'}
    if key:
        headers['X-API-Key'] = key
    conn = http.client.HTTPSConnection(host, timeout=4)
    try:
        conn.request('GET',prefix+','.join(ids),headers=headers)
        with conn.getresponse() as response:
            if response.status != 200:
                return response.status, response.getheader('Retry-After'), b''
            data = response.read(MAX_BODY+1)
            if len(data)>MAX_BODY:
                raise ValueError('Response exceeds limit')
            return response.status, None, data
    finally:
        conn.close()

class NetworkPositions:
    """Called from the enrichment worker only; snapshot copied by the app.

    Quotas reserve a request before I/O (and a conservative maximum response
    allowance for adsb.lol); a corrupt/unwritable ledger fails closed.
    """
    def __init__(self, directory, transport=request, clock=time.time):
        self.path = Path(directory)/'network-provider-budget.json'
        self.transport, self.clock = transport, clock
        self.ledger = {}
        self.cache = {name:{} for name in PROVIDERS}
        self.cursor = {name:'' for name in PROVIDERS}
        self.errors = {}
        self.last_success = {}
        self.matches = {name:0 for name in PROVIDERS}
        self.failure = None
        if self.path.exists():
            try:
                doc = json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(doc,dict) or set(doc)-set(PROVIDERS):
                    raise ValueError()
                for name,row in doc.items():
                    if (not isinstance(row,dict) or set(row)!={'day','requests','bytes','last','retry'}
                        or any(not finite(v) or v<0 for v in row.values())
                        or any(type(row[k]) is not int for k in ('day','requests','bytes'))):
                        raise ValueError()
                self.ledger=doc
            except (OSError, ValueError):
                self.failure='Budget ledger invalid; repair locally before network lookups'

    def _row(self,name,now):
        day=int(now//86400)
        row=self.ledger.setdefault(name,{'day':day,'requests':0,'bytes':0,'last':0,'retry':0})
        # Never reset counters on a backward clock adjustment.
        if row['day']<day:
            row.update(day=day,requests=0,bytes=0)
        return row

    def _persist(self):
        try:
            atomic_private(self.path,self.ledger)
            return True
        except OSError:
            self.failure='Budget ledger unavailable; network lookups paused'
            return False

    def poll(self, ids, settings, max_age):
        ids={i for i in ids if ICAO.fullmatch(i)}
        out={}
        report={}
        for name,spec in PROVIDERS.items():
            label,host,prefix,batch,default,maximum,env=spec
            now=self.clock()
            row=self._row(name,now)
            cfg=settings[name]
            key=api_key(name)
            limit=min(cfg['daily_limit'],500) if name=='adsblol' and not key else cfg['daily_limit']
            cache=self.cache[name]
            # Remove stale tracks and never return data for an unrequested address.
            for i in list(cache):
                if i not in ids or not 0<=now-cache[i]['ts']<=max_age:
                    del cache[i]
            if not cfg['enabled']:
                cache.clear()
            missing=ids-set(out)-set(cache)
            status='Disabled'
            if cfg['enabled']:
                if self.failure:status=self.failure
                elif row['requests']>=limit or name=='adsblol' and row['bytes']+MAX_BODY>LOL_BYTES:
                    status='Daily budget exhausted'
                elif row['retry']>now:
                    status=self.errors.get(name,'Provider cooldown')
                elif not missing:
                    status='Cached / local coverage'
                # Spread budgets over a day, with a 15-second minimum per origin.
                elif now-row['last']<max(15,86400/limit):
                    status='Budget pacing'
                else:
                    ordered=sorted(missing)
                    ordered=[i for i in ordered if i>self.cursor[name]]+[i for i in ordered if i<=self.cursor[name]]
                    selected=ordered[:batch]
                    self.cursor[name]=selected[-1]
                    row['requests']+=1
                    row['last']=now
                    if name=='adsblol':row['bytes']+=MAX_BODY
                    if self._persist():
                        try:
                            code,retry,body=self.transport(name,selected,key)
                            if name=='adsblol':row['bytes']-=MAX_BODY-min(MAX_BODY,len(body))
                            if code!=200:
                                row['retry']=self.clock()+(retry_delay(retry,self.clock()) if code==429 else 3600 if code in (400,401,403,404) else 120)
                                status='HTTP '+str(code)+'; cooling down'
                                self.errors[name]=status
                            else:
                                result=parse_positions(json.loads(body),max_age,self.clock(),provider=label)
                                result={i:r for i,r in result.items() if i in selected}
                                cache.update(result)
                                self.matches[name]+=len(result)
                                self.last_success[name]=self.clock()
                                self.errors.pop(name,None)
                                status='Received '+str(len(result))+' matching positions'
                        except (OSError,ValueError,http.client.HTTPException,UnicodeError,OverflowError,RecursionError):
                            # Do not expose provider response bodies, headers, or URLs.
                            status='Network or invalid response; cooling down'
                            row['retry']=self.clock()+120
                            self.errors[name]=status
                        finally:
                            self._persist()
                    else:status=self.failure
            if cfg['enabled']:
                for i in ids:
                    if i in cache and i not in out and 0<=self.clock()-cache[i]['ts']<=max_age:
                        out[i]=cache[i]
            report[name]={'label':label,'enabled':cfg['enabled'],'requests_today':row['requests'],
                          'daily_limit':limit,'key_configured':bool(key),'matches_session':self.matches[name],
                          'last_success':self.last_success.get(name),'status':status,
                          'fresh_positions':sum(1 for i in out if out[i]['source'].startswith(label+' ')),
                          'retry_seconds':max(0,round(row['retry']-self.clock()))}
        return copy.deepcopy(out),report
