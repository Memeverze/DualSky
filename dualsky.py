"""DualSky — TPainter dump1090 diversity manager (Python 3.10+, stdlib only)."""
import argparse
import collections
import copy
from contextlib import closing
import csv
import http.client
import io
import json
import math
import os
from pathlib import Path
import queue
import random
import getpass
import ssl
import hmac
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import tempfile
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from admin_auth import Auth, RateLimited, MIN_PASSWORD_LENGTH, MAX_PASSWORD_LENGTH, validate_dashboard, listener, valid_host, trusted_client
from appliance import DashboardSupervisor, instance_guard, snapshot_config, restore_config, runtime_paths
from release_update import UpdateManager
from beast import BeastParser, Diversity, Fanout
from feeder import validate_feeder, poll as poll_feeder, compare as compare_feeder
from adsbim_addon import latest as latest_adsbim, make_kit as adsbim_kit
from prometheus import exposition
from experiments import GainTrial
from diversity_lab import Conditional
from rf_lab import grouped, report as rf_report, gain_plan, label_frame, operations
from geometry import range_bearing, percentile, sectors, alt_bin
from winjob import WindowsJob
from usb_topology import snapshot as usb_topology_snapshot
from capture import Capture, Timing
from cooperative import Cooperation, DecoderLink, CandidateJournal, GainStudy, validate_cooperative
from analytics import validate_settings, forecast, DualPowerPolicy, forecast_guard
from mlat_router import validate_mlat, ModeSQuality, Selector, MlatRouter
from mlat_composite import CompositeQuality
from mlat_feedback_bridge import fetch_feedback
from enrichment import registry_load, fetch as fetch_positions, correlate
from network_enrichment import NetworkPositions, eligible, PROVIDERS
from viewer_privacy import public_state, public_history
from spatial import SpatialStore,validate_spatial,site_key,STEP as SPATIAL_STEP
from flight_recorder import FlightRecorder,validate_recorder
from sdr_identity import discover, resolve, validate_identity, key as identity_key, StartupGuard, IdentityUnavailable

ROOT = Path(__file__).resolve().parent
VERSION = "1.4.4-alpha.5"
POLL_TIMEOUT = 1.5
SECTOR_NAMES = ['N','NNE','NE','ENE','E','ESE','SE','SSE','S','SSW','SW','WSW','W','WNW','NW','NNW']
MODELS = ['union', 'primary0', 'primary1']

