"""Exercise real supervisor subprocess/log gating with synthetic decoders."""
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import dualsky

V3={'vendor':'Realtek','product':'RTL2838UHIDIR','serial':'00000001'}
V4={'vendor':'RTLSDRBlog','product':'Blog V4','serial':'00000001'}

def devices(order):
    return [{'index':i,'identity':ident,'bindable':True,'ambiguous':False} for i,ident in enumerate(order)]

def wait_for(test, timeout=12):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if test():return True
        time.sleep(.03)
    return False

class ReconnectTest(unittest.TestCase):
    def make_app(self,root):
        cfg=json.loads((ROOT/'config.json').read_text())
        cfg['receivers'][0]['device_identity']=V3
        cfg['receivers'][1]['device_identity']=V4
        return dualsky.App(cfg,root/'config.json')

    def start_threads(self,app,roles):
        threads=[threading.Thread(target=app.receivers[i].supervise,daemon=True) for i in roles]
        threads.append(threading.Thread(target=app.discovery_loop,daemon=True))
        for th in threads:th.start()
        return threads

    def stop_threads(self,app,threads):
        app.stop.set()
        for r in app.receivers:r.wake.set()
        for th in threads:th.join(timeout=8)
        if app.job:app.job.close()
        self.assertTrue(all(not th.is_alive() for th in threads),'Thread did not shut down')
        self.assertFalse(any(r.identity_verified for r in app.receivers))

    def test_supervisor_reidentifies_after_index_swap(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(dualsky,'ROOT',pathlib.Path(directory)):
            root=pathlib.Path(directory)
            mock=root/'fake_decoder.py'
            mock.write_text("""import sys,time
idx=sys.argv[1]
print('Found Rafael Micro R820T tuner',flush=True)
if idx=='0':
    time.sleep(.65)
    print('Warning: lost the connection to the RTLSDR device.',flush=True)
time.sleep(20)
""")
            app=self.make_app(root)
            r=app.receivers[0]
            app.receivers[1].desired=False
            requests=[]; scans=[]
            def command(*args,device_index=None,**kwargs):
                requests.append(device_index)
                return [sys.executable,'-u',str(mock),str(device_index)]
            def discover(_):
                self.assertFalse(app.radios_active(),'Discovery opened busy SDRs')
                scans.append(1)
                return devices([V3,V4] if len(scans)==1 else [V4,V3])
            with patch.object(dualsky,'discover',side_effect=discover), patch.object(dualsky,'decoder_command',side_effect=command), patch.object(dualsky,'decoder_json',return_value={'version':'test'}), patch.object(dualsky,'usb_topology_snapshot',return_value=None):
                threads=self.start_threads(app,[0])
                try:
                    self.assertTrue(wait_for(lambda:r.identity_verified and r.device_index==0),'First identity never verified')
                    self.assertTrue(wait_for(lambda:r.identity_verified and r.device_index==1),'Receiver failed to re-identify after USB reorder')
                    self.assertEqual(requests,[0,1])
                    self.assertEqual(app.cfg['receivers'][0]['device_identity'],V3)
                    self.assertIn('R820T',r.identity_proof)
                finally:self.stop_threads(app,threads)

    def test_both_tuner_only_logs_and_coordinated_rescan(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(dualsky,'ROOT',pathlib.Path(directory)):
            root=pathlib.Path(directory)
            mock=root/'fake_decoder.py'
            mock.write_text("""import sys,time
if sys.argv[1]=='0':
    print('Found Rafael Micro R820T tuner',flush=True)
else:
    print('Found Rafael Micro R828D tuner',flush=True)
    print('RTL-SDR Blog V4 Detected',flush=True)
time.sleep(60)
""")
            app=self.make_app(root)
            scans=[]; requests=[]
            def discover(_):
                self.assertFalse(app.radios_active(),'Discovery opened busy SDRs')
                scans.append(1)
                return devices([V4,V3] if len(scans)==1 else [V3,V4])
            def command(cfg,role,*args,device_index=None,**kwargs):
                if len(requests)==1:
                    self.assertTrue(app.receivers[requests[0][0]].identity_verified,'Second SDR started before first ready')
                requests.append((role,device_index))
                return [sys.executable,'-u',str(mock),str(role)]
            with patch.object(dualsky,'discover',side_effect=discover), patch.object(dualsky,'decoder_command',side_effect=command), patch.object(dualsky,'decoder_json',return_value={'version':'test'}), patch.object(dualsky,'usb_topology_snapshot',return_value=None):
                threads=self.start_threads(app,[0,1])
                try:
                    self.assertTrue(wait_for(lambda:all(r.identity_verified for r in app.receivers)),'Tuner-only startup did not complete')
                    self.assertEqual([r.device_index for r in app.receivers],[1,0])
                    self.assertEqual(len(scans),1)
                    self.assertEqual(app.scan_devices(force=True),devices([V4,V3]))
                    self.assertEqual(len(scans),1,'Forced scan must use cache while live')
                    self.assertTrue(app.request_rescan('test USB index change'))
                    self.assertTrue(wait_for(lambda:not app.rescan_pending and all(r.identity_verified for r in app.receivers) and [r.device_index for r in app.receivers]==[0,1]),'Rescan did not restore correct roles')
                    self.assertEqual(len(scans),2)
                    self.assertEqual(len(requests),4)
                finally:self.stop_threads(app,threads)

if __name__=='__main__':unittest.main()
