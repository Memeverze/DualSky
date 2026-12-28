"""Bounded payload corroboration for shadow candidate hypotheses.

No Beast/Fanout imports, no output objects, and no acceptance policy changes.
A clean accepted peer sample is evidence of a payload, not independent proof
that both sampled the same RF transmission. Unmatched is not false-positive.
"""
import collections

WINDOW=.12
MAX_PENDING=512
MAX_CLEAN=1024

class ShadowEvidence:
    def __init__(self,counts):
        self.counts=counts
        self.pending=[collections.OrderedDict(),collections.OrderedDict()]
        self.clean=[collections.OrderedDict(),collections.OrderedDict()]
        self.recent=[collections.OrderedDict(),collections.OrderedDict()]
    def _end(self,rx,kind,outcome):
        self.counts[rx]['network_'+outcome]+=1
        if kind=='network_one_bit_hypotheses':self.counts[rx]['network_one_bit_'+outcome]+=1
    def expire(self,now):
        for rx in range(2):
            p=self.pending[rx]
            while p and now-next(iter(p.values()))>WINDOW:
                (_,kind),_=p.popitem(last=False);self._end(rx,kind,'unmatched_expired')
            for table in (self.clean[rx],self.recent[rx]):
                while table and now-next(iter(table.values()))>WINDOW:table.popitem(last=False)
    def propose(self,rx,payload,kind,now):
        self.expire(now)
        key=(payload,kind)
        recent=self.recent[rx]
        if key in recent:return
        if len(recent)>=MAX_PENDING:recent.popitem(last=False)
        recent[key]=now
        self.counts[rx]['network_evaluated']+=1
        if kind=='network_one_bit_hypotheses':self.counts[rx]['network_one_bit_evaluated']+=1
        prior=self.clean[1-rx].get(payload)
        if prior is not None and 0<=now-prior<=WINDOW:
            self._end(rx,kind,'clean_corroborated');return
        p=self.pending[rx]
        if len(p)>=MAX_PENDING:
            (_,old_kind),_=p.popitem(last=False);self._end(rx,old_kind,'overflow')
        p[key]=now
    def accepted(self,rx,payload,now):
        self.expire(now)
        table=self.clean[rx]
        table.pop(payload,None)
        if len(table)>=MAX_CLEAN:table.popitem(last=False)
        table[payload]=now
        p=self.pending[1-rx]
        for kind in ('network_ap_matches','network_one_bit_hypotheses'):
            key=(payload,kind)
            if key in p and 0<=now-p[key]<=WINDOW:
                del p[key];self._end(1-rx,kind,'clean_corroborated')
    def reset(self):
        for rx in range(2):
            for _,kind in self.pending[rx]:self._end(rx,kind,'interrupted')
            self.pending[rx].clear();self.clean[rx].clear();self.recent[rx].clear()
    def info(self,now):
        self.expire(now)
        return {'window_ms':round(WINDOW*1000),'pending':[len(p) for p in self.pending],
                'one_bit_pending':[sum(kind=='network_one_bit_hypotheses' for _,kind in p) for p in self.pending],
                'note':'Exact payload corroboration by an uncorrected accepted peer sample within a host-arrival window. Unmatched is inconclusive.'}
