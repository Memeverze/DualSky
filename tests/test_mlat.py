import json
import pathlib
import socket
import sys
import tempfile
import threading
import time
import unittest

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from beast import Frame,Fanout,BeastParser
from mlat_router import ModeSQuality,Selector,MlatRouter,DEFAULT_MLAT
from analytics import DualPowerPolicy,DEFAULT_POWER
from generate_mlat_compose import make_compose

def wait_for(f,seconds=2):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if f():return True
        time.sleep(.025)
    return False

def frame(signal=100,timestamp=100,payload=bytes(14)):
    return Frame(0x33,timestamp.to_bytes(6,'big')+bytes([signal])+payload)

class MLATTests(unittest.TestCase):
    def test_matched_signal_and_mode_s_only(self):
        q=ModeSQuality()
        q.reset_epoch(0,1,100);q.reset_epoch(1,1,100)
        q.observe(0,frame(50),110,1)
        q.observe(1,frame(100),110.005,1)
        q.observe(1,Frame(0x31,bytes(9)),110.02,1)
        self.assertEqual(q.info(111,120)['pairs'],1)
        self.assertAlmostEqual(q.info(111,120)['median_delta_db'],6.02,places=2)
        self.assertEqual(q.info(111,120)['win_fraction'],[0,1])
        q.reset_epoch(1,2,112)
        q.observe(1,frame(250),113,1)
        self.assertEqual(q.info(114,120)['pairs'],0)
        self.assertEqual(q.info(114,120)['mode_s_rate'],[0,0])
    def test_candidate_must_sustain_and_pass_cooldown(self):
        s=Selector()
        cfg={**DEFAULT_MLAT,'hold_seconds':300,'cooldown_seconds':600}
        quality={'pairs':100,'median_delta_db':3,'win_fraction':[.2,.8],'mode_s_rate':[100,110],
                 'observation_seconds':120,'last_mode_s_age':[1,1]}
        self.assertEqual(s.decide(0,cfg,[True,True],quality,None),0)
        self.assertEqual(s.decide(100,cfg,[True,True],quality,0),0)
        self.assertEqual(s.decide(401,cfg,[True,True],quality,0),0) # cooldown
        weak={**quality,'median_delta_db':.5}
        self.assertEqual(s.decide(500,cfg,[True,True],weak,0),0)
        self.assertEqual(s.decide(600,cfg,[True,True],quality,0),0) # fresh hold
        self.assertEqual(s.decide(899,cfg,[True,True],quality,0),0)
        self.assertEqual(s.decide(900,cfg,[True,True],quality,0),1)
        self.assertEqual(s.decide(901,cfg,[True,False],quality,1),0) # failure
    def test_rate_viability_and_pin(self):
        s=Selector()
        q={'pairs':1200,'median_delta_db':10,'win_fraction':[.1,.9],'mode_s_rate':[100,10],
           'observation_seconds':120,'last_mode_s_age':[1,1]}
        self.assertEqual(s.decide(1000,DEFAULT_MLAT,[True,True],q,0),0)
        self.assertIsNone(s.candidate)
        self.assertIsNone(s.decide(1001,{**DEFAULT_MLAT,'mode':'rx2'},[True,False],q,0))
    def test_clock_boundary_disconnect_and_no_timestamp_rewrite(self):
        temp=socket.socket();temp.bind(('127.0.0.1',0));port=temp.getsockname()[1];temp.close()
        stop=threading.Event();fan=Fanout('test mlat','127.0.0.1',port,stop);fan.start()
        r=MlatRouter(fan)
        clients=[]
        try:
            now=time.monotonic()
            r.select(0,1,'test',now-3)
            old=socket.create_connection(('127.0.0.1',port),timeout=2);clients.append(old)
            old.settimeout(2)
            self.assertTrue(wait_for(lambda:len(fan.info()['clients'])==1))
            a=frame(100,1)
            b=frame(200,100000)
            self.assertFalse(r.offer(1,1,b,now))
            self.assertTrue(r.offer(0,1,a,now))
            self.assertEqual(BeastParser().feed(old.recv(4096)),[a])
            r.select(1,1,'switch',now)
            self.assertEqual(old.recv(4096),b'')
            new=socket.create_connection(('127.0.0.1',port),timeout=2);clients.append(new)
            new.settimeout(2);self.assertTrue(wait_for(lambda:len(fan.info()['clients'])==1))
            self.assertFalse(r.offer(1,1,b,now+1))
            self.assertFalse(r.offer(0,1,a,now+3))
            self.assertFalse(r.offer(1,2,b,now+3))
            self.assertTrue(r.offer(1,1,b,now+3))
            self.assertEqual(BeastParser().feed(new.recv(4096)),[b])
            self.assertTrue(r.invalidate(1,1,'lost'))
            self.assertEqual(new.recv(4096),b'')
        finally:
            stop.set();fan.close()
            for c in clients:c.close()

