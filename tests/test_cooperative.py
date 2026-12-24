import copy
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
from cooperative import Cooperation, DecoderLink, DEFAULT, modes_crc, explicit_icao, recover_pair, candidate_parse
from capture import Capture, read_capture
from beast import Frame
import dualsky

GOOD=bytes.fromhex('8D40621D58C382D690C8AC2863A7')
def corrupt(bit):
    p=bytearray(GOOD);p[bit//8]^=1<<(7-bit%8);return bytes(p)
def candidate(raw,stage=0,corrected=-1):
    return dict(raw=raw,stage=stage,corrected=corrected,bits=len(raw)*8,seq=1,ticks=100,metric=-2,phase=4)
def wait(pred,seconds=5):
    limit=time.monotonic()+seconds
    while time.monotonic()<limit:
        if pred():return True
        time.sleep(.02)
    return False

class CooperativeTests(unittest.TestCase):
    def test_crc_recovery_hypothesis_and_exclusion(self):
        self.assertEqual(modes_crc(GOOD),0)
        self.assertEqual(explicit_icao(GOOD),0x40621d)
        a,b=corrupt(35),corrupt(49)
        self.assertEqual(recover_pair(a,b),GOOD)
        self.assertIsNone(recover_pair(a,GOOD))
        c=Cooperation()
        c.observe(0,candidate(GOOD,2,0),10)
        c.observe(0,candidate(a),11)
        c.observe(1,candidate(b),11.02)
        self.assertEqual(c.info()['shadow_recovered'],1)
        c.observe(0,candidate(a),12)
        c.observe(1,candidate(b),12.2)
        self.assertEqual(c.info()['shadow_recovered'],1)
    def test_unknown_address_cannot_prime_cache(self):
        c=Cooperation()
        c.observe(0,candidate(GOOD,2,1))
        self.assertEqual(c.info()['verified_cache'],[0,0])
        c.observe(0,candidate(GOOD,2,0))
        self.assertEqual(c.info()['verified_cache'],[1,0])
        c.reset_receiver(0)
        self.assertEqual(c.info()['verified_cache'],[0,0])
    def test_handoff_hold_and_missing_primary(self):
        c=Cooperation();cfg=copy.copy(DEFAULT);cfg.update(owner_hold_s=5,owner_margin=5)
        a={'seen':0,'messages':1,'lat':1,'seen_pos':0}
        b={'seen':4,'messages':1}
        x=c.update([{'a':a},{'a':b}],[{},{}],cfg,10)
        self.assertEqual(x['a']['primary'],0)
        x=c.update([{'a':b},{'a':a}],[{},{}],cfg,12)
        self.assertEqual(x['a']['primary'],0)
        x=c.update([{'a':b},{'a':a}],[{},{}],cfg,18)
        self.assertEqual(x['a']['primary'],1)
        self.assertEqual(c.info()['handoffs'],1)
        x=c.update([{'a':a},{}],[{},{}],cfg,19)
        self.assertEqual(x['a']['primary'],0)
    def test_packet_length_and_invalid(self):
        c=candidate_parse(['1','0000000000000123','56','0','-2','4','-1','00112233445566'])
        self.assertEqual(c['bits'],56);self.assertEqual(c['ticks'],291)
        with self.assertRaises(ValueError):candidate_parse(['1','00','112','0','-2','4','-1','00112233445566'])
    def test_loopback_protocol_and_auth(self):
        records=[];cfg=copy.copy(DEFAULT);cfg['experimental_tuning']=True
        link=DecoderLink(0,cfg,lambda i,c:records.append((i,c)))
        s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.bind(('127.0.0.1',0));s.settimeout(2)
        try:
            target=('127.0.0.1',link.socket.getsockname()[1])
            def send(m,token=link.secret):s.sendto(f'DS1 {token} {m}'.encode(),target)
            send('S 496 1 300 1 0 0 0 0 0',token='bad');time.sleep(.05)
            self.assertFalse(link.info()['available'])
            send('S 496 1 300 1 0 0 0 0 0')
            self.assertTrue(wait(lambda:link.info()['available']))
            send('G 402 439 496')
            send('C 1 0000000000000001 112 0 -2 4 -1 '+GOOD.hex())
            self.assertTrue(wait(lambda:len(records)==1))
            self.assertEqual(link.info()['gain_steps_db'],[40.2,43.9,49.6])
            result=[]
            t=threading.Thread(target=lambda:result.append(link.request('gain',439)));t.start()
            data,_=s.recvfrom(512);f=data.decode().split()
            self.assertEqual(f[-2:],['gain','439'])
            send(f'A {f[3]} gain 0 439');t.join(3)
            self.assertEqual(result,[{'rc':0,'actual':439,'op':'gain'}])
        finally:s.close();link.close()
    def test_live_tune_refuses_elected_and_experimental_disabled(self):
        cfg=json.loads((ROOT/'config.json').read_text())
        with tempfile.TemporaryDirectory() as d:
            app=dualsky.App(cfg, pathlib.Path(d)/'config.json', data_dir=d)
            try:
                with self.assertRaisesRegex(ValueError,'disabled'):app.live_tune({'receiver':0,'op':'gain','value':49.6})
                app.cfg['cooperative']['experimental_tuning']=True
                with self.assertRaisesRegex(ValueError,'non-elected'):app.live_tune({'receiver':0,'op':'gain','value':49.6})
            finally:app.shutdown()

class CaptureRecoveryTests(unittest.TestCase):
    def test_writer_recovers_after_path_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d)/'capture';root.write_text('not a directory')
            cap=Capture(root,{'max_gib':0,'reserve_gib':0})
            f=Frame(0x33,bytes(7)+GOOD)
            cap.start()
            try:
                cap.offer(0,f,time.time_ns(),time.monotonic_ns(),1)
                self.assertTrue(wait(lambda:cap.info()['io_failures']>=1))
                self.assertTrue(cap.info()['running'])
                root.unlink();root.mkdir()
                time.sleep(2.2)
                cap.offer(0,f,time.time_ns(),time.monotonic_ns(),1)
                self.assertTrue(wait(lambda:cap.info()['recoveries']>=1))
                cap.close()
                self.assertGreaterEqual(cap.info()['dropped'],1)
                files=list(root.glob('*.dsc.gz'))
                self.assertEqual(sum(len(list(read_capture(p))) for p in files),1)
                import gzip
                events=[json.loads(line) for p in root.glob('*.events.jsonl.gz') for line in gzip.open(p,'rt')]
                self.assertTrue(any(x.get('type')=='capture_gap' for x in events))
            finally:cap.close()

if __name__=='__main__':unittest.main()
