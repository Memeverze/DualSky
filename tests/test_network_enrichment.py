"""Network lookups use synthetic fixture aircraft only; never contact live APIs."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from network_enrichment import NetworkPositions, eligible, defaults, validate_providers, request, retry_delay, MAX_BODY
from enrichment import correlate

NOW=1798450000
IDS={'aa0001','aa0002'}
def response(ids, now, kind='adsb_icao'):
    return json.dumps({'now':now*1000,'ac':[dict(hex=i,type=kind,lat=50.1,lon=10.2,seen_pos=1,r='TEST',t='TEST',rssi=-1,messages=90000) for i in ids]}).encode()

class NetworkTest(unittest.TestCase):
    def test_settings(self):
        self.assertTrue(all(not r['enabled'] for r in validate_providers({}).values()))
        for bad in ({'alien':{}},{'adsbfi':{'enabled':1}},{'adsblol':{'daily_limit':7201}},{'airplanes':{'key':'secret'}},[]):
            with self.assertRaises(ValueError):validate_providers(bad)

    def test_filter_local_observations(self):
        tracks={'aa0001':{'seen':1,'messages':3,'range_nm':None},
                'aa0002':{'seen':1,'messages':5,'pos_ts':NOW-2,'range_nm':10},
                'aa0003':{'seen':1,'messages':1},
                'aa0004':{'seen':29,'messages':10},
                '~a00005':{'seen':1,'messages':50},
                'aa0006':{'seen':1,'messages':50}}
        rec=[{'state':'online','identity_verified':True,'http_age':2,'aircraft_data':tracks}]
        site={'latitude':50,'longitude':10}
        self.assertEqual(eligible(rec,{'aa0006':{'ts':NOW-3}},NOW,30,1,site),{'aa0001'})
        rec[0]['identity_verified']=False
        self.assertFalse(eligible(rec,{},NOW,30,1,site))

    def test_fallback_cache_and_provenance(self):
        calls=[];clock=[NOW]
        def fake(name,ids,key):
            calls.append((name,ids))
            if name=='adsbfi':return 200,None,response(['aa0001','aa0009'],clock[0])
            if name=='adsblol':return 200,None,response(ids,clock[0],'mlat')
            raise AssertionError('No unnecessary fallback')
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ',{},clear=True):
            settings=defaults()
            for row in settings.values():row['enabled']=True
            engine=NetworkPositions(d,fake,lambda:clock[0])
            out,report=engine.poll(IDS,settings,30)
            self.assertEqual(set(out),IDS)
            self.assertEqual(out['aa0001']['source'],'adsb.fi ADS-B')
            self.assertEqual(out['aa0002']['source'],'adsb.lol MLAT')
            self.assertNotIn('rssi',out['aa0001']);self.assertNotIn('messages',out['aa0001'])
            self.assertEqual(report['adsblol']['requests_today'],1)
            clock[0]+=10
            out,_=engine.poll(IDS,settings,30)
            self.assertEqual(len(calls),2);self.assertEqual(set(out),IDS)
            result=correlate({'hex':'aa0002','range_nm':None},None,out,{'latitude':50,'longitude':10},{},clock[0],30)
            self.assertEqual(result['correlated_sources'],['adsb.lol MLAT',None])
            self.assertGreater(result['correlated_ranges_nm'][0],0)
            settings['adsblol']['enabled']=False
            settings['airplanes']['enabled']=False
            out,_=engine.poll(IDS,settings,30)
            self.assertNotIn('aa0002',out)

    def test_airplanes_fallback_stale_and_unrequested(self):
        settings=defaults();settings['airplanes']['enabled']=True
        clock=[NOW];calls=[]
        def fake(name,ids,key):
            calls.append(name)
            return 200,None,response(['aa0001','aa0002'],clock[0])
        with tempfile.TemporaryDirectory() as d:
            engine=NetworkPositions(d,fake,lambda:clock[0])
            out,_=engine.poll({'aa0001'},settings,30)
            self.assertEqual(set(out),{'aa0001'})
            self.assertEqual(out['aa0001']['source'],'Airplanes.live ADS-B')
            clock[0]+=31
            out,_=engine.poll({'aa0001'},settings,30)
            self.assertFalse(out);self.assertEqual(calls,['airplanes'])

    def test_persistent_budget_retry_and_keyless_clamp(self):
        clock=[NOW];calls=[]
        def fake(name,ids,key):
            calls.append((name,key))
            return 429,'600',b''
        settings=defaults();settings['adsblol'].update(enabled=True,daily_limit=7200)
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ',{},clear=True):
            e=NetworkPositions(d,fake,lambda:clock[0])
            _,r=e.poll(IDS,settings,30)
            self.assertEqual(r['adsblol']['daily_limit'],500)
            self.assertEqual(r['adsblol']['requests_today'],1)
            self.assertEqual(r['adsblol']['retry_seconds'],600)
            clock[0]+=300
            e=NetworkPositions(d,fake,lambda:clock[0])
            _,r=e.poll(IDS,settings,30)
            self.assertEqual(len(calls),1)
            self.assertEqual(r['adsblol']['requests_today'],1)
            clock[0]+=301
            with patch.dict('os.environ',{'DUALSKY_ADSBLOL_API_KEY':'secret'}):
                _,r=e.poll(IDS,settings,30)
                self.assertEqual(calls[-1],('adsblol','secret'))
                self.assertEqual(r['adsblol']['daily_limit'],7200)
                self.assertNotIn('secret',json.dumps(r))
            self.assertNotIn('secret',(Path(d)/'network-provider-budget.json').read_text())
            clock[0]+=86400
            _,r=e.poll(IDS,settings,30)
            self.assertEqual(r['adsblol']['requests_today'],1)

    def test_corrupt_budget_and_disabled_never_network(self):
        with tempfile.TemporaryDirectory() as d:
            def fake(*_):raise AssertionError('Unexpected network call')
            e=NetworkPositions(d,fake,lambda:NOW)
            self.assertFalse(e.poll(IDS,defaults(),30)[0])
            (Path(d)/'network-provider-budget.json').write_text('{} garbage')
            e=NetworkPositions(d,fake,lambda:NOW)
            settings=defaults();settings['adsbfi']['enabled']=True
            _,r=e.poll(IDS,settings,30)
            self.assertIn('invalid',r['adsbfi']['status'])

    def test_fixed_origins_and_headers(self):
        with patch('network_enrichment.http.client.HTTPSConnection') as conn:
            for name,host,prefix in [('adsbfi','opendata.adsb.fi','/api/v2/icao/'),('adsblol','api.adsb.lol','/v2/hex/'),('airplanes','api.airplanes.live','/v2/hex/')]:
                response_mock=conn.return_value.getresponse.return_value.__enter__.return_value
                response_mock.status=200;response_mock.read.return_value=b'{}'
                request(name,['aa0001'],'test-token' if name!='adsbfi' else '')
                conn.assert_called_with(host,timeout=4)
                args,kwargs=conn.return_value.request.call_args
                self.assertEqual(args,('GET',prefix+'aa0001'))
                self.assertNotIn('test-token',args[1])
                if name!='adsbfi':self.assertEqual(kwargs['headers']['X-API-Key'],'test-token')
                else:self.assertNotIn('X-API-Key',kwargs['headers'])
                response_mock.status=302
                self.assertEqual(request(name,['aa0001'],'')[0],302)
            with self.assertRaises(ValueError):request('airplanes',['../bad'],'')
        self.assertEqual(retry_delay('120',NOW),120)
        self.assertEqual(retry_delay(None,NOW),900)

class ShadowAssistTest(unittest.TestCase):
    def test_complete_ap_evidence_and_unique_weak_bit(self):
        from cooperative import Cooperation, ap_address, modes_crc, AP_SYNDROMES
        address=0xaa0001
        prefix=bytes([4<<3,0x12,0x34,0x56])
        raw=prefix+(modes_crc(prefix)^address).to_bytes(3,'big')
        self.assertEqual(ap_address(raw),address)
        coop=Cooperation()
        coop.set_network_hints({'aa0001':{'ts':NOW-1}},30,wall=NOW,mono=100)
        candidate={'raw':raw,'stage':1,'corrected':0}
        coop.observe(0,candidate,now=101)
        self.assertEqual(coop.counts[0]['network_ap_matches'],1)
        # Flip one parity bit; native softbit magnitudes identify it weakly.
        damaged=bytearray(raw);damaged[-1]^=1;damaged=bytes(damaged)
        confidence=[(1 if damaged[i//8]&(128>>(i%8)) else -1)*(2 if i==55 else 80) for i in range(56)]
        candidate.update(raw=damaged,confidence=confidence)
        coop.observe(1,candidate,now=102)
        self.assertEqual(coop.counts[1]['network_one_bit_hypotheses'],1)
        # No learned native peer ICAOs, no corrected bytes, no recovered CRC frames.
        self.assertEqual(coop.cache,[{},{}])
        self.assertEqual(coop.peer_hints(0,now=103),[])
        self.assertEqual(coop.shadow_recovered,0)
        self.assertEqual(coop.soft_recovered,0)
        coop.observe(1,candidate,now=130)
        self.assertEqual(coop.counts[1]['network_one_bit_hypotheses'],1)
        coop.set_network_hints({},30,wall=NOW,mono=130)
        coop.observe(1,candidate,now=131)
        self.assertEqual(coop.counts[1]['network_one_bit_hypotheses'],1)

    def test_ambiguous_and_header_bits_not_treated_as_corrections(self):
        from cooperative import network_ap_hypothesis, AP_SYNDROMES
        raw=bytes([4<<3])+b'\x00'*6
        hints={0xabc123^AP_SYNDROMES[7][54]:200,0xabc123^AP_SYNDROMES[7][55]:200}
        c=[80]*56;c[54]=c[55]=1
        self.assertEqual(network_ap_hypothesis(raw,c,0xabc123,hints,100),'network_ambiguous_hypotheses')
        c=[80]*56;c[0]=1
        self.assertIsNone(network_ap_hypothesis(raw,c,0xabc123,hints,100))

if __name__=='__main__':unittest.main()