class PowerTests(unittest.TestCase):
    def snapshot(self):
        r={'desired':True,'identity_verified':True,'connected':True,'state':'online','http_age':1,'rate':10,'aircraft':1}
        return {'receivers':[dict(r),dict(r)],'merge':{'mode':'union'},'comparison':{'union':1,'only':[0,0]}}
    def test_aggressive_both_eco_then_elected_survivor(self):
        p=DualPowerPolicy();cfg={**DEFAULT_POWER,'mode':'aggressive','quiet_minutes':1}
        s=self.snapshot()
        self.assertEqual(p.update(1,cfg,s,None,[False,False],1),('full','full'))
        self.assertEqual(p.update(62,cfg,s,None,[False,False],1),('eco','eco'))
        self.assertEqual(p.update(123,cfg,s,None,[False,False],1),('standby','eco'))
        s['receivers'][1]['rate']=cfg['max_rate']+1
        self.assertEqual(p.update(124,cfg,s,None,[False,False],1),('full','full'))
    def test_regular_mode_needs_forecast_and_client_protection(self):
        p=DualPowerPolicy();cfg={**DEFAULT_POWER,'mode':'eco','quiet_minutes':1}
        s=self.snapshot()
        self.assertEqual(p.update(1,cfg,s,None,[False,False],0),('full','full'))
        pred={'days':4,'rate_p90':10,'aircraft_p90':1,'rx2_only_p90':0}
        p.update(2,cfg,s,pred,[True,False],0)
        self.assertEqual(p.update(63,cfg,s,pred,[True,False],0),('full','eco'))
        self.assertEqual(p.update(64,cfg,s,pred,[True,True],0),('full','full'))

class IntegrationGeneratorTest(unittest.TestCase):
    def test_no_duplicate_adsb_feed_and_original_identity(self):
        d={'FEEDER_LAT':['60.0'],'FEEDER_LONG':['11.0'],'FEEDER_ALT_M':['123'],
           'MLAT_SITE_NAME_SANITIZED':['station-demo'],
           'FEEDER_ULTRAFEEDER_CONFIG':['adsb,example.net,30004,beast_out;mlat,example.net,31090,uuid=12345678-1234-1234-1234-123456789abc']}
        doc,n=make_compose(d,'10.0.0.45',30035,30005,'127.0.0.1',1091)
        self.assertEqual(n,1)
        config=doc['services']['dualsky-mlat']['environment']['ULTRAFEEDER_CONFIG']
        self.assertEqual(config.split(';')[0],'adsb,10.0.0.45,30005,beast_in')
        self.assertIn('uuid=12345678-1234-1234-1234-123456789abc,input_connect=10.0.0.45:30035',config)
        self.assertNotIn('beast_out',config)
        with self.assertRaises(ValueError):make_compose(d,'10.0.0.45',30005,30005,'127.0.0.1',1091)

if __name__=='__main__':unittest.main()

class StagedManagerTest(unittest.TestCase):
    def test_starts_one_profile_change_at_a_time(self):
        import dualsky
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d, patch.object(dualsky,'ROOT',pathlib.Path(d)):
            cfg=json.loads((ROOT/'config.json').read_text())
            app=dualsky.App(cfg,pathlib.Path(d)/'config.json')
            for r in app.receivers:
                r.identity_verified=True;r.connected=True;r.connections=1
            now=time.monotonic()
            app.mlat_router.select(0,1,'test',now-3)
            row={'desired':True,'identity_verified':True,'connected':True,'state':'online','http_age':1,'rate':10,'aircraft':1}
            snap={'ts':time.time(),'receivers':[dict(row),dict(row)],'merge':{'mode':'union'},'comparison':{'only':[0,0],'union':1},'outputs':[{'clients':[]} for _ in range(4)]}
            with patch.object(app.power_policy,'update',return_value=('eco','eco')):
                app.update_power(snap,now)
                self.assertEqual([r.profile for r in app.receivers],['full','eco'])
                self.assertTrue(app.receivers[0].identity_verified)
                snap['receivers'][1]['identity_verified']=False
                snap['receivers'][1]['state']='verifying'
                app.update_power(snap,now+1)
                self.assertEqual([r.profile for r in app.receivers],['full','eco'])
                snap['receivers'][1]=dict(row)
                app.receivers[1].identity_verified=True
                app.update_power(snap,now+2)
                self.assertEqual([r.profile for r in app.receivers],['eco','eco'])
                self.assertTrue(app.receivers[1].identity_verified)
            if app.job:app.job.close()