def atomic_json(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')
    os.replace(tmp, path)

def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

def validate(cfg):
    if len(cfg['receivers']) != 2:
        raise ValueError('Exactly two receivers are required.')
    site = cfg['site']
    if not isinstance(site['name'], str) or not site['name'].strip() or len(site['name'])>100:
        raise ValueError('Station name must be 1–100 characters.')
    lat, lon = site['latitude'], site['longitude']
    if (lat is None) != (lon is None) or (lat is not None and (not number(lat) or not number(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180)):
        raise ValueError('Enter both valid latitude and longitude, or leave both empty.')
    validate_mlat(cfg)
    validate_dashboard(cfg)
    b = cfg['beast']
    if b['mode'] not in MODELS or not number(b['dedup_ms']) or not 0 <= b['dedup_ms'] <= 500:
        raise ValueError('Beast mode / primary / dedup window invalid (0–500 ms).')
    if len(b['receiver_ports']) != 2:
        raise ValueError('Two individual Beast ports are required (0 disables).')
    ports = [b['port'], cfg['dashboard']['port'],cfg['mlat']['port']] + [p for p in b['receiver_ports'] if p]
    seen = set()
    for r in cfg['receivers']:
        # Old files used fixed device indexes. Never silently convert those
        # numbers into identities, since Windows may already have reordered them.
        r.pop('device_index',None)
        ident=r.setdefault('device_identity',None)
        validate_identity(ident)
        if ident is not None:
            k=identity_key(ident)
            if k in seen:
                raise ValueError('A physical SDR may be paired to only one receiver.')
            seen.add(k)
        base=r['base_port']
        if not isinstance(base,int):
            raise ValueError('Base port must be an integer.')
        ports.extend([base+n for n in (1,2,3,4,5,6,80)])
        if not number(r['gain']) or not -10 <= r['gain'] <= 60 or not isinstance(r['ppm'],int) or not -300 <= r['ppm'] <= 300 or not number(r['max_range_nm']) or not 1 <= r['max_range_nm'] <= 500:
            raise ValueError('Invalid gain, PPM or range.')
        # No arbitrary extra arguments from the dashboard; file-only advanced options must not override ports.
        allowed = {'--modeac','--enable-agc','--net-verbatim','--aggressive'}
        if not isinstance(r.get('extra_args'), list) or any(a not in allowed for a in r['extra_args']):
            raise ValueError('extra_args accepts only --modeac, --enable-agc, --net-verbatim, --aggressive.')
        if not isinstance(r['name'],str) or not r['name'].strip() or len(r['name']) > 80:
            raise ValueError('Receiver name must be 1–80 characters.')
    if any(not isinstance(p,int) or not 1 <= p <= 65535 for p in ports) or len(set(ports)) != len(ports):
        raise ValueError('Port conflict or invalid port. All internal, Beast and dashboard ports must be distinct.')
    if not 1 <= cfg['poll_seconds'] <= 30 or not 5 <= cfg['sample_seconds'] <= 600 or not 1 <= cfg['retention_days'] <= 365 or not 5 <= cfg['aircraft_ttl_seconds'] <= 120:
        raise ValueError('Invalid poll/sample/retention/aircraft TTL settings.')
    return validate_recorder(validate_spatial(validate_feeder(validate_cooperative(validate_settings(cfg)))))

def decoder_command(cfg, index, data_dir=None, *, device_index=None, net_only=False):
    """Build arguments accepted by TPainter v1.15-dev on Windows.

    data_dir remains accepted for backwards compatibility, but this build has
    no JSON file output. The HTTP endpoint provides live JSON instead.
    """
    r = cfg['receivers'][index]
    base = r['base_port']
    argv = [str((ROOT / cfg['decoder_exe']).resolve()), '--quiet', '--net',
            '--net-bind-address','127.0.0.1','--net-ro-size','0','--net-ro-interval','0',
            '--net-buffer','2','--net-heartbeat','0',
            '--net-ri-port',str(base+1),'--net-ro-port',str(base+2),
            '--net-sbs-port',str(base+3),'--net-bi-port',str(base+4),
            '--net-bo-port',str(base+5),'--net-fatsv-port',str(base+6),
            '--net-http-port',str(base+80),
            '--gain',str(r['gain']),
            '--ppm',str(r['ppm']),'--max-range',str(r['max_range_nm']),
            '--stats-range']
    for key, flag in [('fix','--fix'),('oversample','--oversample'),('phase_enhance','--phase-enhance'),('measure_noise','--measure-noise'),('dcfilter','--dcfilter')]:
        if r[key]:
            argv.append(flag)
        elif key == 'fix':
            argv.append('--no-fix')
    if cfg['site']['latitude'] is not None:
        argv += ['--lat', str(cfg['site']['latitude']), '--lon', str(cfg['site']['longitude'])]
    if net_only:
        argv.append('--net-only')
    else:
        if not isinstance(device_index,int) or device_index<0:
            raise ValueError('Live decoder requires a freshly resolved USB index.')
        argv += ['--device-index',str(device_index)]
    return argv + r['extra_args']

def decoder_json(port, name):
    # Windows port's net_io.c serves live JSON directly. Connect to loopback
    # explicitly (never via a system proxy, redirect or stale file fallback).
    if name not in ('aircraft','stats','receiver'):
        raise ValueError('Unknown decoder JSON endpoint')
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=POLL_TIMEOUT)
    try:
        conn.request('GET', f'/data/{name}.json', headers={'Connection': 'close'})
        with conn.getresponse() as response:
            if response.status != 200:
                raise OSError(f'decoder HTTP {response.status} for {name}.json')
            return json.loads(response.read(8*1024*1024))
    except http.client.HTTPException as exc:
        raise OSError(f'decoder HTTP failure: {exc}') from exc
    finally:
        conn.close()

class History:
    def __init__(self, path):
        self.path = Path(path)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute('CREATE TABLE IF NOT EXISTS samples (ts REAL PRIMARY KEY, payload TEXT)')
            conn.execute('PRAGMA journal_mode=WAL')
    def add(self, snap, days):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as conn, conn:
            conn.execute('CREATE TABLE IF NOT EXISTS samples (ts REAL PRIMARY KEY, payload TEXT)')
            conn.execute('INSERT OR REPLACE INTO samples VALUES (?,?)',(snap['ts'],json.dumps(snap, separators=(',',':'))))
            conn.execute('DELETE FROM samples WHERE ts < ?', (snap['ts']-days*86400,))
    def iter_recent(self,hours):
        with closing(sqlite3.connect(self.path,timeout=10)) as conn:
            for payload, in conn.execute('SELECT payload FROM samples WHERE ts >= ? ORDER BY ts',(time.time()-hours*3600,)):
                yield json.loads(payload)

    def fetch(self, hours, limit=1800):
        cutoff=time.time()-hours*3600
        result=[]
        with closing(sqlite3.connect(self.path,timeout=5)) as conn:
            count=conn.execute('SELECT count(*) FROM samples WHERE ts >= ?',(cutoff,)).fetchone()[0]
            step=max(1,math.ceil(count/limit))
            for i,(payload,) in enumerate(conn.execute('SELECT payload FROM samples WHERE ts >= ? ORDER BY ts',(cutoff,))):
                if i%step==0 or i==count-1:
                    result.append(json.loads(payload))
        return result

class Receiver:
    def __init__(self, app, index):
        self.app, self.index = app, index
        self.decoder_link=None
        self.data_dir = app.data_dir / f'rx{index}'
        self.data_dir.mkdir(exist_ok=True)
        self.log = self.data_dir/'decoder.log'
        self.proc = None
        self.desired = app.cfg['receivers'][index]['enabled']
        self.generation = 0
        self.restart_count = 0
        self.process_start = None
        self.connected = False
        self.last_frame = None
        self.last_http = None
        self.error = None
        self.poll_error = None
        self.frames = self.bytes = self.connections = 0
        self.formats=collections.Counter()
        self.rate = 0.
        self.signal_avg = None
        self.signal_sum = 0.
        self.last_rate_frames = 0
        self.last_rate_time = time.monotonic()
        self.selected = 0
        self.aircraft = {}
        self.session_hex = set()
        self.stats = {}
        self.coverage = [[0.]*16 for _ in range(5)]
        self.live_coverage = [[0.]*16 for _ in range(5)]
        self.peak = None
        self.peak_aircraft = None
        self.log_events = collections.deque(maxlen=120)
        self.socket = None
        self.wake = threading.Event()
        self.device_index = None
        self.identity_verified = False
        self.identity_state = "unbound" if not app.cfg['receivers'][index].get('device_identity') else "waiting"
        self.identity_error = None
        self.identity_proof = None
        self.profile = 'full'

    def event(self, text):
        with self.app.lock:
            self.log_events.appendleft({'ts':time.time(),'message':text})
        self.app.event(f'RX{self.index+1}: {text}')

    def start(self):
        for func in (self.supervise, self.stream, self.poll):
            threading.Thread(target=func,daemon=True,name=f'rx{self.index}-{func.__name__}').start()

    def command(self, action):
        with self.app.lock:
            self.app.power_override_until=time.monotonic()+1800
            if action == 'start':
                self.desired = True
            elif action == 'stop':
                self.desired = False
                self.generation += 1
            elif action == 'restart':
                self.desired = True
                self.generation += 1
            self.error = None
            if action in ('stop','restart'):
                self.identity_verified=False
        self.wake.set()
        self.event(f'{action.capitalize()} requested')

    def supervise(self):
        backoff = 2
        while not self.app.stop.is_set():
            with self.app.lock:
                desired, generation = self.desired, self.generation
                cfg = copy.deepcopy(self.app.cfg)
                profile=self.profile
            if profile=='eco':
                # Preserve all RF tuning and CRC correction; only disable
                # optional CPU-heavy decoder features for the secondary.
                for key in ('oversample','phase_enhance','measure_noise'):
                    cfg['receivers'][self.index][key]=False
            if not desired or profile=='standby':
                self.app.stop.wait(.3)
                continue
            if self.app.demo or self.app.rescan_pending:
                self.app.stop.wait(.3)
                continue
            proc = None
            decoder_link = None
            log_file = None
            log_reader = None
            startup_lock_held = False
            started = time.monotonic()
            try:
                identity=cfg['receivers'][self.index].get('device_identity')
                if identity is None:
                    raise IdentityUnavailable('unbound','Pair this receiver in Configuration.')
                self.app.usb_lock.acquire()
                startup_lock_held=True
                with self.app.lock:
                    if self.app.stop.is_set() or not self.desired or self.generation!=generation or self.app.rescan_pending or self.profile=='standby':
                        continue
                devices=self.app.scan_devices(force=False)
                idx=resolve(devices,identity)
                with self.app.lock:
                    if not self.desired or self.generation!=generation or self.app.rescan_pending or self.profile=='standby':
                        continue
                    self.device_index=idx
                    self.identity_state='verifying'
                    self.identity_verified=False
                    self.identity_error=None
                    self.identity_proof=None
                guard=StartupGuard(identity,idx)
                if self.log.exists() and self.log.stat().st_size > 8*1024*1024:
                    self.log.with_suffix('.old.log').unlink(missing_ok=True)
                    self.log.rename(self.log.with_suffix('.old.log'))
                log_file = self.log.open('ab', buffering=0)
                argv = decoder_command(cfg,self.index,self.data_dir,device_index=idx)
                log_file.write(('\n'+time.strftime('%Y-%m-%d %H:%M:%S')+' START '+repr(argv)+'\n').encode())
                log_reader=self.log.open('rb')
                log_reader.seek(0,os.SEEK_END)
                self.app.cooperation.reset_receiver(self.index)
                decoder_link=DecoderLink(self.index,cfg['cooperative'],self.observe_candidate)
                proc = subprocess.Popen(argv,cwd=str(Path(argv[0]).parent),stdout=log_file,stderr=subprocess.STDOUT,
                                        env=decoder_link.env(),creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                if self.app.job:
                    try: self.app.job.add(proc)
                    except OSError as exc: self.event(f'Windows job assignment failed: {exc}; use Ctrl+C to stop cleanly')
                with self.app.lock:
                    self.proc=proc
                    self.decoder_link=decoder_link
                    self.process_start=time.time()
                    self.error=None
                self.event(f'Decoder started (PID {proc.pid}); checking idle USB mapping and HTTP readiness')
                verify_deadline=time.monotonic()+25
                next_http=0
                readiness_error='Waiting for decoder HTTP listener'
                ready=False
                while not self.app.stop.wait(.1):
                    with self.app.lock:
                        if not self.desired or self.generation != generation:
                            break
                    try:
                        guard.feed(log_reader.read(65536))
                    except IdentityUnavailable:
                        with self.app.lock: self.identity_verified=False
                        raise
                    if proc.poll() is not None:
                        raise RuntimeError(f'dump1090 exited with code {proc.returncode}; see log')
                    if not ready and time.monotonic()>=next_http:
                        next_http=time.monotonic()+.6
                        try:
                            info=decoder_json(cfg['receivers'][self.index]['base_port']+80,'receiver')
                            ready=isinstance(info,dict) and bool(info.get('version'))
                            if not ready: readiness_error='Decoder receiver.json did not contain a version.'
                        except (OSError,ValueError) as exc:
                            readiness_error=str(exc)
                    proof=guard.proof()
                    if ready and proof and not self.identity_verified:
                        with self.app.lock:
                            if self.generation!=generation or not self.desired or self.app.rescan_pending: break
                            self.identity_verified=True
                            self.identity_state='verified'
                            self.identity_error=None
                            self.identity_proof=proof
                        self.event(f'USB index {idx} ready via {proof}')
                        # Only now may the other receiver start. Its index comes
                        # from the same idle inventory, not a new active USB scan.
                        self.app.usb_lock.release()
                        startup_lock_held=False
                    if not self.identity_verified and time.monotonic()>verify_deadline:
                        if not ready:
                            raise RuntimeError('Decoder HTTP startup timed out: '+readiness_error)
                        raise IdentityUnavailable('mismatch','Decoder ready, but neither its selected USB row nor the paired tuner evidence was available.')
                backoff = 2
            except IdentityUnavailable as exc:
                with self.app.lock:
                    self.identity_verified=False
                    self.device_index=None
                    changed=self.identity_state!=exc.state or self.identity_error!=str(exc)
                    self.identity_state=exc.state
                    self.identity_error=str(exc)
                    self.error=None
                if changed: self.event(str(exc))
                if proc is not None and exc.state=='missing':
                    self.app.request_rescan(str(exc),automatic=True)
                # Missing, unpaired, or ambiguous SDRs do not cause a crash-loop.
                # Re-enumerate on reconnect and on explicit pairing.
            except (OSError, RuntimeError) as exc:
                with self.app.lock:
                    self.error=str(exc)
                    self.identity_verified=False
                    self.identity_state='discovery_error' if proc is None else 'waiting'
                    self.restart_count+=1
                self.event(f'{exc}; retrying automatically')
                if time.monotonic()-started > 60:
                    backoff=2
            finally:
                with self.app.lock:
                    self.identity_verified=False
                    self.identity_proof=None
                if proc and proc.poll() is None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=4)
                    except (OSError, subprocess.TimeoutExpired):
                        proc.kill()
                        proc.wait(timeout=4)
                if decoder_link:decoder_link.close()
                if log_reader:
                    log_reader.close()
                if log_file:
                    log_file.close()
                with self.app.lock:
                    self.proc=None
                    self.decoder_link=None
                    self.device_index=None
                    if self.identity_state in ('verified','verifying'):
                        self.identity_state='waiting'
                    self.process_start=None
                    self.aircraft={}
                    self.stats={}
                    self.last_http=None
                    self.live_coverage=[[0.]*16 for _ in range(5)]
                    self.connected=False
                    s=self.socket
                if s:
                    try: s.shutdown(socket.SHUT_RDWR)
                    except OSError: pass
                if startup_lock_held:
                    self.app.usb_lock.release()
            with self.app.lock:
                retry = self.desired and self.generation==generation and bool(self.error)
                waiting=self.desired and self.generation==generation and self.identity_state in ('unbound','missing','ambiguous','mismatch')
            if waiting:
                self.wake.wait(15 if self.identity_state=='mismatch' else 3)
                self.wake.clear()
            elif retry:
                self.wake.wait(backoff)
                self.wake.clear()
                backoff=min(60,backoff*2)

    def observe_candidate(self,rx,candidate):
        # USB identity must already be proven; discard startup data.
        if self.identity_verified and self.desired:
            self.app.cooperation.observe(rx,candidate)

    def stream(self):
        if self.app.demo:
            return
        while not self.app.stop.is_set():
            epoch=None
            with self.app.lock:
                active=self.desired and self.proc is not None and self.identity_verified
                port=self.app.cfg['receivers'][self.index]['base_port']+5
            if not active:
                self.app.stop.wait(.4)
                continue
            try:
                with socket.create_connection(('127.0.0.1',port),timeout=2) as s:
                    s.settimeout(2)
                    parser=BeastParser()
                    with self.app.lock:
                        self.socket=s
                        self.connected=True
                        self.connections+=1
                        epoch=self.connections
                    self.app.mlat_quality.reset_epoch(self.index,epoch)
                    while not self.app.stop.is_set():
                        with self.app.lock:
                            if not self.desired or self.proc is None or not self.identity_verified:
                                break
                        try:
                            chunk=s.recv(65536)
                            mono_ns=time.monotonic_ns()
                            utc_ns=time.time_ns()
                        except TimeoutError:
                            continue
                        if not chunk:
                            break
                        frames=parser.feed(chunk)
                        with self.app.lock: self.bytes+=len(chunk)
                        if not frames:
                            continue
                        arrived=mono_ns/1e9
                        # Account before queueing, use a bounded queue so overload cannot exhaust memory.
                        with self.app.lock:
                            if not self.identity_verified or self.proc is None or not self.desired:
                                break
                            self.last_frame=time.time()
                            self.frames+=len(frames)
                            self.formats.update(label_frame(f) for f in frames)
                            self.signal_sum+=sum(f.dbfs for f in frames)
                            self.signal_avg=round(self.signal_sum/self.frames,1)
                        for frame in frames:
                            self.app.capture.offer(self.index,frame,utc_ns,mono_ns,epoch)
                            self.app.individual[self.index].publish(frame)
                            self.app.mlat_router.offer(self.index,epoch,frame)
                            try:
                                self.app.inbox.put_nowait((arrived,self.index,frame,epoch))
                            except queue.Full:
                                with self.app.lock: self.app.overload+=1
            except OSError:
                pass
            finally:
                with self.app.lock:
                    self.connected=False
                    self.socket=None
                    clock_lost=epoch is not None and self.app.mlat_router.invalidate(self.index,epoch,'Decoder stream disconnected')
                if clock_lost:self.event('MLAT clock invalidated; waiting for re-election')
            self.app.stop.wait(.5)

    def get_json(self, port, name):
        return decoder_json(port, name)

    def poll(self):
        if self.app.demo:
            return
        while not self.app.stop.is_set():
            with self.app.lock:
                active=self.desired and self.proc is not None and self.identity_verified
                generation=self.generation
                port=self.app.cfg['receivers'][self.index]['base_port']+80
                seconds=self.app.cfg['poll_seconds']
            if active:
                try:
                    data=self.get_json(port,'aircraft')
                    if not isinstance(data,dict) or not isinstance(data.get('aircraft'),list): raise ValueError('Invalid aircraft JSON')
                    stats=None
                    try: stats=self.get_json(port,'stats')
                    except (OSError,ValueError): pass
                    with self.app.lock:
                        if self.proc is not None and self.identity_verified and generation==self.generation:
                            self.update_aircraft(data.get('aircraft',[]))
                            self.stats=stats if isinstance(stats,dict) else {}
                            self.last_http=time.time()
                            self.poll_error=None
                except (OSError,ValueError,TypeError) as exc:
                    with self.app.lock: self.poll_error=str(exc)
            self.app.stop.wait(seconds)

    def update_aircraft(self, data):
        cfg=self.app.cfg
        lat,lon=cfg['site']['latitude'],cfg['site']['longitude']
        ttl=cfg['aircraft_ttl_seconds']
        max_nm=cfg['receivers'][self.index]['max_range_nm']
        new={}
        live=[[0.]*16 for _ in range(5)]
        for a in data:
            if not isinstance(a,dict): continue
            hexid=str(a.get('hex','')).lower()
            if not hexid or len(hexid)>12 or not number(a.get('seen')) or a['seen']>ttl: continue
            item={'hex':hexid,'flight':str(a.get('flight','')).strip(),'altitude':a.get('altitude',a.get('alt_baro')),
                  'speed':a.get('speed',a.get('gs')),'track':a.get('track'),'squawk':a.get('squawk'),
                  'seen':a['seen'],'seen_pos':a.get('seen_pos'),'pos_ts':None,'rssi':a.get('rssi'),'messages':a.get('messages',0),
                  'lat':None,'lon':None,'range_nm':None,'bearing':None}
            valid_pos=(number(a.get('lat')) and number(a.get('lon')) and -90<=a['lat']<=90 and -180<=a['lon']<=180
                       and number(a.get('seen_pos')) and a['seen_pos']<=ttl and isinstance(a.get('messages'),(int,float)) and a['messages']>=2
                       and not a.get('mlat'))
            if valid_pos:
                item['lat'],item['lon']=a['lat'],a['lon']
                item['pos_ts']=time.time()-a['seen_pos']
                if lat is not None:
                    d,b=range_bearing(lat,lon,a['lat'],a['lon'])
                    if d <= max_nm:
                        item['range_nm'],item['bearing']=round(d,2),round(b,1)
                        s=sectors(b); h=alt_bin(item['altitude'])
                        for layer in {0,h}:
                            self.coverage[layer][s]=round(max(self.coverage[layer][s],d),1)
                            live[layer][s]=round(max(live[layer][s],d),1)
                        if self.peak is None or d>self.peak:
                            self.peak=round(d,2)
                            self.peak_aircraft=hexid
            new[hexid]=item
        self.aircraft=new
        self.live_coverage=live
        self.session_hex.update(new)
        if len(self.session_hex)>150000: self.session_hex=set(new)

    def snapshot(self, now):
        config=self.app.cfg['receivers'][self.index]
        fresh=self.last_http is not None and now-self.last_http < max(10,3*self.app.cfg['poll_seconds'])
        aircraft=self.aircraft if fresh and self.desired and (self.identity_verified or self.app.demo) else {}
        values=[a['range_nm'] for a in aircraft.values() if a['range_nm'] is not None]
        period=self.stats.get('last1min') or self.stats.get('latest') or {}
        local=period.get('local',{}) if isinstance(period,dict) else {}
        if not isinstance(local,dict): local={}
        accepted=local.get('accepted',[])
        if not isinstance(accepted,list): accepted=[]
        alive=self.demo_alive if self.app.demo else self.proc is not None and self.proc.poll() is None
        state='stopped' if not self.desired else 'standby' if self.profile=='standby' else self.identity_state if not self.app.demo and not self.identity_verified and self.identity_state in ('unbound','missing','ambiguous','mismatch','verifying','discovery_error') else 'retrying' if self.error and not alive else 'starting' if not alive else 'connecting' if not self.connected else 'silent' if self.last_frame is None or now-self.last_frame>15 else 'online'
        return {'index':self.index,'name':config['name'],'device_index':self.index if self.app.demo else self.device_index,
                'device_identity':config.get('device_identity'), 'identity_verified':self.identity_verified or self.app.demo,
                'identity_state':self.identity_state, 'identity_error':self.identity_error,'identity_proof':self.identity_proof,
                'gain':config['gain'],'ppm':config['ppm'],'max_range_nm':config['max_range_nm'],'desired':self.desired,'profile':self.profile,
                'state':state,'connected':self.connected,'pid':self.proc.pid if self.proc else None,
                'uptime':round(now-self.process_start) if self.process_start else None,
                'restarts':self.restart_count,'connections':self.connections,'frames':self.frames,
                'formats':dict(self.formats),'bytes':self.bytes,'rate':round(self.rate,1),'selected':self.selected,
                'avg_beast_dbfs':self.signal_avg,'last_frame_age':round(now-self.last_frame,1) if self.last_frame else None,
                'http_age':round(now-self.last_http,1) if self.last_http else None,'error':self.error,'poll_error':self.poll_error,
                'aircraft':len(aircraft),'session_unique':len(self.session_hex),'positions':len(values),
                'max_live_nm':max(values,default=None),'p50_nm':percentile(values,.5),'p95_nm':percentile(values,.95),
                'peak_nm':self.peak,'peak_hex':self.peak_aircraft,
                'coverage':self.coverage,'live_coverage':self.live_coverage if fresh else [[0.]*16 for _ in range(5)],
                'signal':local.get('signal'),'noise':local.get('noise'),'peak_signal':local.get('peak_signal'),
                'strong_signals':local.get('strong_signals'),'accepted_clean':accepted[0] if accepted else None,
                'accepted_repaired':sum(accepted[1:]) if accepted else None,'bad':local.get('bad'),
                'unknown_icao':local.get('unknown_icao'),'samples_dropped':local.get('samples_dropped'),
                'samples_processed':local.get('samples_processed'),'aircraft_data':aircraft}

    demo_alive=False

class App:
    def __init__(self,cfg,config_path,demo=False,data_dir=None):
        self.cfg=validate_recorder(validate_spatial(validate_feeder(validate_cooperative(validate_mlat(validate_settings(cfg))))))
        self.config_path=config_path
        self.demo=demo
        self.lock=threading.RLock()
        self.stop=threading.Event()
        self.start_time=time.time()
        self.supervised=False
        chosen=data_dir or (os.environ.get('DUALSKY_DATA_DIR') if not demo else None)
        self.data_dir=Path(chosen).expanduser().resolve() if chosen else ROOT/('demo-data' if demo else 'data')
        self.data_dir.mkdir(parents=True,exist_ok=True)
        self.history=History(self.data_dir/'history.sqlite3')
        self.spatial=SpatialStore(self.data_dir,self.cfg['spatial'])
        self.flight_recorder=FlightRecorder(self.data_dir,self.cfg['flight_recorder']['enabled'])
        self.events=collections.deque(maxlen=160)
        self.capture=Capture(self.data_dir/'capture',cfg['capture'],enabled=not demo)
        self.timing=Timing()
        self.candidate_journal=CandidateJournal(self.data_dir/'candidates',cfg['cooperative'])
        self.cooperation=Cooperation(self.candidate_journal if not demo else None)
        self.gain_study=GainStudy()
        self.feeder_doc=None
        self.addon_release=None
        self.addon_lock=threading.Lock()
        self.rf_report=None
        self.gain_trial=GainTrial()
        self.conditional=Conditional()
        self.trial_recorded=None
        self.next_hints=0
        try:
            saved=json.loads((self.data_dir/'last-gain-trial.json').read_text(encoding='utf-8'))
            if isinstance(saved,dict):self.gain_trial.last_result=saved;self.trial_recorded=saved
        except (OSError,ValueError):pass
        self.tune_until=[0.,0.]
        self.last_live_tune=[None,None]
        self.power_policy=DualPowerPolicy()
        self.mlat_quality=ModeSQuality()
        self.mlat_selector=Selector()
        self.mlat_composite=CompositeQuality()
        self.feedback_doc=None
        self.feedback_error=None
        self.feedback_updated=None
        self.power_transition=None
        self.power_transition_reason=None
        self.power_override_until=0
        self.prediction=[]
        self.forecast_error=None
        self.forecast_time=None
        self.external_positions={}
        self.network_positions=NetworkPositions(self.data_dir)
        self.network_report={}
        self.feeder_position_count=0
        self.registry={}
        self.enrichment_error=None
        self.enrichment_time=None
        self.analytics_stop=threading.Event()
        self.job=None
        if not demo:
            try: self.job=WindowsJob()
            except OSError as exc: self.event(f'Windows child cleanup unavailable: {exc}; use Ctrl+C')
        self.inbox=queue.Queue(100000)
        self.overload=0
        self.merged=0
        self.duplicates=0
        self.last_merged=0
        self.output_rate=0
        self.output_by_receiver=[0,0]
        self.feed=Fanout('Combined Beast',cfg['beast']['host'],cfg['beast']['port'],self.stop)
        self.individual=[Fanout(f'RX{i+1} Beast',cfg['beast']['host'],p,self.stop) for i,p in enumerate(cfg['beast']['receiver_ports'])]
        self.mlat_feed=Fanout('Elected MLAT Beast',cfg['beast']['host'],cfg['mlat']['port'],self.stop)
        self.mlat_router=MlatRouter(self.mlat_feed)
        self.receivers=[Receiver(self,i) for i in range(2)]
        self.usb_lock=threading.RLock()
        self.rescan_pending=False
        self.last_automatic_rescan=float("-inf")
        self.scan_cached=False
        self.scan_valid=False
        self.topology=None
        self.topology_warning=False
        self.devices=[]
        self.scan_time=None
        self.scan_error=None
        self.scan_monotonic=0

    def event(self,message):
        event={'ts':time.time(),'message':message}
        with self.lock:self.events.appendleft(event)
        self.capture.event({'type':'event',**event})

    def radios_active(self):
        # Called under self.lock by discovery; usb_lock serializes before proc starts.
        return any(r.proc is not None and r.proc.poll() is None for r in self.receivers)

    def scan_devices(self, force=False):
        if self.demo: return []
        with self.usb_lock:
            with self.lock:
                if self.radios_active():
                    # libusb descriptor reads can open already-owned dongles.
                    # Never run the enumeration subprocess while either radio is active.
                    self.scan_cached=True
                    if not self.scan_valid:
                        raise RuntimeError('No valid idle USB inventory; stop both receivers and rescan.')
                    return copy.deepcopy(self.devices)
                if not force and self.scan_valid and time.monotonic()-self.scan_monotonic<5:
                    return copy.deepcopy(self.devices)
                exe=(ROOT/self.cfg['decoder_exe']).resolve()
            try:
                found=discover(exe)
            except (OSError,RuntimeError) as exc:
                with self.lock:
                    self.scan_error=str(exc)
                    self.scan_valid=False
                    self.scan_time=time.time()
                    self.scan_monotonic=time.monotonic()
                raise
            with self.lock:
                self.devices=found
                self.scan_error=None
                self.scan_valid=True
                self.scan_cached=False
                self.scan_time=time.time()
                self.scan_monotonic=time.monotonic()
                return copy.deepcopy(found)

    def request_rescan(self,reason,automatic=False):
        with self.lock:
            if self.rescan_pending:return False
            now=time.monotonic()
            if automatic and now-self.last_automatic_rescan<30:
                return False
            if automatic:self.last_automatic_rescan=now
            self.rescan_pending=True
            self.scan_valid=False
            for r in self.receivers:
                r.identity_verified=False
                r.generation+=1
                r.wake.set()
        self.event('Coordinated USB rescan requested: '+reason)
        return True

    def discovery_loop(self):
        # The only live topology check reads Windows PnP metadata: no libusb open.
        # USB enumeration is performed only after ALL radio processes have stopped.
        next_topology=0
        while not self.stop.is_set():
            with self.lock:
                waiting=any(r.desired and r.profile!='standby' and not r.identity_verified for r in self.receivers)
                active=self.radios_active()
                pending=self.rescan_pending
            now=time.monotonic()
            if now>=next_topology:
                next_topology=now+1
                try:
                    current=usb_topology_snapshot()
                    if current is not None:
                        with self.lock:
                            previous=self.topology
                            self.topology=current
                        if previous is not None and current!=previous:
                            self.request_rescan('Windows USB device topology changed',automatic=False)
                except (OSError,RuntimeError) as exc:
                    if not self.topology_warning:
                        self.topology_warning=True
                        self.event(f'Windows USB topology monitor unavailable: {exc}; use Scan SDRs after reconnecting hardware')
            if pending or self.rescan_pending:
                # The receiver supervisors observe generation changes and terminate.
                # Do not release the barrier until every owned child has unwound.
                with self.lock:
                    idle=all(r.proc is None for r in self.receivers)
                if idle:
                    try:
                        with self.usb_lock:
                            with self.lock:
                                if any(r.proc is not None for r in self.receivers):
                                    continue
                            self.scan_devices(force=True)
                            with self.lock:
                                self.rescan_pending=False
                                for r in self.receivers:r.wake.set()
                        self.event('Coordinated idle scan completed')
                    except (OSError,RuntimeError) as exc:
                        self.stop.wait(3)
            elif waiting and not active:
                try: self.scan_devices()
                except (OSError,RuntimeError): pass
            self.stop.wait(.5)

    def start(self):
        self.capture.start()
        if not self.demo:self.candidate_journal.start()
        for event in reversed(self.events):self.capture.event({'type':'event',**event})
        if not self.demo:
            try:
                for s in [self.feed]+self.individual+[self.mlat_feed]: s.start()
            except Exception:
                self.shutdown()
                raise
        self.spatial.start();self.flight_recorder.start()
        for r in self.receivers: r.start()
        threading.Thread(target=self.merge_loop,daemon=True).start()
        threading.Thread(target=self.monitor,daemon=True).start()
        if self.demo: threading.Thread(target=self.simulate,daemon=True).start()
        else:
            threading.Thread(target=self.discovery_loop,daemon=True).start()
            threading.Thread(target=self.analytics_loop,daemon=True,name='forecast').start()
            threading.Thread(target=self.enrichment_loop,daemon=True,name='enrichment').start()
            threading.Thread(target=self.feedback_loop,daemon=True,name='mlat-feedback').start()
            threading.Thread(target=self.feeder_loop,daemon=True,name='adsbim-feeder').start()
            threading.Thread(target=self.trial_loop,daemon=True,name='gain-experiment').start()
        self.event('DualSky started' + (' in offline demo mode; no RF or Beast output' if self.demo else ''))

    def merge_loop(self):
        window=self.cfg['beast']['dedup_ms']
        div=Diversity(window,on_match=self.timing.match)
        mode=self.cfg['beast']['mode']
        while not self.stop.is_set():
            with self.lock:
                new_mode=self.cfg['beast']['mode']
                new_window=self.cfg['beast']['dedup_ms']
            if new_mode!=mode or new_window!=window:
                for item in div.flush(time.monotonic(),force=True): self.emit(*item)
                mode,window=new_mode,new_window
                div=Diversity(window,on_match=self.timing.match)
            try:
                item=self.inbox.get(timeout=.012)
                arrived,i,frame=item[:3]
                epoch=item[3] if len(item)>3 else self.receivers[i].connections
                self.mlat_quality.observe(i,frame,arrived,epoch)
                if mode=='union':
                    for item in div.offer(i,frame,arrived): self.emit(*item)
                elif (mode=='primary0' and i==0) or (mode=='primary1' and i==1):
                    self.emit(i,frame,False)
            except queue.Empty:
                for item in div.flush(time.monotonic()): self.emit(*item)

    def emit(self,i,frame,matched):
        self.capture.offer(i,frame,time.time_ns(),time.monotonic_ns(),0,3 if matched else 1)
        self.feed.publish(frame)
        with self.lock:
            self.merged+=1
            self.receivers[i].selected+=1
            self.output_by_receiver[i]+=1
            self.duplicates+=int(matched)
            sig=self.conditional_signature()
            if sig is not None and self.conditional.signature==sig and frame.kind in (0x32,0x33):
                self.conditional.offer(i,frame,matched)

    def snapshot(self):
        with self.lock:
            now=time.time()
            rec=[r.snapshot(now) for r in self.receivers]
            a,b=[r.pop('aircraft_data') for r in rec]
            shared=set(a)&set(b)
            ownership=self.cooperation.update([a,b],rec,self.cfg['cooperative'])
            combined=[]
            for key in set(a)|set(b):
                aa,bb=a.get(key),b.get(key)
                rssi=[x.get('rssi') if x else None for x in (aa,bb)]
                def best_score(x):
                    return (x['lat'] is not None,-x['seen'],x['rssi'] if number(x['rssi']) else -100)
                best=max([x for x in (aa,bb) if x],key=best_score)
                row=dict(best)
                row.update({'receivers':[aa is not None,bb is not None],'rssi_by_receiver':rssi,
                            'range_by_receiver':[x.get('range_nm') if x else None for x in (aa,bb)],
                            'delta_db':round(rssi[0]-rssi[1],1) if all(number(v) for v in rssi) else None})
                row.update(correlate(aa,bb,self.external_positions,self.cfg['site'],self.registry,now,self.cfg['enrichment']['max_age_seconds']))
                row['cooperative']=ownership.get(key)
                combined.append(row)
            combined.sort(key=lambda x: (x['range_nm'] is not None,x['range_nm'] or 0),reverse=True)
            ds=[r['delta_db'] for r in combined if r['delta_db'] is not None]
            snap={'version':VERSION,'ts':now,'uptime':now-self.start_time,'demo':self.demo,
                  'site':dict(self.cfg['site']),'receivers':rec,'aircraft':combined,
                  'comparison':{'union':len(combined),'shared':len(shared),'only':[len(set(a)-shared),len(set(b)-shared)],
                                'median_signal_delta_db':percentile(ds,.5),
                                'gain_over_best':len(combined)-max(len(a),len(b))},
                  'merge':{'mode':self.cfg['beast']['mode'],'dedup_ms':self.cfg['beast']['dedup_ms'],
                           'frames':self.merged,'rate':self.output_rate,'duplicates':self.duplicates,'overload':self.overload,
                           'by_receiver':self.output_by_receiver[:],'queue':self.inbox.qsize()},
                  'events':list(self.events),'config':copy.deepcopy(self.cfg),'dashboard_runtime':copy.deepcopy(getattr(self,'dashboard_runtime',{})),
                  'discovery':{'devices':copy.deepcopy(self.devices),'time':self.scan_time,'error':self.scan_error,'cached':self.radios_active() or self.scan_cached,'rescan_pending':self.rescan_pending}}
        with self.lock:
            links=[r.decoder_link for r in self.receivers]
            tuning=[max(0,round(t-time.monotonic(),1)) for t in self.tune_until]
            last_tune=copy.deepcopy(self.last_live_tune)
        snap['cooperative']={**self.cooperation.info(),'decoders':[l.info() if l else {'available':False,'status':None,'gain_steps_db':[]} for l in links],
                             'tuning_exclusion_s':tuning,'last_tune':last_tune,'gain_study':self.gain_study.info()}
        snap['outputs']=[s.info() for s in [self.feed]+self.individual+[self.mlat_feed]]
        snap['capture']=self.capture.info()
        snap['timing']=self.timing.info()
        mono=time.monotonic()
        snap['mlat']={**self.mlat_router.info(),**self.mlat_selector.info(mono),'quality':self.mlat_quality.info(mono,self.cfg['mlat']['window_seconds'])}
        with self.lock:
            snap['mlat']['composite']=copy.deepcopy(self.mlat_composite.latest)
            snap['mlat']['feedback']={'updated':self.feedback_updated,'error':self.feedback_error,
                'networks':copy.deepcopy(self.feedback_doc['networks']) if self.feedback_doc else [],
                'eligible_hosts':self.feedback_doc['eligible_hosts'] if self.feedback_doc else 0,
                'stats_window_seconds':self.feedback_doc['stats_window_seconds'] if self.feedback_doc else None}
            network_report=copy.deepcopy(self.network_report)
            for provider in network_report.values():
                label=provider['label']+' '
                ranges=[[row['correlated_ranges_nm'][i] for row in snap['aircraft']
                         if (row['correlated_sources'][i] or '').startswith(label)
                         and row['correlated_ranges_nm'][i] is not None] for i in range(2)]
                provider['correlated_counts']=[len(v) for v in ranges]
                provider['correlated_p95_nm']=[percentile(v,.95) for v in ranges]
                provider['correlated_max_nm']=[max(v,default=None) for v in ranges]
            snap['analytics']={'forecast':copy.deepcopy(self.prediction),'updated':self.forecast_time,'error':self.forecast_error,
                               'power':{'profile':self.receivers[1].profile,'profiles':[r.profile for r in self.receivers],'target_profiles':list(self.power_policy.profiles),'reason':self.power_transition_reason or self.power_policy.reason,
                                        'manual_override_seconds':max(0,round(self.power_override_until-time.monotonic()))},
                               'enrichment':{'positions':self.feeder_position_count,'network':network_report,'registry':len(self.registry),'updated':self.enrichment_time,'error':self.enrichment_error}}
        with self.lock:
            snap['feeder']=compare_feeder(self.feeder_doc,self.cfg['feeder'],[a['hex'] for a in snap['aircraft']],now)
            snap['rf_lab']={'groups':grouped(snap['aircraft']),'history':copy.deepcopy(self.rf_report),'gain_plan':gain_plan(snap),'operations':operations(snap),
                            'trial':self.gain_trial.view(mono),'conditional':self.conditional.info(mono) if self.conditional.signature is not None and self.conditional.signature==self.conditional_signature() else {'window_seconds':300,'observed_bins':0,'rows':[],'note':'Need simultaneous full-power reception with deduplication enabled'}}
            snap['feeder']['upstream']=copy.deepcopy(self.addon_release) if self.cfg['feeder']['enabled'] else None
        snap['spatial']=self.spatial.info()
        snap['flight_recorder']=self.flight_recorder.info()
        return snap

    def compact(self,snap):
        return {'ts':snap['ts'],'rx':[dict((k,r[k]) for k in ('rate','aircraft','positions','max_live_nm','p95_nm','signal','noise','avg_beast_dbfs','samples_dropped','accepted_clean','accepted_repaired','bad','state','profile','http_age','rate','p50_nm','peak_nm','peak_hex','coverage','live_coverage','strong_signals','samples_processed','unknown_icao','restarts','connections','frames','selected','formats')) for r in snap['receivers']],
                'union':snap['comparison']['union'],'shared':snap['comparison']['shared'],'only':snap['comparison']['only'],
                'output_rate':snap['merge']['rate'],'duplicates':snap['merge']['duplicates'],'frames':snap['merge']['frames'],
                'timing':snap['timing'],'capture':snap['capture'],'power':snap['analytics']['power'],'mlat':snap['mlat'],
                'network_enrichment':{name:{k:r.get(k) for k in ('requests_today','daily_limit','fresh_positions','matches_session','correlated_counts','correlated_p95_nm','correlated_max_nm')}
                                      for name,r in snap['analytics'].get('enrichment',{}).get('network',{}).items()},
                'rf_lab':{'trial':snap['rf_lab']['trial'],'tuning_exclusion_s':snap['cooperative']['tuning_exclusion_s'],'conditional':snap['rf_lab']['conditional'],'groups':snap['rf_lab']['groups']},
                'cooperative':{k:snap['cooperative'][k] for k in ('ownership','handoffs','candidates','verified_cache','shadow_recovered','soft_recovered','decoders','gain_study')}}

    def monitor(self):
        prev=time.monotonic()
        next_save=0
        next_spatial=0
        last_counts=[0,0]
        last_out=0
        last_states=[None,None]
        next_heartbeat=0
        while not self.stop.wait(1):
            now=time.monotonic()
            dt=max(.001,now-prev)
            with self.lock:
                for i,r in enumerate(self.receivers):
                    r.rate=(r.frames-last_counts[i])/dt
                    last_counts[i]=r.frames
                self.output_rate=round((self.merged-last_out)/dt,1)
                last_out=self.merged
            prev=now
            snap=self.snapshot()
            self.flight_recorder.observe(snap,now)
            if now>=next_spatial:
                next_spatial=now+SPATIAL_STEP
                with self.lock:
                    if self.cfg['spatial']['enabled']:
                        wall=time.time()
                        rec=[r.snapshot(wall) for r in self.receivers]
                        # Receiver aircraft dictionaries and external position maps
                        # are replaced, not mutated, by the telemetry workers.
                        self.spatial.offer(dict(self.cfg['site']),[copy.deepcopy(r.get('device_identity')) for r in self.cfg['receivers']],
                                           rec,self.external_positions,wall,self.cfg['enrichment']['max_age_seconds'])
            with self.lock:self.conditional.reset(self.conditional_signature() if all(self.receiver_healthy(r) and r['profile']=='full' for r in snap['receivers']) else None)
            self.gain_study.update(snap,now)
            if not self.demo and now>=self.next_hints:
                self.next_hints=now+5
                with self.lock:links=[r.decoder_link if r.identity_verified and r.connected else None for r in self.receivers] if self.cfg['cooperative']['peer_hints'] else []
                for i,link in enumerate(links):
                    if link:link.send_hints(self.cooperation.peer_hints(i,now))
            for i,r in enumerate(snap['receivers']):
                if last_states[i]!=r['state']:
                    self.event(f'RX{i+1}: {r["state"]}')
                    last_states[i]=r['state']
            if not self.demo:
                self.update_mlat(snap,now)
                self.update_power(snap,now)
                self.mlat_router.heartbeat(now)
            if now>=next_save:
                sample=self.compact(snap)
                try: self.history.add(sample,self.cfg['retention_days'])
                except (OSError,sqlite3.Error) as exc: self.event(f'History write failed: {exc}')
                if not self.demo:
                    with self.lock:
                        detail=[{'aircraft':copy.deepcopy(r.aircraft),'stats':copy.deepcopy(r.stats)} for r in self.receivers]
                    self.capture.event({'type':'telemetry','ts':snap['ts'],'sample':sample,
                                        'receivers':detail,'comparison':snap['comparison'],'config':snap['config']})
                next_save=now+self.cfg['sample_seconds']
            if self.supervised and now>=next_heartbeat:
                next_heartbeat=now+5
                try:print('DUALSKY_MONITOR_HEARTBEAT',flush=True)
                except OSError:pass

    def analytics_loop(self):
        while not self.stop.is_set():
            try:
                pred=forecast(self.history.iter_recent(14*24))
                rf=rf_report(self.history.iter_recent(14*24))
                with self.lock:
                    self.prediction=pred;self.forecast_time=time.time();self.forecast_error=None;self.rf_report=rf
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:
                with self.lock:
                    self.prediction=[];self.forecast_error=str(exc)
            self.stop.wait(300)

    def feeder_loop(self):
        last=None;next_poll=0
        while not self.stop.is_set():
            with self.lock: settings=dict(self.cfg['feeder'])
            if settings!=last:next_poll=0;last=settings
            if settings['enabled'] and time.monotonic()>=next_poll:
                doc=poll_feeder(settings['url'])
                with self.lock:
                    if self.cfg['feeder']==settings:self.feeder_doc=doc
                next_poll=time.monotonic()+settings['interval_seconds']
            self.stop.wait(1)

    def conditional_signature(self):
        # Caller holds App.lock. Any merge setting/epoch/overflow invalidates window.
        if self.gain_trial.active or any(time.monotonic()<t for t in self.tune_until) or self.cfg['beast']['mode']!='union' or self.cfg['beast']['dedup_ms']<=0 or not all(r.connected and r.identity_verified and r.profile=='full' for r in self.receivers):return None
        return (self.cfg['beast']['dedup_ms'],self.overload,*[r.connections for r in self.receivers],*[r['gain'] for r in self.cfg['receivers']])

    def check_addon(self):
        with self.lock:
            if not self.cfg['feeder']['enabled']:raise ValueError('Enable the optional ADSB.im add-on first')
        if not self.addon_lock.acquire(blocking=False):raise ValueError('Official source request already running')
        try:
            release=latest_adsbim()
            with self.lock:
                if not self.cfg['feeder']['enabled']:raise ValueError('Add-on disabled during request')
                self.addon_release=release
            return release
        finally:self.addon_lock.release()

    def download_addon(self):
        with self.lock:
            if not self.cfg['feeder']['enabled'] or not self.addon_release:raise ValueError('Enable add-on and check the official release first')
            release=copy.deepcopy(self.addon_release)
        if not self.addon_lock.acquire(blocking=False):raise ValueError('Official source request already running')
        try:return release['tag'],adsbim_kit(release)
        finally:self.addon_lock.release()

    def start_gain_trial(self,data):
        with self.lock:
            if self.power_transition is not None or self.rescan_pending or any(time.monotonic()<t for t in self.tune_until):raise ValueError('Wait for receiver transitions to finish')
            if self.gain_trial.last_result is not None and self.gain_trial.last_result is not self.trial_recorded:raise ValueError('Wait for previous experiment result to be recorded')
            self.gain_trial.start(self.snapshot(),data.get('minutes',5),time.monotonic())
            self.trial_recorded=None
            result=self.gain_trial.view(time.monotonic())
        self.event('Supervised gain experiment started on RX'+str(result['receiver']+1))
        return result

    def cancel_gain_trial(self):
        with self.lock:
            self.gain_trial.cancel()
            return self.gain_trial.view(time.monotonic())

    def trial_loop(self):
        while not self.stop.wait(1):
            with self.lock:
                if not self.gain_trial.active:continue
                now=time.monotonic();snap=self.snapshot()
                cmd=self.gain_trial.step(snap,now)
                if cmd:
                    kind,i,value=cmd;r=self.receivers[i];link=r.decoder_link
                    elected=self.mlat_router.info()['selected']
                    permitted=elected!=i and self.receiver_healthy(snap['receivers'][1-i])
                    if kind=='restart':
                        # Never restart the only usable receiver. Leave the saved
                        # gain unchanged and show a persistent unresolved warning.
                        if permitted and r.desired:
                            r.identity_verified=False;r.generation+=1;r.wake.set()
                            self.tune_until[i]=now+25
                            self.event(f'RX{i+1}: guarded restart after uncertain rollback; configured baseline will be used')
                        else:self.event(f'RX{i+1}: rollback unverified; restart deferred to preserve reception')
                    else:
                        permitted=(elected!=i and self.receiver_healthy(snap['receivers'][i]) and (kind=='restore' or permitted) and r.connections==self.gain_trial.epochs[i] and link is not None)
                        self.tune_until[i]=now+25
                        self.power_override_until=max(self.power_override_until,now+60)
            if cmd and kind!='restart':
                ack=None
                if permitted:
                    try:ack=link.request('gain',round(value*10))
                    except (OSError,RuntimeError):pass
                with self.lock:self.gain_trial.ack(kind,ack,time.monotonic())
                self.event(f'RX{i+1}: trial {kind} '+('acknowledged' if ack and ack.get('rc')==0 else 'uncertain'))
            with self.lock:
                result=self.gain_trial.last_result if not self.gain_trial.active else None
                if result is None or result is self.trial_recorded:continue
                self.trial_recorded=result
                self.power_override_until=max(self.power_override_until,time.monotonic()+60)
                record=copy.deepcopy(result)
            try:atomic_json(self.data_dir/'last-gain-trial.json',record)
            except OSError as exc:self.event(f'Gain trial result persistence failed: {exc}')
            self.capture.event({'type':'gain_trial','ts':time.time(),'result':record})
            self.event('Gain experiment: '+record['reason'])

    def enrichment_loop(self):
        registry_at=0
        registry_version=None
        registry_error=None
        while not self.stop.is_set():
            with self.lock:
                settings=copy.deepcopy(self.cfg['enrichment'])
                site=copy.deepcopy(self.cfg['site'])
                poll_seconds=self.cfg['poll_seconds']
            errors=[]
            now=time.time()
            if now>=registry_at:
                registry_at=now+60
                try:
                    path=ROOT/settings['registry'] if settings['registry'] else None
                    version=(str(path),path.stat().st_mtime_ns) if path else (None,0)
                    if version!=registry_version:
                        registry=registry_load(path) if path else {}
                        with self.lock:self.registry=registry
                        registry_version=version
                    registry_error=None
                except (OSError,ValueError) as exc:
                    registry_version=None
                    registry_error=str(exc)
                    with self.lock:self.registry={}
            if registry_error:errors.append(registry_error)
            try:
                positions=fetch_positions(settings['url'],settings['max_age_seconds']) if settings['url'] else {}
            except (OSError,ValueError,http.client.HTTPException) as exc:
                positions={};errors.append(str(exc))
            with self.lock:
                rec=[r.snapshot(time.time()) for r in self.receivers]
                ids=eligible(rec,positions,time.time(),settings['max_age_seconds'],poll_seconds,site)
            count=len(positions)
            network,report=self.network_positions.poll(ids,settings['providers'],settings['max_age_seconds'])
            with self.lock:
                # A setting changed during a request: do not publish old results.
                if self.cfg['enrichment']!=settings or self.cfg['site']!=site:
                    continue
                self.external_positions={**network,**positions}
                self.feeder_position_count=count
                self.network_report=report
                self.cooperation.set_network_hints(network if settings['shadow_assist'] else {},settings['max_age_seconds'])
                self.enrichment_error='; '.join(errors) or None
                self.enrichment_time=time.time()
            self.stop.wait(15)

    def feedback_loop(self):
        last_url=None
        next_poll=0
        while not self.stop.is_set():
            with self.lock:url=self.cfg['mlat'].get('feedback_url','')
            if url!=last_url:
                with self.lock:self.feedback_doc=None;self.feedback_error=None;self.feedback_updated=None
                last_url=url;next_poll=0
            if url and time.monotonic()>=next_poll:
                try:doc=fetch_feedback(url);error=None
                except (OSError,ValueError,TypeError,http.client.HTTPException) as exc:
                    doc=None;error=str(exc)[:200]
                with self.lock:
                    if self.cfg['mlat'].get('feedback_url')==url:
                        self.feedback_doc=doc;self.feedback_error=error;self.feedback_updated=time.time()
                next_poll=time.monotonic()+30
            self.stop.wait(2)

    @staticmethod
    def receiver_healthy(r):
        return r['desired'] and r['identity_verified'] and r['connected'] and r['state'] in ('online','silent') and r['http_age'] is not None and r['http_age']<=15

    def update_mlat(self,snap,now):
        with self.lock:
            healthy=[self.receiver_healthy(r) and now>=self.tune_until[i] and not (self.gain_trial.active and self.gain_trial.target==i) for i,r in enumerate(snap['receivers'])]
        current=self.mlat_router.info()['selected']
        quality=snap['mlat']['quality']
        with self.lock:
            mcfg=copy.deepcopy(self.cfg['mlat']);feedback=copy.deepcopy(self.feedback_doc)
            noise_rows=[dict(r,noise=r.get('noise') if self.cfg['receivers'][i].get('measure_noise') else None) for i,r in enumerate(snap['receivers'])]
        self.mlat_quality.update_noise(noise_rows,now)
        model=self.mlat_composite.update(snap,quality,mcfg,now,feedback)
        snap['mlat']['composite']=copy.deepcopy(model)
        target=self.mlat_selector.decide(now,mcfg,healthy,quality,current,model)
        epoch=snap['receivers'][target]['connections'] if target is not None else None
        # Recheck the live stream epoch just before election.
        with self.lock:
            if target is not None and (self.receivers[target].connections!=epoch or not self.receivers[target].identity_verified or not self.receivers[target].connected or time.monotonic()<self.tune_until[target] or (self.gain_trial.active and self.gain_trial.target==target)):
                target=None;epoch=None
            if self.mlat_router.select(target,epoch,self.mlat_selector.reason,now):
                self.event('MLAT single-clock source: '+(f'RX{target+1}' if target is not None else 'none')+'; '+self.mlat_selector.reason+'; clients reconnect and resynchronize')

    def update_power(self,snap,now):
        with self.lock:
            if self.gain_trial.active or any(now<t for t in self.tune_until):return
        with self.lock:
            p=self.cfg['power']
            pred,prewake=forecast_guard(self.prediction,self.forecast_time,snap['ts'],p)
            selected=self.mlat_router.info()['selected']
            protected=[bool(snap['outputs'][i+1]['clients']) or p.get(f'mlat_rx{i+1}',False) or self.cfg['mlat']['mode']==f'rx{i+1}' or (p['protect_elected'] and selected==i) for i in (0,1)]
            targets=self.power_policy.update(now,p,snap,pred,protected,selected,now<self.power_override_until or prewake)
            if prewake:self.power_policy.reason="Forecast pre-wake: impending busy hour"
            # Stage at most one restart; never stop/reconfigure a usable clock
            # until the alternative is available. Wake sleeping SDRs first.
            healthy=[self.receiver_healthy(r) for r in snap['receivers']]
            current=[r.profile for r in self.receivers]
            self.power_transition_reason=None
            # If an earlier transition has not settled, avoid starting another
            # one. Recovery/wake from standby is still always permitted.
            if self.power_transition is not None:
                idx,started=self.power_transition
                if healthy[idx] or (current[idx]=='standby' and self.receivers[idx].proc is None):
                    self.power_transition=None
                elif now-started<35:
                    urgent=any(current[i]=='standby' and targets[i]!='standby' for i in (0,1))
                    if not urgent:
                        self.power_transition_reason=f'Waiting for RX{idx+1} profile transition'
                        return
                else:
                    self.power_transition=None
                    self.power_policy.profiles=('full','full')
                    self.power_policy.probe_until=now+p['probe_minutes']*60
                    self.power_policy.survivor=None
                    self.power_policy.quiet_since=None
                    targets=('full','full')
                    self.event(f'RX{idx+1} profile transition failed to settle; restoring full power when safe')
            diffs=[i for i in (0,1) if targets[i]!=current[i]]
            if not diffs:return
            # A requested standby is applied last, after the survivor is ready.
            diffs.sort(key=lambda i:(0 if current[i]=='standby' else 2 if targets[i]=='standby' else 1, i==selected))
            for i in diffs:
                other=1-i;r=self.receivers[i];target=targets[i]
                if target=='standby':
                    if not healthy[other] or current[other]!=targets[other]:continue
                    if protected[i]:continue
                    if selected==i:
                        epoch=self.receivers[other].connections
                        if self.mlat_router.select(other,epoch,'Power-managed handoff: survivor ready',now):
                            self.event(f'MLAT handed off to RX{other+1} before standby; resynchronization required')
                            self.mlat_selector.changed=now
                            self.mlat_selector.candidate=None;self.mlat_selector.since=None
                elif current[i]!='standby' and healthy[i] and not healthy[other]:
                    # Keep the only working receiver on-air. If the other cannot
                    # start, defer the power change rather than break the feed.
                    continue
                if self.mlat_router.info()['selected']==i:
                    self.mlat_router.invalidate(i,r.connections,'Power profile restart')
                old=r.profile;r.profile=target;r.identity_verified=False;r.last_http=None
                r.generation+=1;r.wake.set()
                self.power_transition=(i,now)
                self.event(f'RX{i+1} power profile {old} → {target}: {self.power_policy.reason}')
                return
            self.power_transition_reason='Deferred: preserving the only healthy receiver or waiting for survivor'

    def live_tune(self,data):
        """Session-only experiment on a non-elected healthy SDR. No clock changes."""
        i=data.get('receiver');op=data.get('op');value=data.get('value')
        if type(i) is not int or i not in (0,1) or op not in ('gain','phase','range'):
            raise ValueError('Invalid live tuning request')
        if not number(value):raise ValueError('Invalid tuning value')
        if op=='gain':
            if not 0<=value<=60 or abs(value*10-round(value*10))>1e-6:raise ValueError('Gain must be an exact 0.1 dB step')
            v=round(value*10)
        elif op=='phase':
            if value not in (0,1):raise ValueError('Phase must be 0 or 1')
            v=int(value)
        else:
            if not 1<=value<=500 or int(value)!=value:raise ValueError('Range must be whole nautical miles (1–500)')
            v=int(value)
        with self.lock:
            now=time.monotonic()
            if self.demo or not self.cfg['cooperative']['experimental_tuning']:raise ValueError('Experimental tuning is disabled')
            if self.gain_trial.active:raise ValueError('Cancel the supervised gain experiment first')
            selected=self.mlat_router.info()['selected']
            if selected is None or selected==i:raise ValueError('Tune only the non-elected receiver while the other clock is elected')
            r=self.receivers[i];link=r.decoder_link
            if not self.receiver_healthy(r.snapshot(time.time())) or r.profile!='full' or not link:
                raise ValueError('Receiver not healthy/full-power or missing modified decoder')
            if any(now<t for t in self.tune_until):raise ValueError('Wait for the current tuning exclusion to settle')
            info=link.info()
            if not info['available'] or not info['status']['tuning_allowed']:raise ValueError('Restart with the experimental decoder and enabled tuning')
            if op=='gain' and value not in info['gain_steps_db']:raise ValueError('Choose an actual reported tuner gain step')
            # Hold the candidate out of election before sending, and recheck
            # this lease in update_mlat immediately before source selection.
            self.tune_until[i]=now+20
            self.power_override_until=max(self.power_override_until,now+60)
            record={'ts':time.time(),'receiver':i,'op':op,'requested':value,'before':info['status'],'state':'pending'}
            self.last_live_tune[i]=record
        try:
            ack=link.request(op,v)
            record.update(ack=ack,state='acknowledged' if ack['rc']==0 else 'rejected')
            if ack['rc']!=0:raise RuntimeError(f"Decoder rejected tuning (code {ack['rc']}, reported setting {ack['actual']})")
            self.event(f'RX{i+1} live {op} experiment acknowledged: {value}; session only')
            return dict(record)
        except (RuntimeError,OSError) as exc:
            record.update(state='uncertain' if 'ack' not in record else 'rejected',error=str(exc))
            self.event(f'RX{i+1} live {op} experiment: {exc}')
            raise
        finally:
            with self.lock:self.last_live_tune[i]=dict(record)
            self.capture.event({'type':'live_tune',**record})

    def apply_settings(self, data):
        if self.demo: raise ValueError('Demo settings are read-only.')
        with self.lock:
            if self.gain_trial.active:raise ValueError('Cancel the supervised gain experiment before changing configuration')
            before=copy.deepcopy(self.cfg)
            after=copy.deepcopy(self.cfg)
            if 'site' in data:
                for k in ('name','latitude','longitude'):
                    if k in data['site']: after['site'][k]=data['site'][k]
            if 'receivers' in data:
                if len(data['receivers'])!=2: raise ValueError('Expected two receivers.')
                for i,new in enumerate(data['receivers']):
                    for k in ('name','gain','ppm','device_identity','max_range_nm','fix','oversample','phase_enhance','measure_noise','dcfilter'):
                        if k in new: after['receivers'][i][k]=new[k]
            if 'beast' in data:
                for k in ('mode','dedup_ms'):
                    if k in data['beast']: after['beast'][k]=data['beast'][k]
            for section,keys in [('dashboard',('trusted_networks',)),('spatial',('enabled','days','max_mib')),('flight_recorder',('enabled',)),('capture',('max_gib','reserve_gib')),
                                 ('cooperative',('candidate_rate','candidate_capture','candidate_cap_mib','softbits','peer_hints','experimental_tuning','owner_hold_s','owner_margin','gain_trials')),
                                 ('power',('mode','max_rate','max_aircraft','quiet_minutes','max_sleep_minutes','probe_minutes','min_days','mlat_rx2','mlat_rx1','max_exclusive','prewake_minutes','protect_elected')),
                                 ('enrichment',('url','registry','max_age_seconds','providers','shadow_assist')),
                                 ('feeder',('enabled','url','interval_seconds')),
                                 ('mlat',('mode','window_seconds','hold_seconds','cooldown_seconds','min_pairs','margin_db','min_rate_ratio','min_win_fraction','failover_silence_seconds','strategy','score_margin','feedback_url','feedback_max_age_seconds'))]:
                if section in data:
                    for k in keys:
                        if k in data[section]:after[section][k]=data[section][k]
            validate(after)
            snapshot_config(self.data_dir,before)
            atomic_json(self.config_path,after)
            self.cfg=after
            if before['enrichment']!=after['enrichment'] or before['site']!=after['site']:
                self.external_positions={};self.network_report={};self.feeder_position_count=0
                self.cooperation.set_network_hints({},after['enrichment']['max_age_seconds'])
            if before['feeder']!=after['feeder']:
                self.feeder_doc=None
                if not after['feeder']['enabled']:self.addon_release=None
            if before['mlat']['feedback_url']!=after['mlat']['feedback_url']:
                self.feedback_doc=None;self.feedback_error=None;self.feedback_updated=None
            if before['power']['mode']!=after['power']['mode'] and after['power']['mode']!='off':self.power_override_until=0
            self.spatial.settings=dict(after['spatial'])
            self.flight_recorder.configure(after['flight_recorder']['enabled'])
            self.capture.settings=after['capture']
            self.candidate_journal.settings=after['cooperative']
            changed_site=before['site']!=after['site']
            for i,r in enumerate(self.receivers):
                if changed_site or before['receivers'][i]['max_range_nm']!=after['receivers'][i]['max_range_nm']:
                    r.coverage=[[0.]*16 for _ in range(5)]
                    r.peak=r.peak_aircraft=None
                if changed_site or before['receivers'][i]!=after['receivers'][i]:
                    self.power_override_until=time.monotonic()+1800
                    r.identity_verified=False
                    r.identity_error=None
                    r.generation+=1
                    r.wake.set()
        self.event('Settings saved; changed decoders restart automatically')

    def reset_coverage(self):
        with self.lock:
            for r in self.receivers:
                r.coverage=[[0.]*16 for _ in range(5)]
                r.peak=r.peak_aircraft=None
        self.event('Session coverage reset')

    def shutdown(self):
        self.stop.set()
        for s in [self.feed]+self.individual+[self.mlat_feed]: s.close()
        deadline=time.monotonic()+8
        while any(r.proc and r.proc.poll() is None for r in self.receivers) and time.monotonic()<deadline:
            time.sleep(.1)
        if self.job: self.job.close()
        self.capture.close()
        self.candidate_journal.close()
        self.spatial.close();self.flight_recorder.close()

    def simulate(self):
        from geometry import range_bearing
        self.cfg['site'].update({'name':'Offline simulation','latitude':60.80,'longitude':11.07})
        rng=random.Random(48291)
        plane=[]
        for n in range(48):
            theta=rng.uniform(0,math.tau); rad=rng.uniform(.05,2.4)
            plane.append({'hex':f'{0x478000+n:06x}','flight':f'DEMO{n:02}','altitude':rng.randrange(30,420)*100,
                          'lat':60.8+math.cos(theta)*rad,'lon':11.07+math.sin(theta)*rad*1.8,'seen':1,'seen_pos':1,'messages':200,
                          'speed':rng.randrange(170,490),'track':rng.randrange(360)})
        while not self.stop.wait(1):
            now=time.time()
            rates=[rng.randint(900,1300),rng.randint(700,1100)]
            with self.lock:
                for i,r in enumerate(self.receivers):
                    if not r.desired: continue
                    r.connected=r.demo_alive=True
                    r.process_start=r.process_start or now
                    r.last_frame=r.last_http=now
                    r.frames+=rates[i]
                    r.bytes+=rates[i]*22
                    r.signal_avg=-18-i*2
                    rec=[]
                    for j,p in enumerate(plane):
                        if (j%5==0 and i==1) or (j%7==0 and i==0): continue
                        if rng.random()<.04: continue
                        a=dict(p, rssi=round(-8-rng.random()*22-i*1.1,1))
                        rec.append(a)
                    r.update_aircraft(rec)
                    r.stats={'last1min':{'local':{'signal':-16-i*2,'noise':-32+i,'peak_signal':-2,'strong_signals':12,
                                                              'accepted':[rates[i]*55,250], 'bad':11000,'samples_dropped':0,'samples_processed':144000000}}}
                if all(r.desired for r in self.receivers):
                    overlap=min(rates)//3
                    self.duplicates+=overlap
                    self.merged+=sum(rates)-overlap
                    for i,r in enumerate(self.receivers):
                        selected=rates[i]-(overlap//2 if i==0 else overlap-overlap//2)
                        r.selected+=selected
                        self.output_by_receiver[i]+=selected
                else:
                    for i,r in enumerate(self.receivers):
                        if r.desired:
                            self.merged+=rates[i]; r.selected+=rates[i]; self.output_by_receiver[i]+=rates[i]

def make_handler(app,auth=None):
    class Handler(BaseHTTPRequestHandler):
        server_version='DualSky/'+VERSION
        def log_message(self, format, *args):
            return
        def respond(self, body, content_type='application/json; charset=utf-8', code=200, headers=None):
            if isinstance(body,(list,dict)): body=json.dumps(body,ensure_ascii=False,allow_nan=False)
            if isinstance(body,str): body=body.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type',content_type)
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.send_header('Connection','close')
            if headers:
                for k,v in headers.items(): self.send_header(k,v)
            self.end_headers()
            try: self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError): pass
        def local(self):
            return self.client_address[0].startswith('127.') and self.connection.getsockname()[0].startswith('127.')
        def secure(self):
            return isinstance(self.connection,ssl.SSLSocket)
        def context_ok(self):
            # Only direct clients. Do not trust forwarded proxy headers.
            if any(k in self.headers for k in ('Forwarded','X-Forwarded-For','X-Forwarded-Host','X-Forwarded-Proto','X-Real-IP')):
                return False
            hosts=getattr(app,'cfg',{}).get('dashboard',{}).get('allowed_hosts',[])
            if not self.secure():hosts=[]
            local_ip,port=self.connection.getsockname()[:2]
            return (len(self.headers.get_all('Host',[]))==1 and trusted_client(self.client_address[0],getattr(app,'cfg',{}).get('dashboard',{}).get('trusted_networks'))
                    and valid_host(self.headers.get('Host'),local_ip,port,self.secure(),hosts))
        def origin_ok(self):
            scheme='https' if self.secure() else 'http'
            return (len(self.headers.get_all('Origin',[]))==1
                    and self.headers.get('Origin')==scheme+'://'+self.headers.get('Host',''))
        def access(self):
            if getattr(app,'demo',False) and self.local():return {'role':'demo'}
            return auth.session(self.headers.get('Cookie'),self.secure()) if auth and (self.local() or self.secure()) else None
        def read_json(self):
            n=int(self.headers.get('Content-Length',0))
            if (len(self.headers.get_all('Content-Length',[]))!=1 or 'Transfer-Encoding' in self.headers or
                not 0<n<=16000 or self.headers.get_content_type()!='application/json'):
                raise ValueError('Expected small JSON request.')
            body=json.loads(self.rfile.read(n))
            if not isinstance(body,dict):raise ValueError('Expected a JSON object.')
            return body
        def viewer_state(self,snap):
            return public_state(snap,VERSION,app.cfg['retention_days'])
        def do_GET(self):
            url=urllib.parse.urlsplit(self.path)
            path=url.path
            if not self.context_ok():
                self.respond({'error':'Untrusted request host or client.'},code=403);return
            try:
                if path=='/api/auth/status':
                    session=self.access()
                    self.respond({'role':session['role'] if session else None,'setup':bool(auth and not auth.ready and not auth.error and self.local()),'error':auth.error if auth and self.local() else None,'transport_ok':self.local() or self.secure(),'csrf':session.get('csrf') if session else None,'guest_enabled':bool(auth and auth.ready and auth.guest_enabled),'guest':bool(session and session.get('guest'))})
                    return
                session=self.access()
                if path in ('/metrics','/api/metrics'):
                    if not (session and session['role'] in ('admin','demo') or auth and (self.local() or self.secure()) and auth.metric_allowed(self.headers.get('Authorization'))):
                        self.respond({'error':'Monitoring credential required.'},code=401);return
                elif path.startswith('/api/'):
                    if not session:
                        self.respond({'error':'Login required.'},code=401);return
                    if session['role']=='viewer' and path not in ('/api/state','/api/history'):
                        self.respond({'error':'Administrator required.'},code=403);return
                if path=='/':
                    self.respond((ROOT/'web/index.html').read_bytes(),'text/html; charset=utf-8')
                elif path=='/style.css':
                    self.respond((ROOT/'web/style.css').read_bytes(),'text/css; charset=utf-8')
                elif path in ('/app.js','/auth.js'):
                    self.respond((ROOT/'web'/path[1:]).read_bytes(),'application/javascript; charset=utf-8')
                elif path in ('/favicon.ico','/icons/dualsky.ico'):
                    self.respond((ROOT/'web/icons/dualsky.ico').read_bytes(),'image/x-icon')
                elif path in ('/icons/radar-16.png',*('/icons/radar-'+str(n)+'.webp' for n in (24,32,64,128,256,512))):
                    self.respond((ROOT/'web'/path[1:]).read_bytes(),'image/png' if path.endswith('.png') else 'image/webp')
                elif path in (
                    '/fonts/Oxanium-Variable.ttf',
                    '/fonts/ChakraPetch-Regular.ttf','/fonts/ChakraPetch-Medium.ttf','/fonts/ChakraPetch-SemiBold.ttf',
                    '/fonts/IBMPlexMono-Regular.ttf','/fonts/IBMPlexMono-Medium.ttf',
                    '/fonts/oxanium-OFL.txt','/fonts/chakrapetch-OFL.txt','/fonts/ibmplexmono-OFL.txt'):
                    self.respond((ROOT/'web'/path[1:]).read_bytes(),'font/ttf' if path.endswith('.ttf') else 'text/plain; charset=utf-8')
                elif path=='/api/auth/sessions':
                    if not auth or session['role']!='admin':self.respond({'error':'Administrator required.'},code=403);return
                    self.respond({'sessions':auth.session_list(self.headers.get('Cookie')),'guest_enabled':auth.guest_enabled,
                                  'trusted_networks':app.cfg['dashboard'].get('trusted_networks',[])})
                elif path=='/api/spatial':
                    q=urllib.parse.parse_qs(url.query)
                    with app.lock:
                        epoch=site_key(app.cfg['site'],[r.get('device_identity') for r in app.cfg['receivers']])
                    self.respond(app.spatial.report(epoch,int(q.get('hours',['24'])[0]),int(q.get('alt',['-1'])[0]),
                                                   q.get('source',['all'])[0],q.get('phase',['all'])[0]))
                elif path=='/api/flight-recorder':
                    self.respond(app.flight_recorder.report())
                elif path=='/api/flight-recorder/incident':
                    identifier=urllib.parse.parse_qs(url.query).get('id',[''])[0]
                    doc=app.flight_recorder.read(identifier)
                    self.respond(doc,headers={'Content-Disposition':f'attachment; filename="dualsky-incident-{identifier}.json"'})
                elif path=='/api/rf-lab':
                    self.respond(app.snapshot()['rf_lab'])
                elif path=='/api/feeder':
                    self.respond(app.snapshot()['feeder'])
                elif path=='/api/state':
                    snap=app.snapshot()
                    if session['role']=='viewer':snap=self.viewer_state(snap)
                    snap['can_control']=session['role']=='admin' and not app.demo
                    snap['role']=session['role']
                    if snap['can_control']:
                        snap['control_token']=session['csrf']
                        if getattr(app,'updates',None):snap['updates']=app.updates.info()
                    self.respond(snap)
                elif path in ('/api/history','/api/history.csv'):
                    hours=float(urllib.parse.parse_qs(url.query).get('hours',['24'])[0])
                    if not math.isfinite(hours) or not 1<=hours<=app.cfg['retention_days']*24:
                        raise ValueError('History period outside configured retention.')
                    rows=app.history.iter_recent(hours) if path.endswith('.csv') else app.history.fetch(hours,1200)
                    if path.endswith('.csv'):
                        f=io.StringIO()
                        wr=csv.writer(f)
                        keys=['rate','aircraft','positions','max_live_nm','p95_nm','signal','noise','avg_beast_dbfs','samples_dropped','accepted_clean','accepted_repaired','bad','state','profile','http_age']
                        network_fields=('requests_today','fresh_positions','matches_session','rx1_correlated_count','rx2_correlated_count','rx1_correlated_p95_nm','rx2_correlated_p95_nm','rx1_correlated_max_nm','rx2_correlated_max_nm')
                        wr.writerow(['timestamp_utc','union_aircraft','shared_aircraft','rx1_only','rx2_only','merged_rate','duplicates_total','merged_frames_total']+[f'rx{i+1}_{k}' for i in range(2) for k in keys]+['rx1_first_total','rx2_first_total','timing_median_ms','timing_p95_ms','capture_dropped_total','capture_evictions_total','mlat_source','mlat_source_changes_total','mlat_clock_resets_total','mlat_heartbeats_total','mlat_rx1_quarantined_total','mlat_rx2_quarantined_total','mlat_rx1_confirmed_resets_total','mlat_rx2_confirmed_resets_total','mlat_matched_snr_delta_db','mlat_composite_rx1_score','mlat_composite_rx2_score','mlat_feedback_reports','mlat_feedback_eligible_hosts','mlat_network_comparable']+[f'{name}_{field}' for name in PROVIDERS for field in network_fields])
                        for row in rows:
                            m=row.get('mlat',{});clocks=m.get('clock_health') or [{},{}]
                            clocks=(list(clocks)+[{},{}])[:2]
                            scores=(list(m.get('composite',{}).get('scores') or [])+[None,None])[:2]
                            extra=[None if m.get('selected') is None else 'RX'+str(m['selected']+1),
                                   m.get('source_changes'),m.get('clock_jumps'),m.get('heartbeats'),
                                   *[x.get('quarantined_frames') for x in clocks],*[x.get('confirmed_resets') for x in clocks],
                                   m.get('quality',{}).get('median_snr_delta_db'),*scores,
                                   len(m.get('feedback',{}).get('networks') or []) if 'feedback' in m else None,
                                   m.get('feedback',{}).get('eligible_hosts'),m.get('composite',{}).get('network',{}).get('ready')]
                            for name in PROVIDERS:
                                r=row.get('network_enrichment',{}).get(name,{})
                                extra.extend([r.get('requests_today'),r.get('fresh_positions'),r.get('matches_session')])
                                for key in ('correlated_counts','correlated_p95_nm','correlated_max_nm'):
                                    extra.extend(r.get(key) or [None,None])
                            wr.writerow([time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(row['ts'])),row['union'],row['shared'],*row['only'],row['output_rate'],row['duplicates'],row['frames']]+[r.get(k) for r in row['rx'] for k in keys]+row.get('timing',{}).get('first',[None,None,None])[:2]+[row.get('timing',{}).get('median_ms'),row.get('timing',{}).get('p95_ms'),row.get('capture',{}).get('dropped'),row.get('capture',{}).get('evicted')]+extra)
                        self.respond(f.getvalue(),'text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="dualsky-history.csv"'})
                    else:
                        if session['role']=='viewer':
                            rows=public_history(rows)
                        self.respond(rows)
                elif path=='/api/aircraft.csv':
                    rows=app.snapshot()['aircraft']
                    f=io.StringIO(); w=csv.writer(f)
                    w.writerow(['hex','flight','altitude_ft','speed_kt','lat','lon','range_nm','rx1_seen','rx2_seen','rx1_rssi','rx2_rssi','rx1_range_nm','rx2_range_nm','delta_db','rx1_correlated_range_nm','rx2_correlated_range_nm','rx1_correlated_source','rx2_correlated_source','registration','type'])
                    for r in rows:
                        vals=[r[k] for k in ('hex','flight','altitude','speed','lat','lon','range_nm')]+r['receivers']+r['rssi_by_receiver']+r['range_by_receiver']+[r['delta_db']]+r['correlated_ranges_nm']+r['correlated_sources']+[r['registry'].get('registration'),r['registry'].get('type')]
                        # Prevent CSV formula injection from receiver-provided callsigns.
                        w.writerow([("'"+v if isinstance(v,str) and v[:1] in ('=','+','-','@','\t','\r') else v) for v in vals])
                    self.respond(f.getvalue(),'text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="dualsky-aircraft.csv"'})
                elif path=='/api/log':
                    idx=int(urllib.parse.parse_qs(url.query).get('rx',['0'])[0])
                    if idx not in (0,1): raise ValueError('Invalid receiver.')
                    file=app.receivers[idx].log
                    if file.exists():
                        with file.open('rb') as f:
                            f.seek(max(0,file.stat().st_size-48000))
                            content=f.read().decode('utf-8','replace')
                    else: content='No decoder log yet.'
                    self.respond({'log':content})
                elif path in ('/metrics','/api/metrics'):
                    self.respond(exposition(app.snapshot()),'text/plain; version=0.0.4; charset=utf-8')
                elif path=='/api/health':
                    s=app.snapshot()
                    self.respond({'version':VERSION,'uptime':s['uptime'],'receivers':[r['state'] for r in s['receivers']],
                                  'beast_port':app.feed.port,'demo':app.demo})
                else: self.respond({'error':'Not found'},code=404)
            except (ValueError,KeyError,TypeError) as exc:
                self.respond({'error':str(exc)},code=400)
            except (OSError,sqlite3.Error) as exc:
                self.respond({'error':str(exc)},code=500)
        def do_POST(self):
            if not self.context_ok() or not self.origin_ok() or not (self.local() or self.secure()) or getattr(app,'demo',False) or getattr(app,'stop',None) is not None and app.stop.is_set():
                self.respond({'error':'Trusted same-origin administrator connection required.'},code=403);return
            try:
                if self.path in ('/api/auth/login','/api/auth/setup','/api/auth/guest'):
                    if not auth or self.headers.get('X-DualSky-Auth')!='1':
                        self.respond({'error':'Invalid authentication request.'},code=403);return
                    data=self.read_json()
                    if self.path.endswith('/setup'):
                        if not self.local() or not auth.setup(data.get('code'),data.get('password'),self.client_address[0]):
                            self.respond({'error':'Local setup code rejected.'},code=403);return
                        self.respond({'ok':True});return
                    token=auth.guest_login(self.client_address[0],self.secure()) if self.path.endswith('/guest') else auth.login(data.get('role'),data.get('password'),self.client_address[0],self.secure())
                    if not token:
                        self.respond({'error':'Invalid credentials.'},code=401);return
                    self.respond({'ok':True},headers={'Set-Cookie':auth.cookie(token,self.secure())});return
                session=self.access()
                token=self.headers.get('X-DualSky-Token','')
                if not session or not isinstance(token,str) or not hmac.compare_digest(token,session.get('csrf','')):
                    self.respond({'error':'Authenticated session and CSRF token required.'},code=403);return
                data=self.read_json()
                if self.path=='/api/auth/logout':
                    auth.logout(self.headers.get('Cookie'))
                    self.respond({'ok':True},headers={'Set-Cookie':auth.cookie(None,self.secure())});return
                if session['role']!='admin':
                    self.respond({'error':'Administrator required.'},code=403);return
                if self.path=='/api/auth/account':
                    if not auth.verify_admin(data.get('current_password'),self.client_address[0]):
                        self.respond({'error':'Current administrator password required.'},code=403);return
                    auth.set_account(data.get('role'),data.get('password'))
                    self.respond({'ok':True});return
                if self.path in ('/api/auth/guest-settings','/api/auth/networks','/api/auth/revoke'):
                    if not auth.verify_admin(data.get('current_password'),self.client_address[0]):
                        self.respond({'error':'Current administrator password required.'},code=403);return
                    if self.path.endswith('/guest-settings'):auth.set_guest(data.get('enabled'))
                    elif self.path.endswith('/networks'):
                        app.apply_settings({'dashboard':{'trusted_networks':data.get('trusted_networks')}})
                        auth.audit('trusted_networks_changed','admin')
                    else:auth.revoke_session(data.get('id'),self.headers.get('Cookie'))
                    self.respond({'ok':True});return
                if self.path=='/api/auth/metrics':
                    self.respond({'token':auth.rotate_metrics()});return
                if self.path in ('/api/updates/check','/api/updates/download','/api/updates/settings'):
                    if not getattr(app,'updates',None):raise ValueError('Updater unavailable.')
                    if self.path.endswith('/settings'):app.updates.configure(data)
                    else:app.updates.request(download=self.path.endswith('/download'))
                    auth.audit('updater_request','admin')
                    self.respond({'ok':True});return
                auth.audit('control:'+self.path if self.path in ('/api/control','/api/settings','/api/adsbim/check','/api/adsbim/kit','/api/gain-trial/start','/api/gain-trial/cancel','/api/live-tune','/api/discover','/api/reset-coverage') else 'unknown_control','admin')
                if self.path=='/api/control':
                    idx=data['receiver']; action=data['action']
                    if idx not in (0,1) or action not in ('start','stop','restart'): raise ValueError('Invalid action.')
                    with app.lock:
                        if app.gain_trial.active:raise ValueError('Cancel the gain experiment first')
                        app.receivers[idx].command(action)
                elif self.path=='/api/settings':
                    if 'dashboard' in data:raise ValueError('Use the security settings route')
                    app.apply_settings(data)
                elif self.path=='/api/adsbim/check':
                    self.respond(app.check_addon());return
                elif self.path=='/api/adsbim/kit':
                    tag,kit=app.download_addon()
                    self.respond(kit,'application/zip',headers={'Content-Disposition':f'attachment; filename="ADSBim-{tag}-install-kit.zip"'});return
                elif self.path=='/api/gain-trial/start':
                    self.respond(app.start_gain_trial(data));return
                elif self.path=='/api/gain-trial/cancel':
                    self.respond(app.cancel_gain_trial());return
                elif self.path=='/api/live-tune':
                    self.respond(app.live_tune(data));return
                elif self.path=='/api/discover':
                    with app.lock:
                        if app.gain_trial.active:raise ValueError('Cancel the gain experiment before USB rescan')
                        active=app.radios_active()
                    if active and data.get('rescan') is True:
                        app.request_rescan('manual rescan')
                        self.respond({'queued':True})
                    else:
                        self.respond({'devices':app.scan_devices(force=True),'queued':False})
                    return
                elif self.path=='/api/flight-recorder/trigger':
                    self.respond({'id':app.flight_recorder.manual()});return
                elif self.path=='/api/reset-coverage':
                    app.reset_coverage()
                else:
                    self.respond({'error':'Not found'},code=404); return
                self.respond({'ok':True})
            except RateLimited as exc:
                self.respond({'error':str(exc)},code=429,headers={'Retry-After':'60'})
            except (ValueError, KeyError, TypeError, OSError, RuntimeError, http.client.HTTPException) as exc:
                self.respond({'error':str(exc)},code=400)
    return Handler

