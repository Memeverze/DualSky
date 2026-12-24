"""Conditional payload observation; no RF reconstruction or feed changes."""
import collections
import time
from rf_lab import label_frame
# 5-second count bins for 5-minute rolling window, constant memory.
class Conditional:
    def __init__(self):self.bins=collections.deque(maxlen=60);self.signature=None
    def reset(self,signature):
        if self.signature!=signature:self.signature=signature;self.bins.clear()
    def offer(self,receiver,frame,matched,now=None):
        now=time.monotonic() if now is None else now
        tick=int(now//5)
        if not self.bins or self.bins[-1][0]!=tick:self.bins.append((tick,collections.defaultdict(lambda:[0,0,0])))
        data=self.bins[-1][1];index=2 if matched else receiver
        for k in ('all',label_frame(frame)):
            data[k][index]+=1
    def info(self,now=None):
        now=time.monotonic() if now is None else now
        cutoff=int(now//5)-59
        agg=collections.defaultdict(lambda:[0,0,0]);bins=0
        for tick,rows in self.bins:
            if tick<cutoff:continue
            bins+=1
            for k,v in rows.items():
                for i in range(3):agg[k][i]+=v[i]
        result=[]
        for k,counts in sorted(agg.items(),key=lambda item:(item[0]!='all',-sum(item[1]))):
            a,b,both=counts;union=a+b+both
            eligible=union>=100 and both>=10 and bins>=6
            result.append({'format':k,'union':union,'shared':both,'only':[a,b],'eligible':eligible,
                           'conditional_detection_ratio':[(a+both)/union,(b+both)/union] if eligible else [None,None]})
        return {'window_seconds':300,'observed_bins':bins,'rows':result,
                'note':'Observed payload union only; matching uses host arrival time, not RF time. Unknown transmissions missed by both cannot be counted.'}
