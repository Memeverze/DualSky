import copy
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pathlib
import queue
import socket
import sqlite3
from unittest.mock import patch
import sys
import tempfile
import threading
import time
import unittest

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from beast import Frame, BeastParser, Diversity, Fanout
from geometry import range_bearing, percentile, sectors
from dualsky import App, History, decoder_command, decoder_json, validate

def frame(signal=20,stamp=123,ptype=0x33,payload=None):
    payload=payload if payload is not None else bytes.fromhex('8d1a40621d58c382d690c8ac2863')
    return Frame(ptype,stamp.to_bytes(6,'big')+bytes([signal])+payload)

class BeastTests(unittest.TestCase):
    def test_chunks_and_escapes(self):
        frames=[frame(0x1a,0x1a12341a),frame(25,3,0x32,b'\x01\x1a\x02\x03\x04\x05\x06'),frame(80,9,0x31,b'\x1a\x1a')]
        raw=b'garbage'+b''.join(f.encode() for f in frames)
        parser=BeastParser()
        result=[]
        for b in raw:
            result+=parser.feed(bytes([b]))
        self.assertEqual(frames,result)
    def test_resync(self):
        p=BeastParser()
        f=frame(88)
        self.assertEqual(p.feed(b'\x1a\x33\x00\x01\x02'+f.encode()),[f])
    def test_merge_strongest(self):
        d=Diversity(45)
        weak,strong=frame(40,100),frame(190,50000)
        self.assertEqual(d.offer(0,weak,1),[])
        self.assertEqual(d.offer(1,strong,1.02),[])
        self.assertEqual(d.flush(1.06),[(1,strong,True)])
        self.assertEqual(d.flush(2),[])
    def test_same_receiver_repeat_kept(self):
        d=Diversity(45)
        a,b,c=frame(70,1),frame(80,2),frame(90,900)
        for i,f,t in [(0,a,1),(0,b,1.01),(1,c,1.015)]:d.offer(i,f,t)
        self.assertEqual(d.flush(1.1),[(1,c,True),(0,b,False)])
    def test_outside_window_and_distinct_payload(self):
        d=Diversity(20)
        a,b=frame(70,1),frame(99,90)
        c=frame(99,91,payload=b'\x00'*14)
        d.offer(0,a,1)
        self.assertEqual(d.offer(1,b,1.1),[(0,a,False)])
        d.offer(0,c,1.11)
        self.assertEqual(d.flush(2),[(1,b,False),(0,c,False)])
    def test_zero_window(self):
        d=Diversity(0)
        a=frame()
        self.assertEqual(d.offer(1,a,1),[(1,a,False)])

class FanoutTests(unittest.TestCase):
    def test_two_clients_receive_identical_bytes(self):
        stop=threading.Event()
        # Allocate a free test port without using standard feeder port.
        with socket.socket() as p:
            p.bind(('127.0.0.1',0));port=p.getsockname()[1]
        out=Fanout('test','127.0.0.1',port,stop)
        out.start()
        try:
            with socket.create_connection(('127.0.0.1',port),timeout=2) as a,socket.create_connection(('127.0.0.1',port),timeout=2) as b:
                deadline=time.monotonic()+2
                while len(out.info()['clients'])<2 and time.monotonic()<deadline:time.sleep(.01)
                f=frame(0x1a,0x1a)
                raw=f.encode();out.publish(f)
                def get(s):
                    data=b''
                    while len(data)<len(raw):
                        chunk=s.recv(len(raw)-len(data))
                        if not chunk:break
                        data+=chunk
                    return data
                self.assertEqual(get(a),raw);self.assertEqual(get(b),raw)
                self.assertEqual(out.info()['frames'],1)
        finally:stop.set();out.close()

class GeometryTests(unittest.TestCase):
    def test_range_bearing(self):
        d,b=range_bearing(0,0,1,0)
        self.assertAlmostEqual(d,60.04,places=1);self.assertEqual(b,0)
        d,b=range_bearing(0,0,0,1)
        self.assertAlmostEqual(d,60.04,places=1);self.assertAlmostEqual(b,90)
        self.assertEqual(sectors(359),0)
        self.assertEqual(percentile([1,2,3],.95),2.9)

