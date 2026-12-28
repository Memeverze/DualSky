import copy
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from spatial import SpatialStore,build_sample,history_sample,read_snapshot,site_key,validate_spatial,STEP
from flight_recorder import FlightRecorder,telemetry,validate_recorder
from cooperative import Cooperation,modes_crc
from viewer_privacy import public_state,public_history
from admin_auth import Auth,RateLimited,validate_trusted_networks

NOW=1798480000
SITE={'latitude':50,'longitude':10}
IDS=[{'serial':'test-one'},{'serial':'test-two'}]
def position(icao='aa0001',**kw):
    return {'hex':icao,'lat':50.3,'lon':10.2,'seen':1,'messages':10,'range_nm':20,'pos_ts':NOW-1,'altitude':12000,'rssi':-16,**kw}

def rec(tracks,**kw):
    return {'state':'online','identity_verified':True,'http_age':1,'profile':'full','noise':-30,'aircraft_data':tracks,**kw}

class SpatialTest(unittest.TestCase):
    def test_union_anchors_provenance_and_reference(self):
        rx=[rec({'aa0001':position(),'aa0002':position('aa0002',lat=None,lon=None,range_nm=None,pos_ts=None),'aa0009':position('aa0009',messages=1)}),
            rec({'aa0001':position(lat=None,lon=None,range_nm=None,pos_ts=None),'~a00002':position()})]
        external={'aa0002':{'lat':50.5,'lon':10.4,'ts':NOW-1,'source':'adsb.fi MLAT'},
                  'aa0003':{'lat':50.6,'lon':10.1,'ts':NOW-1,'source':'Feeder position','altitude':32000},
                  'aa0004':{'lat':50.7,'lon':10.1,'ts':NOW-45,'source':'Feeder MLAT'}}
        sample=build_sample(SITE,IDS,rx,external,NOW)
        self.assertEqual((sample['observed'],sample['mapped'],sample['reference']),(2,2,1))
        local=next(v for k,v in sample['cells'].items() if k[0]=='local')
        self.assertEqual(local[:7],[1,1,1,1,1,0,0])
        mlat=next(v for k,v in sample['cells'].items() if k[0]=='adsbfi_mlat')
        self.assertEqual(mlat[:7],[1,1,0,0,0,0,0])
        with tempfile.TemporaryDirectory() as d:
            s=SpatialStore(d);self.assertTrue(s.record(sample,NOW));self.assertFalse(s.record(sample,NOW))
            s=SpatialStore(d);report=s.report(sample['epoch'],24,now=NOW)
            self.assertEqual(report['samples'],1);self.assertEqual(report['rx_available'],[1,1])
            self.assertEqual(sum(x['union'] for x in report['rows']),2)
            self.assertEqual(sum(x['reference_live'] for x in report['rows']),1)
            filtered=s.report(sample['epoch'],24,source='network',now=NOW)
            self.assertEqual(sum(x['union'] for x in filtered['rows']),1)
            self.assertEqual(sum(x['reference_live'] for x in filtered['rows']),0)
            self.assertFalse(s.report(site_key({'latitude':51,'longitude':10},IDS),now=NOW)['rows'])
            self.assertNotIn(b'aa0001',Path(d,'spatial.sqlite3').read_bytes())

    def test_stale_receiver_freshness_and_disabled_location(self):
        rx=[rec({'aa0001':position()},http_age=11),rec({'aa0002':position('aa0002',seen=29)},http_age=2)]
        sample=build_sample(SITE,IDS,rx,{},NOW)
        self.assertEqual(sample['observed'],0);self.assertEqual(sample['available'],[0,1])
        self.assertIsNone(build_sample({'latitude':None,'longitude':None},IDS,rx,{},NOW))
        with self.assertRaises(ValueError):validate_spatial({'spatial':{'days':90}})
        with self.assertRaises(ValueError):validate_recorder({'flight_recorder':{'enabled':1}})

    def test_historical_import_idempotence_retention_and_filters(self):
        doc={'now':NOW-3600,'aircraft':[{'hex':'aa0001','seen_pos':1,'lat':50.4,'lon':10.3,'alt_baro':32000}]}
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'history_001.json.gz'
            with gzip.open(path,'wb') as f:f.write(json.dumps(doc).encode())
            h=history_sample(SITE,IDS,read_snapshot(path),now=NOW)
            s=SpatialStore(d);self.assertTrue(s.record(h,NOW));self.assertFalse(s.record(h,NOW))
            rep=s.report(h['epoch'],24,4,'reference_history',now=NOW)
            self.assertEqual(rep['samples'],0);self.assertEqual(rep['history_samples'],1)
            self.assertEqual(sum(r['reference_history'] for r in rep['rows']),1)
            self.assertEqual(sum(r['union'] for r in rep['rows']),0)
            self.assertFalse(s.report(h['epoch'],24,2,'reference_history',now=NOW)['rows'])
            current=build_sample(SITE,IDS,[rec({}),rec({})],{},NOW+16*86400)
            self.assertTrue(s.record(current,NOW+16*86400))
            self.assertEqual(s.report(h['epoch'],24,now=NOW+16*86400)['history_samples'],0)
            self.assertFalse(s.record(h,NOW+16*86400))

