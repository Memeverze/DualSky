import datetime
import pathlib
import sys
import time
import unittest

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from beast import Frame
from mlat_router import ModeSQuality, Selector, DEFAULT_MLAT, validate_mlat
from mlat_composite import CompositeQuality, NetworkEvidence
from mlat_feedback_bridge import eligible_hosts, parse_logs, validate_feedback, SCHEMA

def frame(sig,t=123):
    return Frame(0x33,t.to_bytes(6,'big')+bytes([sig])+bytes(14))

def r(i):
    return {'connections':1,'profile':'full','identity_verified':True,'connected':True,'state':'online','http_age':1,
            'gain':49.6,'ppm':0,'restarts':0,'noise':[-30.7,-35.8][i],'accepted_clean':[3060,3118][i],
            'accepted_repaired':[221,118][i],'uptime':600,'samples_dropped':0,'samples_processed':144000000,
            'positions':4,'p95_nm':[77.1,79.4][i]}

def q():
    return {'pairs':120,'snr_pairs':120,'median_delta_db':-4.1,'median_snr_delta_db':1.0,
            'win_fraction':[.9,.1],'snr_win_fraction':[.3,.7],'mode_s_rate':[23,26],
            'observation_seconds':120,'last_mode_s_age':[1,1]}
def snap(at=100):
    return {'ts':at,'receivers':[r(0),r(1)],'comparison':{'only':[0,0],'union':4},
            'config':{'site':{},'receivers':[{},{}]},'mlat':{'selected':0,'epoch':1,'last_change':0}}

class CompositeTests(unittest.TestCase):
    def test_matched_snr_can_favor_weaker_amplitude(self):
        x=ModeSQuality();x.reset_epoch(0,1,90);x.reset_epoch(1,1,90)
        x.update_noise([r(0),r(1)],100)
        x.observe(0,frame(160),101,1);x.observe(1,frame(100),101.01,1)
        v=x.info(102,120)
        self.assertLess(v['median_delta_db'],0)
        self.assertGreater(v['median_snr_delta_db'],0)
        self.assertEqual(v['snr_pairs'],1)
        x.observe(0,frame(160),130,1);x.observe(1,frame(100),130.01,1)
        self.assertEqual(x.info(131,120)['snr_pairs'],1)
        x.reset_epoch(1,2,132)
        self.assertEqual(x.info(133,120)['snr_pairs'],0)

    def test_score_uses_clean_and_snr_and_rate_not_raw_amplitude(self):
        model=CompositeQuality()
        for t in range(100,131,5):
            score=model.update(snap(t),q(),DEFAULT_MLAT,t)
        self.assertTrue(score['ready'])
        self.assertEqual(score['preferred'],1)
        self.assertGreater(score['delta'],8)
        self.assertGreater(score['components']['matched_snr'],0)
        self.assertGreater(score['components']['clean_fraction'],0)
        self.assertEqual(score['components']['coverage'],0)
        self.assertIsNone(score['components']['network'])
        self.assertAlmostEqual(sum(score['scores']),100)

    def test_missing_stale_eco_or_clock_change_require_fresh_comparison(self):
        model=CompositeQuality()
        for t in range(100,131,5):score=model.update(snap(t),q(),DEFAULT_MLAT,t)
        self.assertTrue(score['ready'])
        for key,value in [('profile','eco'),('http_age',15),('connections',2)]:
            s=snap(135);s['receivers'][0][key]=value
            self.assertFalse(model.update(s,q(),DEFAULT_MLAT,135)['ready'])
        model=CompositeQuality()
        for t in range(100,131,5):score=model.update(snap(t),{**q(),'snr_pairs':0},DEFAULT_MLAT,t)
        self.assertFalse(score['ready'])

    def test_shadow_legacy_composite_hold_cooldown_and_failover(self):
        cfg={**DEFAULT_MLAT,'strategy':'shadow'}
        score={'ready':True,'delta':20}
        selector=Selector()
        self.assertEqual(selector.decide(0,cfg,[True,True],q(),None,score),0)
        self.assertEqual(selector.decide(700,cfg,[True,True],q(),0,score),0)
        self.assertIsNone(selector.candidate)
        cfg['strategy']='composite'
        self.assertEqual(selector.decide(701,cfg,[True,True],q(),0,score),0)
        self.assertEqual(selector.candidate,1)
        self.assertEqual(selector.decide(1000,cfg,[True,True],q(),0,score),0)
        self.assertEqual(selector.decide(1001,cfg,[True,True],q(),0,score),1)
        self.assertEqual(selector.decide(1002,cfg,[True,False],q(),1,score),0)
        self.assertEqual(selector.decide(1100,cfg,[True,True],q(),0,{'ready':False,'delta':90}),0)
        self.assertIsNone(selector.candidate)
        self.assertEqual(selector.decide(1101,cfg,[True,True],{**q(),'mode_s_rate':[30,2]},0,score),0)
        self.assertIsNone(selector.candidate)

    def test_config_validation(self):
        with self.assertRaises(ValueError):validate_mlat({'mlat':{'feedback_url':'http://name:password@host/a'}})
        with self.assertRaises(ValueError):validate_mlat({'mlat':{'score_margin':0}})
        self.assertEqual(validate_mlat({'mlat':{}})['mlat']['strategy'],'shadow')