class ConfigTests(unittest.TestCase):
    def setUp(self):self.cfg=json.loads((ROOT/'config.json').read_text())
    def test_default_and_command_ports(self):
        validate(self.cfg)
        a,b=[decoder_command(self.cfg,i,ROOT/'data'/f'rx{i}',device_index=i) for i in (0,1)]
        self.assertEqual(a[a.index('--net-bo-port')+1],'31005')
        self.assertEqual(b[b.index('--net-bo-port')+1],'32005')
        for flags in ['--fix','--oversample','--phase-enhance','--stats-range','--measure-noise','--dcfilter']:
            self.assertIn(flags,a);self.assertIn(flags,b)
        self.assertNotIn('--interactive',a)
        self.assertEqual(a[a.index('--net-ro-size')+1],'0')
    def test_tpainter_v115_windows_argument_compatibility(self):
        # Source: https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L967-L1130
        # --write-json*, --json-location-accuracy are compiled out on Windows.
        # --net-beast makes subsequent --net-ro-port target Beast instead of raw.
        ports = []
        for idx,r in enumerate(self.cfg['receivers']):
            argv=decoder_command(self.cfg,idx,ROOT/'data'/f'rx{idx}',device_index=idx)
            for flag in ('--write-json','--write-json-every','--json-location-accuracy','--net-beast'):
                self.assertNotIn(flag,argv)
            verified={'--quiet','--net','--net-bind-address','--net-ro-size','--net-ro-interval',
                      '--net-buffer','--net-heartbeat','--net-ri-port','--net-ro-port','--net-sbs-port',
                      '--net-bi-port','--net-bo-port','--net-fatsv-port','--net-http-port',
                      '--device-index','--gain','--ppm','--max-range','--stats-range','--fix',
                      '--no-fix','--oversample','--phase-enhance','--measure-noise','--dcfilter',
                      '--lat','--lon','--enable-agc','--modeac','--net-verbatim','--aggressive'}
            self.assertTrue({a for a in argv if a.startswith('--')} <= verified)
            mapping=[int(argv[argv.index(flag)+1]) for flag in ('--net-ri-port','--net-ro-port','--net-sbs-port','--net-bi-port','--net-bo-port','--net-fatsv-port','--net-http-port')]
            self.assertEqual(mapping,[r['base_port']+off for off in (1,2,3,4,5,6,80)])
            ports.extend(mapping)
        self.assertEqual(len(set(ports)),14)
    def test_reject_duplicate_identity(self):
        ident={'vendor':'Realtek','product':'RTL2838','serial':'00000001'}
        self.cfg['receivers'][0]['device_identity']=ident
        self.cfg['receivers'][1]['device_identity']=ident
        with self.assertRaises(ValueError):validate(self.cfg)
    def test_legacy_index_migration_never_binds(self):
        for i,r in enumerate(self.cfg['receivers']):
            r.pop('device_identity',None)
            r['device_index']=i
        validate(self.cfg)
        self.assertTrue(all(r['device_identity'] is None and 'device_index' not in r for r in self.cfg['receivers']))
        with self.assertRaises(ValueError):decoder_command(self.cfg,0)
    def test_resolved_index_used_not_serial(self):
        self.cfg['receivers'][0]['device_identity']={'vendor':'Realtek','product':'RTL2838','serial':'00000001'}
        argv=decoder_command(validate(self.cfg),0,device_index=3)
        self.assertEqual(argv[argv.index('--device-index')+1],'3')
        probe=decoder_command(self.cfg,0,net_only=True)
        self.assertNotIn('--device-index',probe)
        self.assertIn('--net-only',probe)
    def test_reject_duplicate_port(self):
        self.cfg['beast']['port']=31005
        with self.assertRaises(ValueError):validate(self.cfg)
    def test_bad_coordinates(self):
        self.cfg['site']['latitude']=90.01
        self.cfg['site']['longitude']=0
        with self.assertRaises(ValueError):validate(self.cfg)
    def test_coordinates_pass_to_decoder(self):
        self.cfg['site'].update(latitude=60.0,longitude=11.0)
        a=decoder_command(validate(self.cfg),0,ROOT/'data',device_index=0)
        self.assertEqual(a[a.index('--lat')+1],'60.0')
        self.assertEqual(a[a.index('--lon')+1],'11.0')

class DecoderHTTPTests(unittest.TestCase):
    def test_actual_tpainter_http_paths_and_no_proxy(self):
        requests=[]
        data={'/data/receiver.json':{'version':'dump1090-win v1.15-dev'},
              '/data/aircraft.json':{'now':time.time(),'aircraft':[]},
              '/data/stats.json':{'latest':{'local':{'samples_processed':144000000,'samples_dropped':0,'signal':-10.2,'noise':-31.1}}}}
        class MockDecoder(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                requests.append(self.path)
                if self.path not in data:
                    self.send_error(404)
                    return
                body=json.dumps(data[self.path]).encode()
                self.send_response(200)
                self.send_header('Content-Length',str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server=ThreadingHTTPServer(('127.0.0.1',0),MockDecoder)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            p=server.server_port
            with patch.dict(os.environ,{'HTTP_PROXY':'http://127.0.0.1:1','NO_PROXY':''}):
                self.assertEqual(decoder_json(p,'receiver'),data['/data/receiver.json'])
                self.assertEqual(decoder_json(p,'aircraft'),data['/data/aircraft.json'])
                self.assertEqual(decoder_json(p,'stats'),data['/data/stats.json'])
            self.assertEqual(requests,list(data))
            with self.assertRaises(ValueError): decoder_json(p,'../stats')
            data.pop('/data/stats.json')
            with self.assertRaises(OSError): decoder_json(p,'stats')
        finally:
            server.shutdown();server.server_close();thread.join(timeout=2)

class HistoryTests(unittest.TestCase):
    def test_sqlite_connections_closed_on_success_and_error(self):
        # Context-manager transactions don't close sqlite3.Connection themselves.
        import dualsky
        original = sqlite3.connect
        opened = []
        def tracked(*args, **kwargs):
            conn = original(*args, **kwargs)
            opened.append(conn)
            return conn
        with tempfile.TemporaryDirectory() as d:
            with patch.object(dualsky.sqlite3, 'connect', side_effect=tracked):
                h = History(pathlib.Path(d) / 'history.sqlite3')
                h.add({'ts':time.time(), 'foo':3}, 1)
                self.assertEqual(h.fetch(1)[0]['foo'], 3)
                with self.assertRaises(TypeError):
                    h.add({'ts':time.time(), 'not_serializable':object()}, 1)
                self.assertEqual(len(opened), 4)
                for conn in opened:
                    with self.assertRaises(sqlite3.ProgrammingError):
                        conn.execute('SELECT 1')
        self.assertFalse(pathlib.Path(d).exists())
    def test_persistence_and_retention(self):
        with tempfile.TemporaryDirectory() as d:
            h=History(pathlib.Path(d)/'history.sqlite3')
            now=time.time()
            h.add({'ts':now-2*86400,'foo':1},30)
            h.add({'ts':now,'foo':2},1)
            self.assertEqual(len(h.fetch(72)),1)
            self.assertEqual(h.fetch(1)[0]['foo'],2)

if __name__=='__main__':unittest.main()
