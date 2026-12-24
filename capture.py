"""Bounded asynchronous rolling capture. All exposed Beast frames, not raw RF IQ."""
import collections
import gzip
import json
import os
import queue
import shutil
import struct
import threading
import time
import uuid
from pathlib import Path

from beast import LENGTHS

MAGIC=b'DSKYCAP2\n'
# UTC nanoseconds, host monotonic nanoseconds, connection epoch, receiver, kind, flags.
HEADER=struct.Struct('<QQIBBB')
SEGMENT_SECONDS=300
HOURS=24

class Capture:
    def __init__(self,directory,settings,enabled=True):
        self.directory=Path(directory)
        self.settings=settings
        self.enabled=enabled
        self.queue=queue.Queue(65536)
        self.stop=threading.Event()
        self.thread=None
        self.lock=threading.Lock()
        self.run_id=uuid.uuid4().hex[:12]
        self.written=0
        self.dropped=0
        self.error=None
        self.bytes_on_disk=0
        self.oldest=None
        self.latest=None
        self.disk_free=None
        self.expired=0
        self.evicted=0
        self.events_dropped=0
        self.events_written=0
        self.partial_segments=0
        self.io_failures=0
        self.recoveries=0
        self.unsealed_records=0
        self.last_io_error=None
        self.gap_started=None
        self.ingress_written=[0,0]
        self.output_written=[0,0]
        self.current=None
        self.active_paths=set()

    def start(self):
        if not self.enabled or self.thread:return
        self.thread=threading.Thread(target=self.run,daemon=True,name='capture-writer')
        self.thread.start()

    def offer(self,receiver,frame,utc_ns,mono_ns,epoch=0,flags=0):
        if not self.enabled or not self.thread:return
        if not self.thread.is_alive():
            with self.lock:self.dropped+=1
            return
        # Chunk timestamps are taken immediately after recv, before parsing.
        record=HEADER.pack(utc_ns,mono_ns,epoch,receiver,frame.kind,flags)+frame.body
        try:self.queue.put_nowait(('frame',utc_ns,record))
        except queue.Full:
            with self.lock:self.dropped+=1

    def event(self,data):
        if not self.enabled or not self.thread:return
        try:self.queue.put_nowait(('event',time.time_ns(),data))
        except queue.Full:
            with self.lock:self.events_dropped+=1

    def collect(self,now,current_start=None):
        # Filenames encode the start of a five-minute UTC segment. Unclean
        # exits leave .partial files; retain them and report them as incomplete.
        records=[]
        for file in self.directory.glob('*'):
            if not (file.name.endswith(('.dsc.gz','.events.jsonl.gz','.partial'))):continue
            try:stamp=int(file.name.split('-')[0])
            except ValueError:continue
            try:
                if file in self.active_paths:continue
                if stamp+SEGMENT_SECONDS<now-HOURS*3600:
                    file.unlink();self.expired+=1;continue
                records.append((stamp,file,file.stat().st_size))
            except OSError:continue
        records.sort(key=lambda r:r[0])
        total=sum(r[2] for r in records)
        cap=int(self.settings.get('max_gib',0)*1024**3)
        reserve=int(self.settings.get('reserve_gib',1)*1024**3)
        free=shutil.disk_usage(self.directory).free
        # Do not silently claim all 24h if capacity is insufficient.
        while records and ((cap and total>cap) or free<reserve):
            stamp,f,size=records.pop(0)
            try:
                f.unlink();total-=size;free+=size;self.evicted+=1
            except OSError:pass
        active_size=0
        for f in self.active_paths:
            try:active_size+=f.stat().st_size
            except OSError:pass
        with self.lock:
            self.bytes_on_disk=total+active_size
            self.oldest=min([r[0] for r in records]+([current_start] if current_start is not None else []),default=None)
            self.partial_segments=sum(f.name.endswith('.partial') for _,f,_ in records)
            self.disk_free=free
        return free>=reserve

    def run(self):
        current_bin=current_events=None
        paths=[]
        start=None
        next_cleanup=0
        next_retry=0
        enough=False
        segment_written=0
        gap_frames=gap_events=0
        def abandon():
            # Keep incomplete segments as .partial; close both handles even if
            # one raises. Never replace a path after failed sealing.
            nonlocal current_bin,current_events,paths,start,segment_written
            for f in (current_bin,current_events):
                if f is not None:
                    try:f.close()
                    except (OSError,ValueError):pass
            with self.lock:self.unsealed_records+=segment_written
            segment_written=0
            current_bin=current_events=None
            paths=[];start=None;self.current=None;self.active_paths=set()
        def seal():
            nonlocal current_bin,current_events,paths,start,segment_written
            # Retain .partial on failure. Do not retry an already-successful
            # rename or accidentally overwrite another segment.
            if current_bin is not None:current_bin.close()
            if current_events is not None:current_events.close()
            current_bin=current_events=None
            for partial,final in paths:os.replace(partial,final)
            paths=[];start=None;segment_written=0
            self.current=None;self.active_paths=set()
        def rotate(stamp):
            nonlocal start,current_bin,current_events,paths
            seal()
            self.directory.mkdir(parents=True,exist_ok=True)
            base=f'{stamp}-{self.run_id}-{time.time_ns()}'
            bp=self.directory/(base+'.dsc.gz.partial')
            ep=self.directory/(base+'.events.jsonl.gz.partial')
            paths=[(bp,bp.with_suffix('')),(ep,ep.with_suffix(''))]
            self.current=bp;self.active_paths={bp,ep}
            current_bin=gzip.open(bp,'wb',compresslevel=1)
            current_bin.write(MAGIC)
            current_events=gzip.open(ep,'wt',encoding='utf-8',compresslevel=1)
            start=stamp
        def loss(kind):
            nonlocal gap_frames,gap_events
            if kind is None:return
            with self.lock:
                if kind=='frame':self.dropped+=1;gap_frames+=1
                else:self.events_dropped+=1;gap_events+=1
                if self.gap_started is None:self.gap_started=time.time()
        def fail(exc):
            nonlocal next_retry,enough,next_cleanup
            abandon()
            with self.lock:
                self.io_failures+=1
                self.last_io_error=str(exc)
                self.error=f'Capture retrying after filesystem error: {exc}'
                if self.gap_started is None:self.gap_started=time.time()
            next_retry=time.monotonic()+2
            next_cleanup=0;enough=False
        try:
            while not self.stop.is_set() or not self.queue.empty():
                kind=None
                try:
                    try:kind,utc_ns,data=self.queue.get(timeout=.15)
                    except queue.Empty:pass
                    if time.monotonic()<next_retry:
                        loss(kind)
                        continue
                    now=time.time()
                    if now>=next_cleanup:
                        self.directory.mkdir(parents=True,exist_ok=True)
                        if start is not None and int(now//SEGMENT_SECONDS)*SEGMENT_SECONDS!=start and self.queue.empty() and kind is None:
                            seal()
                        enough=self.collect(now,start)
                        next_cleanup=now+15
                    if not enough:
                        with self.lock:self.error='Capture paused: insufficient disk space'
                        loss(kind)
                        continue
                    if kind is None:continue
                    stamp=int(utc_ns//(SEGMENT_SECONDS*10**9))*SEGMENT_SECONDS
                    if start!=stamp or current_bin is None:rotate(stamp)
                    if self.gap_started is not None:
                        marker={'type':'capture_gap','from':self.gap_started,'to':now,
                                'frames_dropped':gap_frames,'events_dropped':gap_events,
                                'unsealed_records_total':self.unsealed_records,'last_io_error':self.last_io_error}
                        current_events.write(json.dumps(marker,separators=(',',':'),allow_nan=False)+'\n')
                        with self.lock:
                            self.recoveries+=1;self.events_written+=1;self.gap_started=None
                        gap_frames=gap_events=0
                    if kind=='frame':
                        current_bin.write(data);segment_written+=1
                        with self.lock:
                            self.written+=1;self.latest=utc_ns/1e9
                            rx,flags=HEADER.unpack_from(data)[3],HEADER.unpack_from(data)[5]
                            (self.ingress_written if flags==0 else self.output_written)[rx]+=1
                    else:
                        current_events.write(json.dumps(data,separators=(',',':'),ensure_ascii=False,allow_nan=False)+'\n')
                        with self.lock:self.events_written+=1
                    kind=None
                    with self.lock:self.error=None
                except (OSError,ValueError) as exc:
                    loss(kind);fail(exc)
        finally:
            try:seal()
            except (OSError,ValueError) as exc:
                fail(exc)
                with self.lock:self.error=f'Capture final seal failed: {exc}'

    def close(self,timeout=15):
        self.stop.set()
        if self.thread:self.thread.join(timeout=timeout)

    def info(self):
        with self.lock:
            return {'enabled':self.enabled,'running':bool(self.thread and self.thread.is_alive()),
                    'written':self.written,'dropped':self.dropped,'events_dropped':self.events_dropped,
                    'queued':self.queue.qsize(),'bytes':self.bytes_on_disk,'oldest':self.oldest,
                    'latest':self.latest,'disk_free':self.disk_free,'evicted':self.evicted,
                    'error':self.error,'retention_hours':HOURS,'run_id':self.run_id,
                    'partial_segments':self.partial_segments,'io_failures':self.io_failures,'recoveries':self.recoveries,
                    'unsealed_records':self.unsealed_records,'last_io_error':self.last_io_error,'gap_started':self.gap_started,'ingress_written':self.ingress_written[:],'output_written':self.output_written[:]}

def read_capture(path):
    """Iterate sealed segment records as (UTC ns, monotonic ns, epoch, RX, kind, flags, body)."""
    with gzip.open(path,'rb') as f:
        if f.read(len(MAGIC))!=MAGIC:raise ValueError('Unknown capture format')
        while True:
            h=f.read(HEADER.size)
            if not h:return
            if len(h)!=HEADER.size:raise ValueError('Truncated record header')
            utc,mono,epoch,rx,kind,flags=HEADER.unpack(h)
            if kind not in LENGTHS:raise ValueError('Unknown frame type')
            body=f.read(LENGTHS[kind])
            if len(body)!=LENGTHS[kind]:raise ValueError('Truncated Beast record')
            yield utc,mono,epoch,rx,kind,flags,body

class Timing:
    def __init__(self):
        self.lock=threading.Lock()
        self.recent=collections.deque(maxlen=20000)
        self.counts=[0,0,0]
    def match(self,delta_ms):
        with self.lock:
            self.recent.append(delta_ms)
            self.counts[0 if delta_ms>0 else 1 if delta_ms<0 else 2]+=1
    def info(self):
        with self.lock:
            vals=sorted(self.recent)
            counts=self.counts[:]
        def pct(q):
            return round(vals[int((len(vals)-1)*q)],3) if vals else None
        return {'first':counts,'matched':sum(counts),'recent_n':len(vals),
                'median_ms':pct(.5),'p05_ms':pct(.05),'p95_ms':pct(.95),
                'mean_ms':round(sum(vals)/len(vals),3) if vals else None,
                'max_abs_ms':round(max(map(abs,vals)),3) if vals else None}