def snap(ts,rx_state='online',restarts=0,overload=0):
    return {'ts':ts,'site':{'latitude':99,'name':'CANARY_SITE'},'config':{'password':'CANARY_PASSWORD'},'aircraft':[{'hex':'CANARY_ICAO'}],
            'receivers':[{'state':rx_state,'profile':'full','rate':10,'restarts':restarts,'identity':{'serial':'CANARY_SERIAL'}},{'state':'online','rate':20,'profile':'full','restarts':0}],
            'comparison':{'union':4,'shared':1},'merge':{'overload':overload,'rate':30},'outputs':[{'clients':[{'ip':'CANARY_IP'}],'frames':12}],
            'mlat':{'selected':0,'clock_jumps':0},'capture':{'dropped':0,'events_dropped':0,'io_failures':0}}

class RecorderTest(unittest.TestCase):
    def test_incident_pre_post_persistence_and_privacy(self):
        with tempfile.TemporaryDirectory() as d:
            r=FlightRecorder(d);r.start()
            r.observe(snap(NOW),100)
            r.observe(snap(NOW+5,'retrying',1),105)
            self.assertTrue(r.report()['active'])
            r.observe(snap(NOW+10,'online',1),110)
            r.observe(snap(NOW+125,'online',1),225)
            r.close()
            report=r.report();self.assertEqual(len(report['incidents']),1)
            doc=r.read(report['incidents'][0]['id'])
            self.assertTrue(doc['complete']);self.assertEqual(doc['samples'][0]['ts'],NOW)
            self.assertEqual(doc['samples'][-1]['ts'],NOW+125)
            self.assertNotIn('CANARY',json.dumps(doc))
            self.assertIn('RX1 restarts increased',doc['triggers'])
            with self.assertRaises(ValueError):r.read('../history')
    def test_disable_stops_new_windows(self):
        with tempfile.TemporaryDirectory() as d:
            r=FlightRecorder(d,False);r.observe(snap(NOW),100);r.observe(snap(NOW+5,'retrying',1),105)
            self.assertIsNone(r.report()['active'])
            with self.assertRaises(ValueError):r.manual()

class EvidenceTest(unittest.TestCase):
    def test_weak_bit_exact_peer_payload_and_inconclusive(self):
        target=0xaa0001;prefix=bytes([4<<3,0x12,0x34,0x56])
        raw=prefix+(modes_crc(prefix)^target).to_bytes(3,'big')
        bad=bytearray(raw);bad[-1]^=1;bad=bytes(bad)
        confidence=[(1 if bad[i//8]&(128>>(i%8)) else -1)*(2 if i==55 else 80) for i in range(56)]
        c=Cooperation();c.set_network_hints({'aa0001':{'ts':NOW-1}},30,wall=NOW,mono=100)
        candidate={'raw':bad,'stage':1,'corrected':0,'confidence':confidence}
        c.observe(0,candidate,101);c.observe(0,candidate,101.01)
        self.assertEqual(c.counts[0]['network_one_bit_evaluated'],1)
        c.observe(1,{'raw':raw,'stage':2,'corrected':1},101.02)
        self.assertEqual(c.counts[0]['network_clean_corroborated'],0)
        c.observe(1,{'raw':raw,'stage':2,'corrected':0},101.03)
        self.assertEqual(c.counts[0]['network_one_bit_clean_corroborated'],1)
        c.observe(0,candidate,102)
        c.shadow_evidence.expire(102.2)
        self.assertEqual(c.counts[0]['network_one_bit_unmatched_expired'],1)
        self.assertEqual(c.cache,[{},{}]);self.assertEqual(c.soft_recovered,0)
        c.observe(0,candidate,103);c.reset_receiver(1)
        self.assertEqual(c.counts[0]['network_one_bit_interrupted'],1)

class PrivacyTest(unittest.TestCase):
    def test_nested_canaries_not_exposed(self):
        original=snap(NOW);original['receivers'][0]['rate']='CANARY_RATE';original['comparison']['only']=[1,2]
        result=public_state(original,'TEST',14)
        self.assertNotIn('CANARY',json.dumps(result));self.assertEqual(result['aircraft'],[]);self.assertEqual(result['outputs'],[])
        self.assertIsNone(result['receivers'][0]['rate'])
        self.assertNotIn('CANARY',json.dumps(public_history([{'ts':NOW,'rx':[{'signal':'CANARY_SIGNAL','other':{'a':'CANARY'}}]}])))
    def test_guest_cannot_evict_admin(self):
        with tempfile.TemporaryDirectory() as d:
            a=Auth(d);a.recover('aBc1');a.set_guest(True)
            admin=a.login('admin','aBc1','admin',False)
            for i in range(32):a.guest_login('guest'+str(i),False)
            self.assertEqual(sum(v['guest'] for v in a.sessions.values()),24)
            self.assertIsNotNone(a.session('dualsky_session='+admin,False))
            a.set_guest(False);self.assertEqual(len(a.sessions),1)
            for value in (['8.8.8.0/24'],['10.0.0.1/24'],['0.0.0.0/0'],[1]):
                with self.assertRaises(ValueError):validate_trusted_networks(value)

if __name__=='__main__':unittest.main()
