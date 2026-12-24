"""Read sealed local captures; report timestamp behaviour, never frame payloads."""
import argparse
import collections
import datetime
import json
from pathlib import Path
from capture import read_capture
from mlat_router import ClockMonitor, CLOCK_HZ, tick_delta

def audit(directory, hours=24):
    directory=Path(directory)
    files=sorted(directory.glob('*.dsc.gz'),key=lambda p:(int(p.name.split('-')[0]),p.name))
    if not files:raise ValueError('No sealed .dsc.gz capture segments found')
    # Window is relative to the newest available sealed capture, not to wall
    # clock time. This also works with previously saved offline recordings.
    latest=int(files[-1].name.split('-')[0])
    files=[p for p in files if int(p.name.split('-')[0])>=latest-hours*3600]
    monitors=[ClockMonitor(),ClockMonitor()]
    old_last={}
    counts=[collections.Counter(),collections.Counter()]
    first=last=None
    skipped=[]
    for p in files:
        run=p.name.split('-')[1]
        try:
            for utc,mono,epoch,rx,kind,flags,body in read_capture(p):
                if flags!=0 or rx not in (0,1) or kind not in (0x32,0x33):continue
                if body[:6] in (b'\x00'*6,b'\xff\x00MLAT'):continue
                first=utc if first is None else min(first,utc);last=utc if last is None else max(last,utc)
                ticks=int.from_bytes(body[:6],'big')
                key=(rx,run,epoch)
                old=old_last.get(key)
                counts[rx]['mode_s_frames']+=1
                if old is not None:
                    delta=tick_delta(ticks,old)
                    if delta<-CLOCK_HZ:
                        counts[rx]['old_guard_detections']+=1
                        bucket='1_to_5' if delta>=-5*CLOCK_HZ else '5_to_30' if delta>=-30*CLOCK_HZ else '30_to_90' if delta>=-90*CLOCK_HZ else 'over_90'
                        counts[rx]['old_backward_seconds_'+bucket]+=1
                    if delta>=0 or delta<-CLOCK_HZ:old_last[key]=ticks
                else:old_last[key]=ticks
                result=monitors[rx].observe((run,epoch),ticks,mono/1e9)
                counts[rx]['new_'+result]+=1
        except (OSError,ValueError,EOFError) as exc:
            skipped.append({'segment':p.name,'error':str(exc)})
    def utc_string(ns):
        return datetime.datetime.fromtimestamp(ns/1e9,datetime.timezone.utc).isoformat() if ns is not None else None
    receivers=[]
    for i in (0,1):
        h=monitors[i].info()
        h.pop('epoch',None);h.pop('last_reset',None)
        receivers.append({'receiver':'RX'+str(i+1),**dict(counts[i]),'new_clock_monitor':h})
    return {'format':'dualsky-clock-audit-v1','first_utc':utc_string(first),'last_utc':utc_string(last),
            'segments_attempted':len(files),'skipped_segments':skipped,'receivers':receivers,
            'note':'Independent per-receiver replay, not a reconstruction of the elected router. Partial capture files omitted. Confirmed resets are heuristic. No aircraft payloads included.'}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--capture',type=Path,default=Path(__file__).resolve().parent/'data'/'capture')
    p.add_argument('--hours',type=int,default=24,choices=range(1,25),metavar='1..24')
    p.add_argument('--output',type=Path,default=Path(__file__).resolve().parent/'clock-audit.json')
    a=p.parse_args()
    result=audit(a.capture,a.hours)
    a.output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))
    print('Saved:',a.output)
