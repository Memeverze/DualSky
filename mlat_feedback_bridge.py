"""Optional LAN-only read-only MLAT quality exporter and validated HTTP client.

Run on the Linux feeder VM; reads only Docker MLAT status lines. No credentials,
aircraft, raw logs, or control endpoints are exposed. Stdlib only.
"""
import argparse
import datetime
import http.client
import ipaddress
import json
import math
import re
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCHEMA='dualsky-mlat-feedback-v1'
HOST=re.compile(r'^[a-zA-Z0-9.-]{1,253}$')
LINE=re.compile(r'^([^ ]+) .*?\[mlat-client\]\[([^\]]+)\]\s*(.*)$')
PEER=re.compile(r'^peer_count:\s*(\d+)\s+outlier_percent:\s*([\d.]+)\s+bad_sync_timeout:\s*(\d+)')
RESULT=re.compile(r'^Results:\s*([\d.]+) positions/minute')
RATE=re.compile(r'^Receiver:\s+connected\s+([\d.]+) msg/s received')
def finite(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)

def timestamp(s):
    # Docker --timestamps adds RFC3339 UTC independently of container TZ.
    return datetime.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()

def eligible_hosts(env,source):
    seen={}
    for entry in env.get('ULTRAFEEDER_CONFIG','').split(';'):
        p=entry.strip().split(',')
        if len(p)<3 or p[0]!='mlat' or not HOST.fullmatch(p[1]):continue
        inputs=[x[14:] for x in p[3:] if x.startswith('input_connect=')]
        seen.setdefault(p[1],[]).append(inputs==[source])
    return {h for h,v in seen.items() if v==[True]}

def parse_logs(text,hosts,now,stats_window):
    rows={}
    for line in text.splitlines():
        m=LINE.match(line)
        if not m:continue
        stamp,host,msg=m.groups()
        if host not in hosts:continue
        try:t=timestamp(stamp)
        except (ValueError,OverflowError):continue
        if t>now+10 or t<now-stats_window-180:continue
        row=rows.setdefault(host,{})
        p=PEER.match(msg);r=RESULT.match(msg);a=RATE.match(msg)
        try:
            if p:
                vals=(int(p[1]),float(p[2]),int(p[3]))
                row['peer']=(t,*vals)
            elif r:row['results']=(t,float(r[1]))
            elif a:row['rate']=(t,float(a[1]))
            elif msg.startswith(('Lost connection','Disconnecting from','Input disconnected','Clock reset','Input format changed')):
                row['disconnect']=t
        except ValueError:continue
    result=[]
    for host,row in sorted(rows.items()):
        if not all(k in row for k in ('peer','results','rate')):continue
        t,peers,outlier,timeout=row['peer'];rt,positions=row['results'];at,rate=row['rate']
        if max(t,rt,at)-min(t,rt,at)>90 or min(t,rt,at)<=row.get('disconnect',0):continue
        result.append({'host':host,'at':min(t,rt,at),'peer_count':peers,'outlier_percent':outlier,
                       'bad_sync_timeout':timeout,'positions_per_minute':positions,'message_rate':rate})
    return {'schema':SCHEMA,'generated_at':now,'stats_window_seconds':stats_window,'networks':result,'eligible_hosts':len(hosts)}

def validate_feedback(doc,now=None):
    now=time.time() if now is None else now
    if not isinstance(doc,dict) or doc.get('schema')!=SCHEMA:raise ValueError('Invalid MLAT feedback schema')
    gen=doc.get('generated_at');window=doc.get('stats_window_seconds')
    if not finite(gen) or abs(now-gen)>90:raise ValueError('MLAT feedback server timestamp stale or VM/node clocks differ')
    if not finite(window) or not 60<=window<=3600:raise ValueError('Invalid MLAT statistics window')
    vals=doc.get('networks')
    if not isinstance(vals,list) or len(vals)>64:raise ValueError('Invalid MLAT network list')
    clean=[];seen=set()
    bounds={'peer_count':(0,100000),'outlier_percent':(0,100),'bad_sync_timeout':(0,1e9),
            'positions_per_minute':(0,1e6),'message_rate':(0,1e6)}
    for r in vals:
        if not isinstance(r,dict):continue
        h=r.get('host');t=r.get('at')
        if not isinstance(h,str) or not HOST.fullmatch(h) or h in seen or not finite(t) or not -10<=now-t<=window+180:continue
        if any(not finite(r.get(k)) or not lo<=r[k]<=hi for k,(lo,hi) in bounds.items()):continue
        seen.add(h);clean.append({'host':h,'at':t,**{k:r[k] for k in bounds}})
    eligible=doc.get('eligible_hosts',len(clean))
    return {'schema':SCHEMA,'generated_at':gen,'stats_window_seconds':window,'networks':clean,
            'eligible_hosts':eligible if finite(eligible) and 0<=eligible<=64 else len(clean)}