class FeedbackTests(unittest.TestCase):
    def test_parse_filters_only_explicit_selected_input_and_hides_raw_logs(self):
        env={'ULTRAFEEDER_CONFIG':'mlat,a.example,31090,uuid=SECRET,input_connect=10.0.0.45:30035;mlat,b.example,31090,input_connect=10.0.0.45:30005;mlat,c.example,31090,input_connect=10.0.0.45:30035;mlat,c.example,31090,input_connect=10.0.0.45:30005'}
        hosts=eligible_hosts(env,'10.0.0.45:30035')
        self.assertEqual(hosts,{'a.example'})
        at=10000
        def line(t,h,msg):
            return datetime.datetime.fromtimestamp(t,datetime.timezone.utc).isoformat().replace('+00:00','Z')+' [2026-12-22 19:41:00.000][mlat-client]['+h+'] '+msg
        logs='\n'.join([line(at,'a.example','starting: --uuid SECRET'),
                        line(at+1,'a.example','Receiver: connected    16.5 msg/s received        9.2 msg/s processed (55%)'),
                        line(at+1,'a.example','Results:  20.8 positions/minute'),
                        line(at+12,'a.example','peer_count:   9 outlier_percent: 0.1 bad_sync_timeout:   0'),
                        line(at+12,'b.example','peer_count:   9 outlier_percent: 0.1 bad_sync_timeout:   0')])
        doc=validate_feedback(parse_logs(logs,hosts,at+30,900),at+30)
        self.assertNotIn('SECRET',str(doc))
        self.assertEqual(doc['networks'][0]['peer_count'],9)
        self.assertEqual(doc['networks'][0]['positions_per_minute'],20.8)
        self.assertEqual(len(doc['networks']),1)
        self.assertEqual(parse_logs(logs+'\n'+line(at+15,'a.example','Lost connection to 10.0.0.45:30035'),hosts,at+30,900)['networks'],[])

    def test_network_learning_requires_both_clock_epochs_and_full_window(self):
        n=NetworkEvidence()
        def doc(at,peers,out,rate=20):
            return {'generated_at':at,'stats_window_seconds':900,'networks':[
                {'host':h,'at':at,'peer_count':peers,'outlier_percent':out,
                'bad_sync_timeout':0,'positions_per_minute':5,'message_rate':rate} for h in ('a.example','b.example')]}
        receivers=[r(0),r(1)]
        route={'selected':0,'epoch':1,'last_change':0}
        self.assertFalse(n.update(doc(850,10,3),route,receivers,850,'same',10800)['ready'])
        self.assertEqual(len(n.samples[0]),0)
        self.assertFalse(n.update(doc(1000,10,3),route,receivers,1000,'same',10800)['ready'])
        route={'selected':1,'epoch':1,'last_change':1100}
        self.assertFalse(n.update(doc(1500,15,.1),route,receivers,1500,'same',10800)['ready'])
        a=n.update(doc(2100,15,.1),route,receivers,2100,'same',10800)
        self.assertTrue(a['ready']);self.assertGreater(a['delta'],0);self.assertLessEqual(a['delta'],10)
        self.assertFalse(n.update(doc(2100,15,.1),route,receivers,2100,'changed gain',10800)['ready'])

    def test_network_incomparable_rate_or_stale_data_neutral(self):
        n=NetworkEvidence()
        def doc(at,rate):
            return {'generated_at':at,'stats_window_seconds':900,'networks':[{'host':h,'at':at,'peer_count':12,'outlier_percent':.1,'bad_sync_timeout':0,'positions_per_minute':1,'message_rate':rate} for h in ('a.example','b.example')]}
        for i,at,rate in [(0,1000,30),(1,2200,5)]:
            result=n.update(doc(at,rate),{'selected':i,'epoch':1,'last_change':at-1000},[r(0),r(1)],at,'same',10800)
        self.assertFalse(result['ready'])
        self.assertFalse(n.update(None,{},[r(0),r(1)],20000,'same',10800)['ready'])
        with self.assertRaises(ValueError):validate_feedback({'schema':SCHEMA,'generated_at':1,'stats_window_seconds':900,'networks':[]},200)

if __name__=='__main__':unittest.main()
