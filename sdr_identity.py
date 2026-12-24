"""Stable logical receiver identities for TPainter dump1090-win v1.15-dev.

Source: verbose_device_search and modesInitRTLSDR in dump1090.c.
The decoder's invalid-selection path enumerates descriptors and exits before
opening any tuner. Numeric serials can be parsed as indexes, so DualSky maps
exact descriptor identities to the current numeric index itself.
"""
import collections
import locale
from pathlib import Path
import re
import secrets
import subprocess

FIELDS = ('vendor','product','serial')
ROW = re.compile(r'^\s*(\d+):\s*(.*?),\s*(.*?),\s*SN:\s*(.*?)\s*$')
COUNT = re.compile(r'Found\s+(\d+)\s+device\(s\):')
SELECTED = ' (currently selected)'

class IdentityUnavailable(RuntimeError):
    def __init__(self, state, message):
        super().__init__(message)
        self.state = state

def key(identity):
    return tuple(identity[k] for k in FIELDS) if identity is not None else None

def validate_identity(identity):
    if identity is None:
        return
    if not isinstance(identity,dict) or set(identity)!=set(FIELDS):
        raise ValueError('Receiver identity must contain vendor, product and serial.')
    for k in FIELDS:
        v=identity[k]
        if not isinstance(v,str) or len(v)>255 or v!=v.strip() or any(ord(c)<32 or c=='\ufffd' for c in v):
            raise ValueError('Invalid USB identity.')
    if not identity['serial']:
        raise ValueError('A readable nonempty USB serial is required. Give identical devices unique serials first.')

def decode_console(data):
    return data.decode(locale.getpreferredencoding(False) or 'utf-8','replace') if isinstance(data,bytes) else data

def parse_row(line):
    selected=line.rstrip().endswith(SELECTED)
    if selected: line=line.rstrip()[:-len(SELECTED)]
    m=ROW.match(line)
    if not m: return None
    idx,vendor,product,serial=m.groups()
    return {'index':int(idx),'identity':dict(zip(FIELDS,(vendor.strip(),product.strip(),serial.strip()))),'selected':selected}

def parse_discovery(output):
    """Refuse incomplete/unexpected output rather than guess the active index."""
    output=decode_console(output)
    if 'No supported devices found.' in output or 'No supported RTLSDR devices found.' in output:
        return []
    matches=COUNT.findall(output)
    if not matches or 'No matching devices found.' not in output:
        raise RuntimeError('TPainter discovery did not return the expected no-match device listing.')
    rows={}
    for line in output.splitlines():
        d=parse_row(line)
        if d:
            if d['index'] in rows and rows[d['index']]['identity']!=d['identity']:
                raise RuntimeError('Conflicting USB descriptors during discovery.')
            rows[d['index']]=d
    count=int(matches[0])
    if count!=len(rows) or set(rows)!=set(range(count)):
        raise RuntimeError('Incomplete RTL-SDR device listing; retry discovery.')
    devices=list(rows.values())
    counts=collections.Counter(key(d['identity']) for d in devices)
    for d in devices:
        d.pop('selected',None)
        d['ambiguous']=counts[key(d['identity'])]>1
        try:
            validate_identity(d['identity'])
            d['bindable']=not d['ambiguous']
        except ValueError:
            d['bindable']=False
    return sorted(devices,key=lambda d:d['index'])

def discover(exe, timeout=10):
    """Enumerate through the same decoder/DLL, with a deliberately unmatched ID."""
    exe=Path(exe)
    # An unpredictable nonnumeric USB selector, longer than ordinary serials.
    # It must not match a prefix or suffix of a real serial.
    sentinel='DUALSKY_DISCOVERY_'+secrets.token_hex(24)
    try:
        res=subprocess.run([str(exe),'--quiet','--device-index',sentinel],
                           cwd=str(exe.parent),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                           creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
                           timeout=timeout,check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('SDR discovery timed out; check the decoder and USB drivers.') from exc
    # Deliberate no-match is expected to exit nonzero. Never treat arbitrary
    # errors, missing DLLs or unexpected hardware activity as a valid scan.
    if res.returncode==0:
        raise RuntimeError('Unexpected successful decoder discovery; no devices will be assigned.')
    return parse_discovery(res.stdout)

def resolve(devices, identity):
    if identity is None:
        raise IdentityUnavailable('unbound','Pair this logical receiver with its actual SDR in Configuration.')
    matches=[d for d in devices if key(d['identity'])==key(identity)]
    if not matches:
        raise IdentityUnavailable('missing','Paired SDR not found in current USB enumeration.')
    if len(matches)!=1 or not matches[0].get('bindable',False):
        raise IdentityUnavailable('ambiguous','Paired SDR identity is ambiguous/unreadable. No decoder started.')
    return matches[0]['index']

class StartupGuard:
    """Verify actual selected descriptor and intercept TPainter's 5s auto-reconnect."""
    def __init__(self, expected_identity, index):
        self.expected=key(expected_identity)
        self.index=index
        self.verified=False
        self.partial=b''
        self.tuner=None
        self.v4_detected=False
        self.expected_v4=expected_identity['product'].casefold()=='blog v4' and expected_identity['vendor'].casefold()=='rtlsdrblog'
        self.expected_v3=expected_identity['product'].casefold()=='rtl2838uhidir' and expected_identity['vendor'].casefold()=='realtek'
    def feed(self,data):
        parts=(self.partial+data).split(b'\n')
        self.partial=parts.pop()
        for raw in parts:
            line=decode_console(raw).rstrip('\r')
            lowered=line.lower()
            if 'lost the connection to the rtlsdr device' in lowered or 'trying to reconnect to the rtlsdr device' in lowered:
                self.verified=False
                raise IdentityUnavailable('missing','Decoder reported USB disconnect; stopping before its internal index-based reconnect.')
            # The original Windows executable may never flush the C decoder's
            # selected-device text to a redirected file. The supplied newer
            # RTL-SDR DLL does print these hardware-specific tuner markers.
            tuner=re.search(r'Found Rafael Micro (R820T|R828D) tuner',line,re.I)
            if tuner: self.tuner=tuner.group(1).upper()
            if 'rtl-sdr blog v4 detected' in lowered: self.v4_detected=True
            if (self.expected_v3 and self.v4_detected) or (self.expected_v4 and self.tuner=='R820T'):
                self.verified=False
                raise IdentityUnavailable('mismatch','DLL tuner/model evidence contradicts the paired USB identity; decoder stopped.')
            row=parse_row(line)
            if row and row['selected']:
                if row['index']!=self.index or key(row['identity'])!=self.expected:
                    self.verified=False
                    raise IdentityUnavailable('mismatch','Decoder selected the wrong USB identity; forwarding blocked and decoder stopped.')
                self.verified=True
        return self.verified

    def proof(self):
        # Exact descriptor log is preferred. For the user's descriptor pair,
        # corroboration from the DLL, the idle inventory's resolved index and
        # successful decoder HTTP startup are sufficient to enable reception.
        # Other hardware profiles still require the exact selected descriptor.
        if self.verified:
            return 'selected USB descriptor'
        if self.expected_v4 and self.v4_detected and self.tuner=='R828D':
            return 'idle USB mapping + confirmed Blog V4/R828D'
        if self.expected_v3 and self.tuner=='R820T' and not self.v4_detected:
            return 'idle USB mapping + confirmed R820T'
        return None
