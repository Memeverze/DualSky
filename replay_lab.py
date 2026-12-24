"""Replay sealed DualSky capture frames through alternative dedup windows.

Read-only local CLI. No SDR, no sockets, no timestamps rewritten, no output to
aggregators. Compare observed payload overlap; no ground-truth claim.
"""
import argparse
import collections
import json
from pathlib import Path
from beast import Frame,Diversity
from capture import read_capture
from rf_lab import label_frame

def analyze(files,windows,max_records=5_000_000):
    if not windows or len(windows)>8 or len(set(windows))!=len(windows) or any(type(w) is not int or not 0<=w<=500 for w in windows):raise ValueError('Choose 1–8 distinct windows (0–500 ms)')
    if not 1<=max_records<=20_000_000:raise ValueError('Record limit outside 1–20 million')
    div={w:Diversity(w) for w in windows};counts={w:collections.Counter() for w in windows}
    total=[0,0];epochs=[None,None];last=None;last_file=None;segments=0;processed=0;truncated=False;skipped=0
    def tally(w,events):
        for i,f,matched in events:
            counts[w]['merged']+=1
            counts[w]['matched']+=int(matched)
            if not matched:counts[w]['rx'+str(i+1)+'_only']+=1
    def flush():
        for w,d in div.items():tally(w,d.flush(0,force=True))
    for file in files:
        # A seal can contain combined frames (flags bit 0). Only original ingress.
        if not str(file).endswith('.dsc.gz'):raise ValueError('Only sealed .dsc.gz capture files are supported')
        segments+=1
        for utc,mono,epoch,rx,kind,flags,body in read_capture(file):
            if flags or rx not in (0,1) or kind not in (0x32,0x33):
                skipped+=1;continue
            # Never match across clock resets, process boundaries or gaps.
            if last is not None and (mono<last or mono-last>2_000_000_000 or epochs[rx] not in (None,epoch)):
                flush()
                div={w:Diversity(w) for w in windows}
                epochs=[None,None]
            if last_file is not None and last_file!=file:
                flush();div={w:Diversity(w) for w in windows};epochs=[None,None]
            last=mono;last_file=file;epochs[rx]=epoch
            frame=Frame(kind,body);total[rx]+=1;processed+=1
            for w,d in div.items():tally(w,d.offer(rx,frame,mono/1e9))
            if processed>=max_records:truncated=True;break
        if truncated:break
    flush()
    rows=[]
    for w,c in counts.items():
        u=c['merged'];m=c['matched']
        rows.append({'window_ms':w,**{k:c[k] for k in ('merged','matched','rx1_only','rx2_only')},
                    'rx1_conditional_ratio':total[0]/u if u else None,'rx2_conditional_ratio':total[1]/u if u else None})
    return {'segments':segments,'ingress_records':processed,'ingress_by_receiver':total,'skipped_output_or_non_modes':skipped,
            'record_limit_reached':truncated,'results':rows,'warning':'Host-arrival matching and segment/epoch boundaries; no truth about transmissions missed by both.'}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('capture_dir',type=Path)
    p.add_argument('--windows',nargs='+',type=int,default=[5,15,30,45,75,100])
    p.add_argument('--max-records',type=int,default=5_000_000)
    p.add_argument('--output',type=Path)
    a=p.parse_args()
    fs=sorted(a.capture_dir.glob('*.dsc.gz'))
    if not fs:raise SystemExit('No sealed .dsc.gz capture segments found in that folder')
    result=analyze(fs,a.windows,a.max_records)
    doc=json.dumps(result,indent=2)
    if a.output:a.output.write_text(doc+'\n',encoding='utf-8')
    else:print(doc)
if __name__=='__main__':main()
