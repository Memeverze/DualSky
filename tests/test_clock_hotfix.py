import pathlib,socket,sys,threading,time,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from beast import Fanout,Frame,BeastParser,BEAST_HEARTBEAT
from mlat_router import MlatRouter,ClockMonitor,CLOCK_HZ,CLOCK_MODULUS

def frame(seconds):
    ticks=int(seconds*CLOCK_HZ)%CLOCK_MODULUS
    return Frame(0x33,ticks.to_bytes(6,'big')+b'\x64'+bytes(14))

class FakeFanout:
    def __init__(self):
        self.disconnects=0;self.frames=[];self.heartbeats=0
    def disconnect_clients(self):self.disconnects+=1
    def publish(self,f):self.frames.append(f)
    def publish_heartbeat(self):self.heartbeats+=1

class ClockHotfixTests(unittest.TestCase):
    def test_delayed_frame_is_quarantined_not_clock_reset(self):
        f=FakeFanout();r=MlatRouter(f)
        r.select(0,1,'test',0)
        a,b=frame(200),frame(201)
        self.assertTrue(r.offer(0,1,a,3))
        self.assertFalse(r.offer(0,1,frame(190),3.2))
        self.assertTrue(r.offer(0,1,b,4))
        self.assertEqual(f.frames,[a,b])
        self.assertEqual(f.disconnects,1)
        h=r.info()['clock_health'][0]
        self.assertEqual(h['confirmed_resets'],0)
        self.assertEqual(h['quarantined_frames'],1)
        self.assertEqual(h['max_backward_seconds'],10)

    def test_isolated_large_backward_frame_remains_quarantined(self):
        f=FakeFanout();r=MlatRouter(f);r.select(0,1,'test',0)
        self.assertTrue(r.offer(0,1,frame(300),3))
        self.assertFalse(r.offer(0,1,frame(10),3.2))
        self.assertTrue(r.offer(0,1,frame(301),4))
        self.assertEqual(f.disconnects,1)
        self.assertEqual(r.info()['clock_health'][0]['large_backward_events'],1)

    def test_sustained_reset_disconnects_before_new_frames(self):
        f=FakeFanout();r=MlatRouter(f);r.select(0,1,'test',0)
        old=frame(500);self.assertTrue(r.offer(0,1,old,3))
        for t in (0,.4,.8,1.2):
            self.assertFalse(r.offer(0,1,frame(10+t),4+t))
        self.assertEqual(f.frames,[old])
        self.assertEqual(f.disconnects,2)
        self.assertEqual(r.info()['clock_jumps'],1)
        self.assertFalse(r.offer(0,1,frame(12),6))
        new=frame(14)
        self.assertTrue(r.offer(0,1,new,8))
        self.assertEqual(f.frames,[old,new])

    def test_small_genuine_reset_is_detected_even_if_clock_catches_up(self):
        f=FakeFanout();r=MlatRouter(f);r.select(0,1,'test',0)
        r.offer(0,1,frame(100),3)
        for t in (0,.4,.8,1.2):
            self.assertFalse(r.offer(0,1,frame(98.5+t),3.1+t))
        self.assertEqual(r.info()['clock_jumps'],1)

    def test_unselected_clock_observed_without_disrupting_active(self):
        f=FakeFanout();r=MlatRouter(f);r.select(0,1,'test',0)
        r.offer(1,1,frame(500),3)
        for t in (0,.4,.8,1.2):r.offer(1,1,frame(10+t),4+t)
        self.assertEqual(f.disconnects,1)
        self.assertEqual(r.info()['clock_health'][1]['confirmed_resets'],1)
        self.assertEqual(r.info()['clock_jumps'],0)

    def test_wraparound_and_new_connection_epoch(self):
        f=FakeFanout();r=MlatRouter(f);r.select(0,1,'test',0)
        a=Frame(0x33,(CLOCK_MODULUS-10).to_bytes(6,'big')+b'\x64'+bytes(14))
        b=Frame(0x33,(100).to_bytes(6,'big')+b'\x64'+bytes(14))
        self.assertTrue(r.offer(0,1,a,3))
        self.assertTrue(r.offer(0,1,b,4))
        r.select(0,2,'new epoch',5)
        self.assertFalse(r.offer(0,1,a,8))
        self.assertTrue(r.offer(0,2,frame(2),8))
        self.assertEqual(r.info()['clock_jumps'],0)

    def test_heartbeat_idle_only_and_disabled_without_elected_source(self):
        f=FakeFanout();r=MlatRouter(f)
        self.assertFalse(r.heartbeat(100))
        r.select(0,1,'test',100)
        self.assertFalse(r.heartbeat(129))
        self.assertTrue(r.heartbeat(130));self.assertEqual(f.heartbeats,1)
        self.assertFalse(r.heartbeat(131))
        self.assertTrue(r.offer(0,1,frame(99),140))
        self.assertFalse(r.heartbeat(169))
        self.assertTrue(r.heartbeat(170))
        r.invalidate(0,1,'lost')
        self.assertFalse(r.heartbeat(250))
        self.assertEqual(len(f.frames),1)

    def test_actual_fanout_heartbeat_bytes_not_counted_as_rf(self):
        temp=socket.socket();temp.bind(('127.0.0.1',0))
        port=temp.getsockname()[1];temp.close()
        stop=threading.Event();f=Fanout('test','127.0.0.1',port,stop);f.start()
        try:
            with socket.create_connection(('127.0.0.1',port),timeout=2) as client:
                client.settimeout(2)
                until=time.monotonic()+2
                while not f.info()['clients'] and time.monotonic()<until:time.sleep(.01)
                self.assertEqual(len(f.info()['clients']),1)
                f.publish_heartbeat()
                data=b''
                while len(data)<11:data+=client.recv(11-len(data))
                self.assertEqual(data,BEAST_HEARTBEAT)
                self.assertEqual(BeastParser().feed(data),[Frame(0x31,bytes(9))])
                self.assertEqual(f.info()['frames'],0)
                self.assertEqual(f.info()['heartbeats'],1)
        finally:
            stop.set();f.close()

    def test_offline_audit_outputs_only_timestamp_statistics(self):
        import gzip,tempfile
        from capture import MAGIC,HEADER
        from audit_clock import audit
        with tempfile.TemporaryDirectory() as d:
            f=pathlib.Path(d)/'1700000000-test-1.dsc.gz'
            with gzip.open(f,'wb') as stream:
                stream.write(MAGIC)
                for i,(t,clock) in enumerate([(3,200),(3.2,190),(4,201)]):
                    b=frame(clock)
                    stream.write(HEADER.pack(1700000000000000000+i,int(t*1e9),1,0,b.kind,0)+b.body)
            a=audit(d)
            self.assertEqual(a['receivers'][0]['old_guard_detections'],1)
            self.assertEqual(a['receivers'][0]['new_clock_monitor']['quarantined_frames'],1)
            self.assertEqual(a['receivers'][0]['new_clock_monitor']['confirmed_resets'],0)
