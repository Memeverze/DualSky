import copy
import time
import unittest
from feeder import endpoint, poll, compare, validate_feeder
from rf_lab import grouped, report, gain_plan, label_frame
from cooperative import candidate_parse, recover_soft, Cooperation
from beast import Frame

GOOD=bytes.fromhex('8D40621D58C382D690C8AC2863A7')
def damaged(bit):
    b=bytearray(GOOD);b[bit//8]^=128>>(bit%8);return bytes(b)
def confidence(raw,weak):
    return [(5 if i in weak else 100)*(1 if raw[i//8]&(128>>(i%8)) else -1) for i in range(112)]
class FeederTest(unittest.TestCase):
    def test_endpoint(self):
        self.assertEqual(endpoint('http://10.0.0.43:8080/tar1090/'),('10.0.0.43',8080,'/tar1090'))
        for bad in ('https://10.0.0.43','http://8.8.8.8','http://localhost','http://user:pass@10.0.0.43','http://10.0.0.43/../test','http://10.0.0.43?a=b','http://10.0.0.43/#x','http://169.254.169.254'):
            with self.assertRaises(ValueError):endpoint(bad)
    def test_poll(self):
        now=1700000000
        def fetch(url,name):
            if name=='receiver':return {'version':'readsb'}
            if name=='stats':raise OSError('not available')
            return {'now':now-3,'aircraft':[{'hex':'abcdef','seen':2,'lat':60.2,'lon':11.2,'seen_pos':2,'mlat':['lat','lon']},{'hex':'abcdef','seen':3},{'hex':'123456','seen':61},{'hex':'~888888','seen':1}]}
        d=poll('http://10.0.0.43',fetch,now)
        self.assertEqual((d['state'],d['aircraft'],d['mlat_positions']),('partial',1,1))
        s=compare(d,{'enabled':True,'interval_seconds':30},['abcdef','aa00bb'],now)
        self.assertEqual((s['shared'],s['local_only'],s['feeder_only']),(1,1,0))
        self.assertNotIn('hexes',s)
        self.assertEqual(compare(d,{'enabled':True,'interval_seconds':30},[],now+200)['state'],'stale')
        self.assertEqual(compare(d,{'enabled':False},[],now),{'state':'disabled'})
    def test_malformed(self):
        d=poll('http://10.0.0.43',lambda u,n:{'now':5,'aircraft':'bad'},5)
        self.assertEqual(d['state'],'unreachable')
        self.assertIsNone(d['aircraft'])

class LabTest(unittest.TestCase):
    def test_groups(self):
        data=[{'receivers':[True,True],'bearing':359,'range_nm':50,'altitude':10000,'delta_db':2.5},{'receivers':[False,True]}]
        g=grouped(data)
        self.assertEqual(g['bearing'][0]['shared'],1)
        self.assertEqual(g['bearing'][-1]['only'],[0,1])
        self.assertEqual(g['range'][2]['median_delta_db'],2.5)
        self.assertEqual(g['altitude'][1]['shared'],1)
    def test_frame(self):self.assertEqual(label_frame(Frame(0x33,bytes(7)+GOOD)), 'DF17')
    def test_report(self):
        now=1700000000
        def row(t,rate,noise=-35,profile='full'):
            r={'state':'online','profile':profile,'http_age':1,'rate':rate,'noise':noise}
            return {'ts':t,'union':6,'rx':[r,{**r,'rate':40}]}
        rows=[row(now-d*86400+i*30,40) for d in (4,3,2) for i in range(20)]
        rows.extend(row(now-900+i*30,4,-24) for i in range(20))
        rows.append(row(now-5,500,profile='eco'))
        result=report(rows,now)
        self.assertEqual(result['periods'][0]['samples'],20)
        self.assertTrue(any(a['kind']=='relative frame share' and a['receiver']==0 for a in result['alerts']))
        self.assertTrue(any(a['kind']=='noise rise' for a in result['alerts']))
    def test_gain_plan(self):
        snap={'mlat':{'selected':0},'receivers':[{}, {'state':'online','profile':'full'}],
              'cooperative':{'decoders':[{}, {'available':True,'status':{'gain_db':49.6},'gain_steps_db':[48,49.6]}]}}
        self.assertEqual(gain_plan(snap)['trial_db'],48)
        self.assertEqual(gain_plan(snap)['receiver'],1)

class SoftTest(unittest.TestCase):
    def test_soft_recovery(self):
        a,b=damaged(43),damaged(67)
        ca,cb=confidence(a,{43}),confidence(b,{67})
        self.assertEqual(recover_soft(a,b,ca,cb),GOOD)
        self.assertIsNone(recover_soft(a,b,confidence(a,set()),confidence(b,set())))
    def test_parser(self):
        a=damaged(43);c=confidence(a,{43});encoded=bytes(v%256 for v in c).hex()
        fields=['1','1234','112','0','-1','4','-1',a.hex(),encoded]
        self.assertEqual(candidate_parse(fields)['confidence'],c)
        self.assertNotIn('confidence',candidate_parse(fields[:-1]))
        with self.assertRaises(ValueError):candidate_parse(fields[:-1]+['00'*112])
    def test_shadow_only(self):
        c=Cooperation()
        c.observe(0,{'raw':GOOD,'stage':2,'corrected':0},now=100)
        a,b=damaged(43),damaged(67)
        c.observe(0,{'raw':a,'stage':0,'confidence':confidence(a,{43})},now=100.01)
        c.observe(1,{'raw':b,'stage':0,'confidence':confidence(b,{67})},now=100.02)
        self.assertEqual(c.soft_recovered,1)
        self.assertEqual(c.shadow_recovered,1)

if __name__=='__main__':unittest.main()
