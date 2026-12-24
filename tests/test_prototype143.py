import base64
import copy
import gzip
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
import zipfile

from adsbim_addon import API, PROJECT, checked_release, fetch_blob, make_kit
from analytics import forecast_guard, DEFAULT_POWER
from beast import Frame
from capture import MAGIC, HEADER
from cooperative import Cooperation, modes_crc, ap_address
from diversity_lab import Conditional
from experiments import GainTrial
from prometheus import exposition
from replay_lab import analyze

GOOD=bytes.fromhex('8D40621D58C382D690C8AC2863A7')
class AddonTest(unittest.TestCase):
    def release(self):
        return {'tag_name':'v2.9.0','draft':False,'prerelease':False,'published_at':'2026-12-01T00:00:00Z',
                'assets':[{'name':'vm.ova.xz','size':50,'browser_download_url':PROJECT+'/releases/download/v2.9.0/vm.ova.xz','digest':'sha256:'+'f'*64},
                          {'name':'bad.sh','size':1,'browser_download_url':'https://example.invalid/bad.sh'}]}
    def test_official_only(self):
        d=checked_release(self.release());self.assertEqual(len(d['assets']),1)
        self.assertEqual(d['assets'][0]['sha256'],'f'*64)
        for patch in ({'tag_name':'a;sudo','draft':False},{'prerelease':True},{'draft':True},{'tag_name':'../../evil'}):
            with self.assertRaises(ValueError):checked_release({**self.release(),**patch})
    def test_kit_exact_script(self):
        raw=b'#!/bin/bash\nprintf "official"\n'
        def fetch(path):
            self.assertTrue(path.startswith(API+'/contents/'))
            self.assertTrue(path.endswith('?ref=v2.9.0'))
            data=raw if 'app-install.sh' in path else b'upstream license'
            return {'type':'file','encoding':'base64','content':base64.b64encode(data).decode(),'size':len(data),
                    'sha':hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()}
        with zipfile.ZipFile(io.BytesIO(make_kit(checked_release(self.release()),fetch))) as z:
            self.assertEqual(z.read('app-install.sh'),raw)
            self.assertIn(b'sudo bash ./app-install.sh -t v2.9.0',z.read('README.txt'))
            self.assertIn(hashlib.sha256(raw).hexdigest().encode(),z.read('SHA256SUMS.txt'))
            self.assertNotIn(b'10.0.0.43',z.read('README.txt'))
    def test_blob_mismatch(self):
        with self.assertRaises(ValueError):fetch_blob('src/tools/app-install.sh','v2.9',lambda x:{'type':'file','encoding':'base64','content':'YQ==','size':1,'sha':'bad'})
        with self.assertRaises(ValueError):fetch_blob('../overreach','v2.9',lambda x:None)

def trial_snapshot():
    return {'demo':False,'merge':{'mode':'union'},'mlat':{'selected':0,'settling':False},
            'config':{'cooperative':{'experimental_tuning':True}},
            'receivers':[dict(state='online',profile='full',identity_verified=True,desired=True,connected=True,http_age=1,connections=2,frames=1000,gain=49.6) for _ in range(2)],
            'cooperative':{'tuning_exclusion_s':[0,0],'decoders':[dict(available=True,status={'tuning_allowed':True,'gain_db':49.6},gain_steps_db=[48,49.6]) for _ in range(2)]},
            'comparison':{'union':8}}
class TrialTest(unittest.TestCase):
    def test_complete_and_measure(self):
        s=trial_snapshot();t=GainTrial();t.start(s,2,0)
        cmds=[]
        for now in range(0,600,5):
            s['receivers'][0]['frames']+=50
            s['receivers'][1]['frames']+=60 if t.phase=='trial' else 50
            cmd=t.step(s,now)
            if cmd:
                kind,i,gain=cmd;cmds.append(kind);self.assertEqual(i,1)
                s['cooperative']['decoders'][i]['status']['gain_db']=gain
                t.ack(kind,{'rc':0,'actual':round(gain*10)},now)
            if not t.active:break
        self.assertEqual(cmds,['test','restore']);self.assertEqual(t.phase,'complete')
        self.assertTrue(t.last_result['restored']);self.assertAlmostEqual(t.last_result['median_relative_change_percent'],20)
        self.assertEqual(s['receivers'][1]['gain'],49.6)
    def test_requires_exact_gain(self):
        s=trial_snapshot();s['receivers'][1]['gain']=42
        with self.assertRaises(ValueError):GainTrial().start(s,2,0)
    def test_abort_before_change(self):
        s=trial_snapshot();t=GainTrial();t.start(s,2,0);t.cancel()
        self.assertIsNone(t.step(s,1));self.assertEqual(t.phase,'cancelled');self.assertTrue(t.restored)
    def test_uncertain_ack_requests_rollback(self):
        s=trial_snapshot();t=GainTrial();t.start(s,2,0)
        for i in range(0,121,5):
            for r in s['receivers']:r['frames']+=50
            cmd=t.step(s,i)
        self.assertEqual(cmd[0],'test');t.ack('test',None,121)
        self.assertEqual(t.step(s,122),('restore',1,49.6))
        t.ack('restore',{'rc':0,'actual':496},122);t.step(s,143)
        self.assertTrue(t.restored);self.assertEqual(t.phase,'cancelled')
    def test_clock_change_no_tune_elected(self):
        s=trial_snapshot();t=GainTrial();t.start(s,2,0)
        t.changed=True;s['cooperative']['decoders'][1]['status']['gain_db']=48;s['mlat']['selected']=1
        self.assertIsNone(t.step(s,1));self.assertEqual(t.phase,'rollback_wait')
        cmd=t.step(s,32);self.assertEqual(cmd[0],'restart');self.assertFalse(t.last_result['restored'])
    def test_reference_drift_excluded(self):
        from experiments import summarize
        r=summarize([[(1,1)]*5,[(1,1.2)]*5,[(1,1.5)]*5]);self.assertIsNone(r['median_relative_change_percent'])

