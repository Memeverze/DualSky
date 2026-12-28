import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from service_host import MARKER, shutdown_child

ROOT=Path(__file__).resolve().parents[1]
class ChildTest(unittest.TestCase):
    def test_supervised_offline_manager_heartbeat_and_stop(self):
        with tempfile.TemporaryDirectory() as d:
            child=subprocess.Popen([sys.executable,'-u',str(ROOT/'dualsky.py'),'--demo','--supervised','--no-browser','--data-dir',d],
                                   stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace')
            hit=threading.Event();lines=[]
            def consume():
                for line in child.stdout:
                    lines.append(line)
                    if line.strip()==MARKER:hit.set()
            worker=threading.Thread(target=consume,daemon=True);worker.start()
            try:self.assertTrue(hit.wait(20),lines)
            finally:
                shutdown_child(child);worker.join(5);child.stdin.close();child.stdout.close()
            self.assertEqual(child.returncode,0,lines)
            self.assertTrue(any('Stopping' in x for x in lines) or any('OFFLINE DEMO' in x for x in lines),lines)


class ApplianceRecoveryTests(unittest.TestCase):
    def test_restore_invalid_config_without_discarding_bytes(self):
        from appliance import snapshot_config,restore_config
        with tempfile.TemporaryDirectory() as d:
            directory=Path(d)
            current=directory/'config.json'
            current.write_bytes(b'{ broken data')
            snapshot=snapshot_config(directory,{'valid':True})
            restore_config(directory,current,snapshot.name,lambda x:x)
            self.assertIn('"valid": true',current.read_text())
            backups=list((directory/'config-snapshots').glob('*.invalid'))
            self.assertEqual(len(backups),1)
            self.assertEqual(backups[0].read_bytes(),b'{ broken data')

    def test_dashboard_conflict_retries_independently(self):
        from appliance import DashboardSupervisor,DashboardHTTPServer
        from http.server import BaseHTTPRequestHandler
        import socket
        import http.client
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200);self.end_headers()
            def log_message(self,*args):pass
        stop=threading.Event()
        messages=[];ready=threading.Event()
        with socket.socket() as held:
            held.bind(('127.0.0.1',0));held.listen()
            address=held.getsockname()
            dash=DashboardSupervisor(address,Handler,None,stop,messages.append,ready.set,.1)
            dash.start()
            try:
                deadline=time.monotonic()+5
                while not messages and time.monotonic()<deadline:time.sleep(.02)
                self.assertTrue(any('RF reception continues' in x for x in messages))
            finally:held.close()
        try:
            self.assertTrue(ready.wait(5),messages)
            conn=http.client.HTTPConnection(*address,timeout=3)
            try:
                conn.request('GET','/');self.assertEqual(conn.getresponse().status,200)
            finally:conn.close()
        finally:stop.set();dash.close()

if __name__=='__main__':unittest.main()
