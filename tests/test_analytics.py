import csv
import gzip
import json
import pathlib
import sys
import tempfile
import time
import unittest

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from capture import Capture, read_capture, Timing
from beast import Frame, Diversity
from analytics import forecast, PowerPolicy, DEFAULT_POWER, validate_settings
from enrichment import parse_positions, correlate, registry_load
from download_registry import convert

class CaptureTests(unittest.TestCase):
    def test_complete_frames_exact_timestamps_and_decisions(self):
        with tempfile.TemporaryDirectory() as directory:
            c=Capture(directory,{'max_gib':0,'reserve_gib':.1})
            c.start()
            frame=Frame(0x33,bytes([1,26,3,4,5,6,200])+b'\x1a'*14)
            utc=time.time_ns();mono=time.monotonic_ns()
            c.offer(1,frame,utc,mono,17)
            c.offer(1,frame,utc+10,mono+10,0,3)
            c.event({'type':'event','message':'test'})
            c.close()
            self.assertFalse(c.thread.is_alive())
            self.assertIsNone(c.error)
            files=list(pathlib.Path(directory).glob('*.dsc.gz'))
            self.assertEqual(len(files),1)
            self.assertEqual(list(read_capture(files[0])),[(utc,mono,17,1,0x33,0,frame.body),(utc+10,mono+10,0,1,0x33,3,frame.body)])
            with gzip.open(next(pathlib.Path(directory).glob('*.events.jsonl.gz')),'rt') as f:
                self.assertEqual(json.loads(f.readline())['message'],'test')
            self.assertEqual(c.info()['ingress_written'],[0,1])
            self.assertEqual(c.info()['output_written'],[0,1])
    def test_retention_deletes_only_old_capture_segments(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            old=root/f'{int(time.time())-90000}-x.dsc.gz'
            recent=root/f'{int(time.time())-100}-x.dsc.gz'
            unrelated=root/'test.txt'
            for f in (old,recent,unrelated):f.write_bytes(b'x')
            c=Capture(root,{'reserve_gib':.1})
            c.collect(time.time())
            self.assertFalse(old.exists())
            self.assertTrue(recent.exists())
            self.assertTrue(unrelated.exists())
    def test_arrival_delta_and_strongest_unchanged(self):
        timing=Timing()
        d=Diversity(45,on_match=timing.match)
        frame=Frame(0x33,b'\x00'*6+b'\x01'+bytes(14))
        strong=Frame(0x33,b'\x00'*6+b'\xff'+bytes(14))
        d.offer(1,frame,10.0)
        d.offer(0,strong,10.012)
        self.assertEqual(timing.info()['first'],[0,1,0])
        self.assertEqual(timing.info()['median_ms'],-12)
        self.assertEqual(d.flush(10.1),[(0,strong,True)])

class PredictionTests(unittest.TestCase):
    def row(self,ts,profile='full'):
        rx={'rate':8,'aircraft':1,'profile':profile,'state':'online','http_age':1,'p95_nm':100}
        return {'ts':ts,'rx':[dict(rx),dict(rx)],'only':[0,0],'union':1}
    def test_hourly_forecast_requires_coverage_and_excludes_reduced_power(self):
        now=time.time()
        rows=[]
        # Three dates at the same local hour with 20 minutes of samples.
        base=time.localtime(now-5*86400)
        hour=base.tm_hour
        for d in range(3):
            tm=list(time.localtime(now-(5-d)*86400));tm[4]=0;tm[5]=0
            start=time.mktime(tuple(tm))
            rows.extend(self.row(start+i*30) for i in range(42))
        rows.extend(self.row(now-6*86400+i*30,'standby') for i in range(50))
        result=forecast(rows,now)
        self.assertEqual(result[hour]['days'],3)
        self.assertEqual(result[hour]['rate_p90'],8)
        self.assertEqual(result[hour]['rx2_only_p90'],0)
    def test_power_wakes_on_traffic_and_rx1_failure_and_mlat(self):
        p=PowerPolicy()
        cfg={**DEFAULT_POWER,'mode':'standby','quiet_minutes':5}
        r={'desired':True,'identity_verified':True,'connected':True,'state':'online','http_age':1,'rate':5,'aircraft':1}
        snap={'receivers':[dict(r),dict(r)],'merge':{'mode':'union'},'comparison':{'only':[0,0]}}
        pred={'days':3,'rate_p90':10,'aircraft_p90':1,'rx2_only_p90':0}
        self.assertEqual(p.update(0,cfg,snap,None),'full')
        self.assertEqual(p.update(1,cfg,snap,pred),'full')
        self.assertEqual(p.update(302,cfg,snap,pred),'standby')
        self.assertEqual(p.update(303,cfg,snap,pred,rx2_clients=1),'full')
        p.profile='standby'
        snap['receivers'][0]['state']='retrying'
        self.assertEqual(p.update(304,cfg,snap,pred),'full')
        p.profile='eco'
        snap['receivers'][0]['state']='online'
        snap['receivers'][0]['rate']=100
        self.assertEqual(p.update(305,cfg,snap,pred),'full')
    def test_power_never_reduce_when_no_confidence_and_probe(self):
        p=PowerPolicy()
        cfg={**DEFAULT_POWER,'mode':'eco','quiet_minutes':5,'max_sleep_minutes':5}
        rx={'desired':True,'identity_verified':True,'connected':True,'state':'online','http_age':1,'rate':5,'aircraft':1}
        snap={'receivers':[dict(rx),dict(rx)],'merge':{'mode':'union'},'comparison':{'only':[0,0]}}
        pred={'days':2,'rate_p90':10,'aircraft_p90':1,'rx2_only_p90':0}
        self.assertEqual(p.update(1000,cfg,snap,pred),'full')
        pred['days']=3
        p.update(1001,cfg,snap,pred)
        self.assertEqual(p.update(1302,cfg,snap,pred),'eco')
        self.assertEqual(p.update(1603,cfg,snap,pred),'full')

class EnrichmentTests(unittest.TestCase):
    def test_correlated_range_not_local_range(self):
        now=time.time()
        obs={'hex':'abcdef','range_nm':None}
        other={'hex':'abcdef','range_nm':65,'lat':60.5,'lon':10.5,'pos_ts':now-1}
        site={'latitude':60,'longitude':10}
        result=correlate(obs,other,{},site,{},now,30)
        self.assertGreater(result['correlated_ranges_nm'][0],0)
        self.assertEqual(result['correlated_sources'],['RX2 ADS-B',None])
        self.assertIsNone(obs['range_nm'])
        other['pos_ts']=now-50
        self.assertEqual(correlate(obs,other,{},site,{},now,30)['correlated_ranges_nm'],[None,None])
    def test_external_mlat_age_and_valid_icao(self):
        now=time.time()
        doc={'now':now,'aircraft':[{'hex':'abcdef','lat':60,'lon':10,'seen_pos':2,'mlat':['lat','lon']},{'hex':'~123456','lat':60,'lon':10,'seen_pos':1}]}
        result=parse_positions(doc,30,now)
        self.assertEqual(list(result),['abcdef'])
        self.assertEqual(result['abcdef']['source'],'Feeder MLAT')
        with self.assertRaises(ValueError):parse_positions(doc,30,now+40)
    def test_registry_supplies_metadata_not_positions(self):
        with tempfile.TemporaryDirectory() as d:
            f=pathlib.Path(d)/'registry.csv'
            f.write_text('icao,registration,type,operator\nABCDEF,LN-TEST,B738,Test\n')
            data=registry_load(f)
            self.assertEqual(data['abcdef']['registration'],'LN-TEST')
            result=correlate({'hex':'abcdef','range_nm':None},None,{}, {'latitude':60,'longitude':10},data,time.time(),30)
            self.assertEqual(result['correlated_ranges_nm'],[None,None])

    def test_downloaded_registry_schema(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d)
            archive=root/'aircraft.csv.gz'
            with gzip.open(archive,'wt') as f:
                f.write('abcdef;LN-TEST;B738;0000;Boeing 737;2018;Operator;\n')
                f.write('invalid;X;Y;\n')
            path=root/'registry.csv'
            self.assertEqual(convert(archive,path),1)
            self.assertEqual(registry_load(path)['abcdef'],{'registration':'LN-TEST','type':'B738','operator':'Operator'})

if __name__=='__main__':unittest.main()