def fetch_feedback(url):
    u=urllib.parse.urlsplit(url)
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or u.fragment or u.query:
        raise ValueError('Explicit HTTP(S) feedback URL required')
    conn=(http.client.HTTPSConnection if u.scheme=='https' else http.client.HTTPConnection)(u.hostname,u.port,timeout=5)
    try:
        conn.request('GET',u.path or '/',headers={'Accept':'application/json','Connection':'close'})
        with conn.getresponse() as response:
            if response.status!=200:raise OSError(f'MLAT feedback HTTP {response.status}')
            data=response.read(256*1024+1)
            if len(data)>256*1024:raise ValueError('MLAT feedback exceeded size limit')
        return validate_feedback(json.loads(data))
    finally:conn.close()

def collect(container,source,window):
    env=json.loads(subprocess.check_output(['docker','inspect','--format','{{json .Config.Env}}',container],timeout=8))
    env=dict(s.split('=',1) for s in env if '=' in s)
    actual_window=int(env.get('MLAT_STATS_INTERVAL') or '900')
    if not 60<=actual_window<=3600:raise ValueError('Container MLAT_STATS_INTERVAL outside supported bounds')
    window=actual_window if window is None else max(window,actual_window)
    hosts=eligible_hosts(env,source)
    # Read bounded logs; stdout/stderr combined and never returned verbatim.
    logs=subprocess.run(['docker','logs','--timestamps','--since',f'{window+180}s','--tail','4000',container],
                        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=True,timeout=12).stdout
    now=time.time()
    return validate_feedback(parse_logs(logs.decode('utf-8','replace'),hosts,now,window),now)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--container',default='ultrafeeder')
    p.add_argument('--source',default='10.0.0.45:30035')
    p.add_argument('--bind',required=True,help='Specific private IPv4 of feeder VM')
    p.add_argument('--allow',required=True,help='Exact Windows node IPv4 permitted to read statistics')
    p.add_argument('--port',type=int,default=1092)
    p.add_argument('--stats-window',type=int,default=None,help='Optional longer attribution window; automatically reads MLAT_STATS_INTERVAL (default 900 s)')
    a=p.parse_args()
    bind=ipaddress.IPv4Address(a.bind);allow=ipaddress.IPv4Address(a.allow)
    if bind.is_unspecified or not bind.is_private or not allow.is_private or allow.is_unspecified:
        p.error('Use specific private IPv4 addresses; never expose publicly')
    if (a.stats_window is not None and not 60<=a.stats_window<=3600) or not 1<=a.port<=65535:p.error('Invalid window or port')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}',a.container):p.error('Invalid container name')
    cache={'doc':None,'at':0};lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup();self.connection.settimeout(8)
        def log_message(self,*args):pass
        def do_GET(self):
            if self.client_address[0]!=str(allow) or self.path!='/mlat.json':
                self.send_error(403);return
            try:
                with lock:
                    if cache['doc'] is None or time.monotonic()-cache['at']>=20:
                        cache['doc']=collect(a.container,a.source,a.stats_window);cache['at']=time.monotonic()
                    data=json.dumps(cache['doc'],separators=(',',':')).encode()
                self.send_response(200);self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store')
                self.end_headers();self.wfile.write(data)
            except (OSError,ValueError,subprocess.SubprocessError):
                self.send_error(503,'Statistics collection unavailable')
    server=ThreadingHTTPServer((str(bind),a.port),Handler)
    print(f'Read-only MLAT metrics: http://{bind}:{a.port}/mlat.json (only {allow})',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=='__main__':main()