def internal_port_check(cfg):
    for r in cfg['receivers']:
        for offset in (1,2,3,4,5,6,80):
            p=r['base_port']+offset
            s=socket.socket()
            try: s.bind(('127.0.0.1',p))
            except OSError as exc: raise RuntimeError(f'Internal receiver port {p} is in use. Stop other decoders or change base_port.') from exc
            finally: s.close()

def probe_decoders(cfg):
    """Start the real decoder binaries in net-only mode, checking all configured ports.

    No RTL-SDR opens, no public feed or dashboard starts, and configuration/history
    are not modified. Only loopback listeners use the production decoder ports.
    """
    processes=[]
    job=WindowsJob()
    try:
        for i,r in enumerate(cfg['receivers']):
            log=tempfile.TemporaryFile()
            argv=decoder_command(cfg,i,net_only=True)
            try:
                proc=subprocess.Popen(argv,cwd=str(Path(argv[0]).parent),
                                      stdout=log,stderr=subprocess.STDOUT,
                                      creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            except BaseException:
                log.close()
                raise
            processes.append((i,r,proc,log))
            try: job.add(proc)
            except OSError as exc: print(f'Warning: job assignment: {exc}',flush=True)
        for i,r,proc,log in processes:
            base=r['base_port']
            deadline=time.monotonic()+12
            error=None
            while time.monotonic()<deadline:
                for j,_,child,_ in processes:
                    if child.poll() is not None:
                        raise RuntimeError(f'RX{j+1} exited with code {child.returncode}')
                try:
                    receiver=decoder_json(base+80,'receiver')
                    aircraft=decoder_json(base+80,'aircraft')
                    stats=decoder_json(base+80,'stats')
                    if not isinstance(receiver,dict) or not isinstance(aircraft,dict) or not isinstance(aircraft.get('aircraft'),list) or not isinstance(stats,dict) or 'latest' not in stats:
                        raise ValueError('Unexpected decoder JSON schema')
                    for offset in (1,2,3,4,5,6):
                        with socket.create_connection(('127.0.0.1',base+offset),timeout=1):
                            pass
                    print(f'PASS RX{i+1}: {receiver.get("version","decoder")} — all six TCP listeners and three JSON endpoints accessible.',flush=True)
                    break
                except (OSError,ValueError) as exc:
                    error=exc
                    time.sleep(.25)
            else:
                raise RuntimeError(f'RX{i+1} probe failed: {error}')
        print('PASS: Both TPainter decoders ran concurrently in network-only mode. No SDRs opened.',flush=True)
    finally:
        for i,r,proc,log in processes:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=4)
            log.seek(0)
            output=log.read().decode('utf-8','replace').strip()
            if output:
                print(f'--- RX{i+1} decoder console ---\n{output}',flush=True)
            log.close()
        job.close()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,help='Explicit configuration; defaults to the matching installed service configuration when registered.')
    parser.add_argument('--print-runtime-paths',action='store_true',help='Print resolved config/data paths without starting reception.')
    parser.add_argument('--demo',action='store_true',help='Simulated dashboard only; never opens Beast ports or starts SDRs.')
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--supervised',action='store_true',help='Child of local service host; stdin stop command and monitor heartbeat.')
    parser.add_argument('--data-dir',type=Path,help='Local capture/history/log directory; or DUALSKY_DATA_DIR')
    parser.add_argument('--print-commands',action='store_true')
    parser.add_argument('--probe',action='store_true',help='Run both real Windows decoders in net-only mode to verify their port and JSON compatibility.')
    parser.add_argument('--list-devices',action='store_true',help='List the real TPainter USB enumeration without starting radio reception.')
    parser.add_argument('--recover-admin',action='store_true',help='Offline local reset of admin credentials; revokes viewer and monitoring credentials.')
    parser.add_argument('--restore-config',metavar='SNAPSHOT',help='Offline local restore from data/config-snapshots.')
    parser.add_argument('--enable-lan',nargs=2,metavar=('CERT_PEM','KEY_PEM'),help='Offline configure authenticated direct HTTPS on all IPv4 interfaces.')
    parser.add_argument('--allowed-host',action='append',default=[],help='Additional trusted TLS hostname (repeat with --enable-lan).')
    parser.add_argument('--disable-lan',action='store_true',help='Offline restore loopback-only HTTP.')
    args=parser.parse_args()
    try:
        chosen=args.data_dir or (os.environ.get('DUALSKY_DATA_DIR') if not args.demo else None)
        path,directory=runtime_paths(ROOT,args.config,chosen,args.demo)
        if args.print_runtime_paths:
            print(json.dumps({'config':str(path),'data_dir':str(directory)}))
            return
        if sum(bool(v) for v in (args.recover_admin,args.restore_config,args.enable_lan,args.disable_lan))>1:
            raise ValueError('Use one offline administration operation at a time.')
        if args.restore_config:
            if args.demo:raise ValueError('Offline recovery commands are for the real installation only.')
            with instance_guard(directory):restore_config(directory,path,args.restore_config,validate)
            print('Configuration restored. Restart DualSky.')
            return
        cfg=validate(json.loads(path.read_text(encoding='utf-8')))
        if args.recover_admin or args.enable_lan or args.disable_lan:
            if args.demo:raise ValueError('Offline recovery commands are for the real installation only.')
            with instance_guard(directory):
                if args.recover_admin:
                    password=getpass.getpass(f'New administrator password ({MIN_PASSWORD_LENGTH}–{MAX_PASSWORD_LENGTH} characters; longer recommended): ')
                    if password!=getpass.getpass('Confirm password: '):raise ValueError('Passwords do not match.')
                    Auth(directory).recover(password)
                    print('Administrator reset. Viewer and monitoring credential revoked. Restart DualSky.')
                else:
                    new=copy.deepcopy(cfg)
                    if args.enable_lan:
                        auth=Auth(directory)
                        if not auth.ready:raise ValueError('Set up administrator authentication first.')
                        new['dashboard'].update(host='0.0.0.0',tls_cert=str(Path(args.enable_lan[0]).resolve()),tls_key=str(Path(args.enable_lan[1]).resolve()),allowed_hosts=args.allowed_host)
                        validate(new);listener(new['dashboard'],auth)
                    else:
                        new['dashboard'].update(host='127.0.0.1',tls_cert='',tls_key='',allowed_hosts=[])
                    snapshot_config(directory,cfg);atomic_json(path,new)
                    print('Dashboard configuration saved. Restart DualSky to apply.')
            return
        if args.list_devices or args.print_commands:
            if os.name!='nt': raise RuntimeError('Live SDR enumeration requires Windows.')
            found=discover((ROOT/cfg['decoder_exe']).resolve())
            if args.list_devices:
                print(json.dumps(found,indent=2,ensure_ascii=False))
            else:
                for i in range(2):
                    idx=resolve(found,cfg['receivers'][i].get('device_identity'))
                    print(subprocess.list2cmdline(decoder_command(cfg,i,device_index=idx)))
            return
        if args.probe and args.demo:
            raise ValueError('Choose --probe or --demo, not both.')
        if args.demo:
            if args.supervised and cfg['dashboard']['tls_cert']:
                try:
                    bind,context=listener(cfg['dashboard'],Auth(directory))
                    if not context:raise RuntimeError('TLS prerequisites incomplete')
                    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as trial:trial.bind((bind,0))
                    print('Offline service TLS preflight: '+bind+' (certificate loaded and bind checked)',flush=True)
                except (OSError,ValueError,RuntimeError) as exc:
                    print('Offline service TLS preflight failed: '+str(exc),flush=True)
            cfg['dashboard']={'host':'127.0.0.1','port':8100,'tls_cert':'','tls_key':'','allowed_hosts':[]}
        elif not (ROOT/cfg['decoder_exe']).is_file():
            raise RuntimeError('dump1090 executable not found. Check decoder_exe in config.json.')
        elif os.name!='nt':
            raise RuntimeError('The included TPainter executable runs on Windows. Use --demo here.')
        else: internal_port_check(cfg)
        if args.probe:
            probe_decoders(cfg)
            return
        with instance_guard(directory):
            auth=Auth(directory)
            lan_reason=None
            try:host,tls=listener(cfg['dashboard'],auth,args.demo)
            except (OSError,ValueError) as exc:
                lan_reason='TLS load failed in this process: '+str(exc)
                print('HTTPS configuration unavailable; using local HTTP:',exc,flush=True)
                host,tls='127.0.0.1',None
            app=App(cfg,path,args.demo,data_dir=directory)
            app.supervised=args.supervised
            if not lan_reason and cfg['dashboard']['host']!=host:
                lan_reason='Administrator setup incomplete or TLS certificate/key not configured.'
            app.dashboard_runtime={'requested_host':cfg['dashboard']['host'],'host':host,'port':cfg['dashboard']['port'],
                                   'https':bool(tls),'config_path':str(path),'data_path':str(directory),
                                   'supervised':args.supervised,'listening':False,'reason':lan_reason}
            dashboard=None
            try:
                app.start()
                if not args.demo:
                    app.updates=UpdateManager(directory,VERSION)
                    threading.Thread(target=app.updates.loop,args=(app.stop,),daemon=True,name='release-updater').start()
                scheme='https' if tls else 'http'
                browser_host='127.0.0.1' if host=='0.0.0.0' else host
                url=f'{scheme}://{browser_host}:{cfg["dashboard"]["port"]}/'
                print(f'DualSky {VERSION} — {url}',flush=True)
                if args.demo: print('OFFLINE DEMO — no SDRs or Beast listeners',flush=True)
                else:
                    if auth.setup_code and not args.supervised:
                        print('First-run local administrator setup code (keep private): '+auth.setup_code,flush=True)
                    elif auth.setup_code:print('Run local --recover-admin while service is stopped to create administrator.',flush=True)
                    if auth.error: print(auth.error,flush=True)
                    if cfg['dashboard']['host']!=host:
                        print('LAN dashboard unavailable until administrator setup and direct HTTPS configuration. See PHASE-1.md.',flush=True)
                    print(f'Combined Beast: {cfg["beast"]["host"]}:{cfg["beast"]["port"]}',flush=True)
                    print(f'Elected single-clock MLAT Beast: {cfg["beast"]["host"]}:{cfg["mlat"]["port"]}',flush=True)
                    print('Press Ctrl+C to stop both decoders safely.',flush=True)
                def report_dashboard(message):
                    with app.lock:
                        app.dashboard_runtime['listening']=message.startswith('Dashboard listener ready:')
                        app.dashboard_runtime['listener_status']=message
                    print(message,flush=True);app.event(message)
                dashboard=DashboardSupervisor((host,cfg['dashboard']['port']),make_handler(app,auth),tls,app.stop,report_dashboard,
                      ready=None if args.no_browser else lambda:threading.Timer(.7,lambda:webbrowser.open(url)).start())
                dashboard.start()
                def handle_signal(sig, frame):raise KeyboardInterrupt
                signal.signal(signal.SIGTERM,handle_signal)
                if os.name=='nt' and hasattr(signal,'SIGBREAK'):signal.signal(signal.SIGBREAK,handle_signal)
                if args.supervised:
                    def supervisor_pipe():
                        try:sys.stdin.readline()
                        finally:app.stop.set()
                    threading.Thread(target=supervisor_pipe,daemon=True,name='service-control').start()
                while not app.stop.wait(.5):pass
            except KeyboardInterrupt:
                print('Stopping DualSky...',flush=True)
            finally:
                app.stop.set()
                if dashboard:dashboard.close()
                app.shutdown()
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, http.client.HTTPException) as exc:
        print(f'DualSky startup error: {exc}',file=sys.stderr)
        sys.exit(1)

if __name__=='__main__': main()