class ReceptionTest(unittest.TestCase):
    def test_native_parity(self):
        addr=0x40621d;head=bytes.fromhex('200013a7')
        raw=head+(modes_crc(head)^addr).to_bytes(3,'big')
        self.assertEqual(ap_address(raw),addr)
        c=Cooperation()
        c.observe(0,{'raw':GOOD,'stage':2,'corrected':0},100)
        self.assertEqual(c.peer_hints(1,105),[(addr,115)])
        self.assertEqual(c.peer_hints(1,221),[])
        c.observe(1,{'raw':raw,'stage':1,'corrected':-1},105)
        self.assertEqual(c.info()['candidates'][1]['peer_cache_candidates'],1)
    def test_conditional_min_evidence(self):
        c=Conditional();c.reset((45,0,1,1));f=Frame(0x33,bytes(7)+GOOD)
        for tick in range(7):
            for _ in range(15):c.offer(0,f,True,tick*5)
            for _ in range(5):c.offer(1,f,False,tick*5)
        row=c.info(32)['rows'][0];self.assertTrue(row['eligible'])
        self.assertEqual(row['conditional_detection_ratio'],[.75,1.])
        c.reset((45,1,1,1));self.assertEqual(c.info(32)['rows'],[])
    def test_replay_sealed_no_output(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'sample.dsc.gz';f=Frame(0x33,bytes(7)+GOOD)
            with gzip.open(p,'wb') as w:
                w.write(MAGIC)
                for rx,ts,flags in ((0,1000000000,0),(1,1020000000,0),(0,1030000000,1)):
                    w.write(HEADER.pack(ts,ts,1,rx,f.kind,flags)+f.body)
            doc=analyze([p],[5,45])
            self.assertEqual(doc['ingress_records'],2)
            self.assertEqual([r['matched'] for r in doc['results']],[0,1])
            self.assertEqual(doc['skipped_output_or_non_modes'],1)
    def test_prewake_aggressive_known_busy(self):
        ts=time.mktime((2026,12,24,12,55,0,0,0,-1))
        rows=[{'hour':i,'days':4,'rate_p90':10,'aircraft_p90':1} for i in range(24)]
        rows[13]['rx2_rate_p90']=200
        cfg={**DEFAULT_POWER,'mode':'aggressive'}
        self.assertTrue(forecast_guard(rows,ts-10,ts,cfg)[1])
        self.assertFalse(forecast_guard(rows,ts-1000,ts,cfg)[1])

class PrometheusTest(unittest.TestCase):
    def test_types_no_secrets(self):
        s=trial_snapshot();s.update(version='test',uptime=10,outputs=[{'clients':[{'ip':'10.0.0.43'}],'frames':42}],secret='hidden')
        s['receivers'][0].update(signal=-20,accepted_clean=8,formats={'DF17':70,'bad"label':8})
        body=exposition(s)
        self.assertIn('# TYPE dualsky_receiver_received_frames_total counter',body)
        self.assertIn('# TYPE dualsky_receiver_decoder_window_accepted_clean gauge',body)
        self.assertIn('dualsky_mlat_source 1',body)
        self.assertIn('dualsky_output_clients{stream="combined"} 1',body)
        self.assertNotIn('10.0.0.43',body);self.assertNotIn('hidden',body);self.assertNotIn('bad"label',body)
        lines=body.splitlines();samples=[x.split(' ')[0] for x in lines if not x.startswith('#')]
        self.assertEqual(len(samples),len(set(samples)))

if __name__=='__main__':unittest.main()
