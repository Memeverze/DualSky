"""Socket-level two-source simulation: real manager merge/stream loops, no SDRs."""
import json
import pathlib
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import dualsky
from beast import BeastParser, Frame
from capture import read_capture

class DummyProcess:
    pid=123
    def poll(self): return None

def wait_until(test,seconds=3):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if test(): return True
        time.sleep(.01)
    return False

def free_listener():
    s=socket.socket()
    s.bind(('127.0.0.1',0))
    s.listen()
    s.settimeout(3)
    return s

def free_ports(n):
    sockets=[free_listener() for _ in range(n)]
    ports=[s.getsockname()[1] for s in sockets]
    for s in sockets:s.close()
    return ports

def get_frames(conn,count):
    parser=BeastParser();out=[]
    until=time.monotonic()+3
    while len(out)<count and time.monotonic()<until:
        out+=parser.feed(conn.recv(65536))
    return out

class PipelineTest(unittest.TestCase):
    def test_dual_stream_merge_and_individual_outputs(self):
        cfg=json.loads((ROOT/'config.json').read_text())
        source=[free_listener(),free_listener()]
        clients=[];ingress=[];threads=[]
        try:
            ports=free_ports(3)
            cfg['beast'].update(host='127.0.0.1',port=ports[0],receiver_ports=ports[1:],dedup_ms=150)
            for i,s in enumerate(source):cfg['receivers'][i]['base_port']=s.getsockname()[1]-5
            with tempfile.TemporaryDirectory() as td, patch.object(dualsky,'ROOT',pathlib.Path(td)):
                app=dualsky.App(cfg,pathlib.Path(td)/'config.json')
                app.capture.start()
                try:
                    for o in [app.feed]+app.individual:o.start()
                    t=threading.Thread(target=app.merge_loop,daemon=True);t.start();threads.append(t)
                    for r in app.receivers:
                        r.proc=DummyProcess()
                        t=threading.Thread(target=r.stream,daemon=True);t.start();threads.append(t)
                    for s in source:
                        s.settimeout(.12)
                        with self.assertRaises(TimeoutError):s.accept()
                        s.settimeout(3)
                    for r in app.receivers:r.identity_verified=True
                    ingress=[s.accept()[0] for s in source]
                    clients=[socket.create_connection(('127.0.0.1',p),timeout=3) for p in ports]
                    self.assertTrue(wait_until(lambda: all(o.info()['clients'] for o in [app.feed]+app.individual)))
                    payload=bytes.fromhex('8d1a40621d58c382d690c8ac2863')
                    weak=Frame(0x33,b'\x00\x00\x00\x00\x00\x01'+bytes([20])+payload)
                    strong=Frame(0x33,b'\x00\x00\x00\x00\x00\x02'+bytes([200])+payload)
                    unique=Frame(0x33,b'\x00\x00\x00\x00\x00\x03'+bytes([30])+bytes(14))
                    ingress[0].sendall(weak.encode()+unique.encode())
                    ingress[1].sendall(strong.encode())
                    self.assertEqual(get_frames(clients[1],2),[weak,unique])
                    self.assertEqual(get_frames(clients[2],1),[strong])
                    self.assertCountEqual(get_frames(clients[0],2),[strong,unique])
                    self.assertEqual(app.duplicates,1)
                    self.assertEqual(app.merged,2)
                    self.assertEqual(app.output_by_receiver,[1,1])
                finally:
                    app.stop.set()
                    for o in [app.feed]+app.individual:o.close()
                    for s in ingress+clients:
                        s.close()
                    for t in threads:t.join(timeout=3)
                    if app.job: app.job.close()
                    app.capture.close()
                captures=[record for path in app.capture.directory.glob('*.dsc.gz') for record in read_capture(path)]
                self.assertEqual(sum(r[5]==0 for r in captures),3)
                self.assertEqual(sum(r[5]!=0 for r in captures),2)
                self.assertEqual(sum(r[5]==3 for r in captures),1)
        finally:
            for s in source:s.close()
