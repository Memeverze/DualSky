"""Local credential store, bounded sessions and direct HTTP/TLS access policy."""
from __future__ import annotations
import collections
import hashlib
import hmac
import http.cookies
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import tempfile
import threading
import time
from urllib.parse import urlsplit

ROLES = ('admin', 'viewer')
MIN_PASSWORD_LENGTH = 4
MAX_PASSWORD_LENGTH = 256
ITERATIONS = 600_000
COOKIE = 'dualsky_session'
SESSION_SECONDS = 12 * 3600
IDLE_SECONDS = 60 * 60
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z')
HEX = re.compile(r'[0-9a-f]{64}\Z')

def digest(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()

def password_record(password):
    if not isinstance(password, str) or not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(f'Use a password of {MIN_PASSWORD_LENGTH}–{MAX_PASSWORD_LENGTH} characters.')
    salt = secrets.token_bytes(32)
    return {'salt': salt.hex(), 'hash': hashlib.pbkdf2_hmac('sha256', password.encode(), salt, ITERATIONS).hex()}

def valid_record(record):
    return isinstance(record, dict) and set(record) == {'hash','salt'} and all(isinstance(record[k], str) and HEX.fullmatch(record[k]) for k in record)

def check_password(record, password):
    if not isinstance(password, str) or not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        return False
    value = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(record['salt']), ITERATIONS).hex()
    return hmac.compare_digest(value, record['hash'])

def atomic_private(path, data):
    path = Path(path)
    fd, name = tempfile.mkstemp(prefix='.'+path.name+'.', dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(data,f,indent=2)
            f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        try: os.unlink(name)
        except FileNotFoundError: pass

class RateLimited(ValueError):
    pass

class Auth:
    def __init__(self, directory, clock=time.monotonic):
        directory = Path(directory); directory.mkdir(parents=True,exist_ok=True)
        self.path = directory/'admin-auth.json'
        self.audit_path = directory/'admin-audit.jsonl'
        self.clock = clock
        self.lock = threading.RLock()
        self.kdf_slots = threading.BoundedSemaphore(2)
        self.sessions = {}
        self.attempts = collections.deque()
        self.credentials = {}
        self.metrics_hash = None
        self.guest_enabled = False
        self.guest_attempts = collections.deque()
        self.error = None
        self.setup_code = None
        self.dummy = {'salt':secrets.token_hex(32),'hash':secrets.token_hex(32)}
        if self.path.exists():
            try:
                with self.path.open(encoding='utf-8') as f: doc=json.load(f)
                accounts=doc['accounts']; metric=doc.get('metrics_hash'); guest=doc.get('guest_enabled',False)
                if type(guest) is not bool:raise ValueError('Invalid guest setting')
                if doc['version']!=1 or not isinstance(accounts,dict) or 'admin' not in accounts or any(k not in ROLES or not valid_record(v) for k,v in accounts.items()):
                    raise ValueError('Invalid accounts')
                if metric is not None and (not isinstance(metric,str) or not HEX.fullmatch(metric)):
                    raise ValueError('Invalid metric credential')
                self.credentials=accounts; self.metrics_hash=metric;self.guest_enabled=guest
            except (OSError,ValueError,KeyError,TypeError):
                self.error='Credential store unreadable. Stop DualSky and run local admin recovery; no remote access.'
        else:
            self.setup_code=secrets.token_urlsafe(32)
    @property
    def ready(self):
        return self.error is None and 'admin' in self.credentials
    def audit(self, event, role=None):
        # Auth-only metadata; never record passwords, tokens, request bodies or IPs.
        try:
            with self.lock:
                if self.audit_path.exists() and self.audit_path.stat().st_size>512*1024:
                    os.replace(self.audit_path,self.audit_path.with_suffix('.previous'))
                with self.audit_path.open('a',encoding='utf-8') as f:
                    f.write(json.dumps({'utc':time.time(),'event':event,'role':role if role in ROLES else None})+'\n')
        except OSError: pass
    def _save(self, accounts, metric, guest=None):
        if guest is None:guest=self.guest_enabled
        atomic_private(self.path,{'version':1,'accounts':accounts,'metrics_hash':metric,'guest_enabled':guest})
        self.credentials=accounts; self.metrics_hash=metric; self.guest_enabled=guest;self.error=None
    def _throttle(self, client):
        with self.lock:
            now=self.clock()
            while self.attempts and now-self.attempts[0][0]>=60:self.attempts.popleft()
            if len(self.attempts)>=24 or sum(c==client for _,c in self.attempts)>=6:
                raise RateLimited('Too many attempts. Try again in one minute.')
            self.attempts.append((now,client))
    def setup(self, code, password, client):
        self._throttle(client)
        with self.lock:
            if self.ready or self.error or not self.setup_code or not isinstance(code,str) or not hmac.compare_digest(code,self.setup_code):
                self.audit('setup_rejected');return False
            self._save({'admin':password_record(password)},None,False)
            self.setup_code=None
            self.audit('admin_created','admin')
            return True
    def recover(self,password):
        # CLI ONLY, with the process/data-directory lock held by the caller.
        with self.lock:
            self._save({'admin':password_record(password)},None,False)
            self.sessions.clear();self.setup_code=None
            self.audit('local_admin_recovery','admin')
    def verify_admin(self,password,client):
        self._throttle(client)
        if not self.kdf_slots.acquire(blocking=False):raise RateLimited('Authentication busy; retry shortly.')
        try:
            with self.lock:record=self.credentials.get('admin',self.dummy)
            return check_password(record,password)
        finally:self.kdf_slots.release()
    def set_account(self,role,password):
        if role not in ROLES or not self.ready:raise ValueError('Invalid account.')
        with self.lock:
            accounts=dict(self.credentials)
            if role=='viewer' and password is None:accounts.pop(role,None)
            else:accounts[role]=password_record(password)
            self._save(accounts,self.metrics_hash)
            self.sessions={k:v for k,v in self.sessions.items() if v['role']!=role}
            self.audit('account_changed',role)
    def set_guest(self,enabled):
        if type(enabled) is not bool or not self.ready:raise ValueError('Invalid guest setting.')
        with self.lock:
            self._save(dict(self.credentials),self.metrics_hash,enabled)
            if not enabled:self.sessions={k:v for k,v in self.sessions.items() if not v.get('guest')}
            self.audit('guest_enabled' if enabled else 'guest_disabled','admin')

    def _issue_session(self,role,secure,guest=False):
        self._prune()
        if guest:
            guests=[k for k,v in self.sessions.items() if v.get('guest')]
            # An unauthenticated guest cannot evict an admin or a signed-in viewer.
            if len(guests)>=24 or len(self.sessions)>=64:
                if not guests:raise RateLimited('Guest sessions busy; retry later.')
                del self.sessions[min(guests,key=lambda k:self.sessions[k]['last'])]
        elif len(self.sessions)>=64:
            guests=[k for k,v in self.sessions.items() if v.get('guest')]
            del self.sessions[min(guests or list(self.sessions),key=lambda k:self.sessions[k]['last'])]
        token=secrets.token_urlsafe(32);now=self.clock()
        self.sessions[digest(token)]={'role':role,'csrf':secrets.token_urlsafe(32),'last':now,'created':now,
                                      'expires':now+SESSION_SECONDS,'secure':bool(secure),'guest':guest,'id':secrets.token_hex(12)}
        return token

    def guest_login(self,client,secure):
        with self.lock:
            if not self.ready or not self.guest_enabled:return None
            now=self.clock()
            while self.guest_attempts and now-self.guest_attempts[0][0]>=60:self.guest_attempts.popleft()
            if len(self.guest_attempts)>=48 or sum(c==client for _,c in self.guest_attempts)>=8:
                raise RateLimited('Too many guest sessions. Try again in one minute.')
            self.guest_attempts.append((now,client))
            token=self._issue_session('viewer',secure,True)
            self.audit('guest_login','viewer');return token

    def session_list(self,current_header=None):
        with self.lock:
            self._prune();now=self.clock();current=self.cookie_token(current_header)
            current_hash=digest(current) if current else None
            return [{'id':v['id'],'role':v['role'],'guest':v['guest'],'secure':v['secure'],
                     'current':k==current_hash,'age_seconds':max(0,round(now-v['created'])),
                     'idle_seconds':max(0,round(now-v['last'])),'remaining_seconds':max(0,round(v['expires']-now))}
                    for k,v in self.sessions.items()]

    def revoke_session(self,identifier,current_header=None):
        with self.lock:
            self._prune();raw=self.cookie_token(current_header);current=digest(raw) if raw else None
            if identifier=='others':
                self.sessions={k:v for k,v in self.sessions.items() if k==current}
            else:
                if not isinstance(identifier,str) or not re.fullmatch(r'[0-9a-f]{24}',identifier):
                    raise ValueError('Invalid session ID.')
                self.sessions={k:v for k,v in self.sessions.items() if v['id']!=identifier}
            self.audit('session_revoked','admin')

    def rotate_metrics(self):
        with self.lock:
            token=secrets.token_urlsafe(32)
            self._save(dict(self.credentials),digest(token))
            self.audit('metrics_token_rotated','admin')
            return token
    def metric_allowed(self, header):
        raw=header[7:] if isinstance(header,str) and header.startswith('Bearer ') else ''
        return bool(self.ready and self.metrics_hash and TOKEN.fullmatch(raw) and hmac.compare_digest(digest(raw),self.metrics_hash))
    def _prune(self):
        now=self.clock()
        self.sessions={k:v for k,v in self.sessions.items() if now<v['expires'] and now-v['last']<IDLE_SECONDS}
    def login(self,role,password,client,secure):
        if not self.ready:return None
        self._throttle(client)
        if not self.kdf_slots.acquire(blocking=False):raise RateLimited('Login busy. Retry shortly.')
        try:
            with self.lock: record=self.credentials.get(role,self.dummy) if isinstance(role,str) else self.dummy
            ok=check_password(record,password)
            with self.lock:
                if not ok or role not in ROLES or self.credentials.get(role) is not record:
                    self.audit('login_rejected',role);return None
                token=self._issue_session(role,secure)
                self.audit('login',role)
                return token
        finally:self.kdf_slots.release()
    def cookie_token(self,header):
        try:
            if not header or len(header)>4096:return None
            c=http.cookies.SimpleCookie();c.load(header)
            v=c[COOKIE].value
            return v if TOKEN.fullmatch(v) else None
        except (KeyError,http.cookies.CookieError,ValueError):return None
    def session(self,header,secure):
        token=self.cookie_token(header)
        if not token:return None
        with self.lock:
            self._prune()
            value=self.sessions.get(digest(token))
            if value is None or value['secure']!=bool(secure) or value.get('guest') and not self.guest_enabled:return None
            value['last']=self.clock()
            return dict(value)
    def logout(self,header):
        token=self.cookie_token(header)
        if token:
            with self.lock:self.sessions.pop(digest(token),None)
        self.audit('logout')
    @staticmethod
    def cookie(token,secure):
        return (f'{COOKIE}={token or ""}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_SECONDS if token else 0}'+('; Secure' if secure else ''))

def validate_dashboard(cfg):
    d=cfg['dashboard']
    try:ipaddress.IPv4Address(d['host'])
    except (ValueError,TypeError):raise ValueError('Dashboard bind must be an IPv4 address.')
    if type(d['port']) is not int or not 1<=d['port']<=65535:raise ValueError('Invalid dashboard port.')
    d.setdefault('tls_cert','');d.setdefault('tls_key','');d.setdefault('allowed_hosts',[])
    if any(not isinstance(d[k],str) or len(d[k])>1024 for k in ('tls_cert','tls_key')) or bool(d['tls_cert'])!=bool(d['tls_key']):
        raise ValueError('Configure both dashboard TLS certificate and private key, or neither.')
    if not isinstance(d['allowed_hosts'],list) or len(d['allowed_hosts'])>30 or any(not isinstance(x,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}',x) for x in d['allowed_hosts']):
        raise ValueError('Dashboard allowed_hosts must be a list of DNS names or IPv4 addresses.')
    d.setdefault('trusted_networks',list(DEFAULT_NETWORKS))
    d['trusted_networks']=validate_trusted_networks(d['trusted_networks'])
    return d

def listener(d,auth,demo=False):
    # Never expose a first-run or unreadable credential store. With no TLS,
    # permit only local administration on a loopback listener.
    if demo or not auth.ready or not d['tls_cert']:
        return '127.0.0.1',None
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(d['tls_cert'],d['tls_key'])
    return d['host'],ctx

def valid_host(value,local_ip,port,secure,allowed=()):
    if not isinstance(value,str) or len(value)>300 or not re.fullmatch(r'[A-Za-z0-9.:-]+',value):return False
    try:
        u=urlsplit(('https' if secure else 'http')+'://'+value)
        return (u.port or (443 if secure else 80))==port and u.hostname in ({local_ip.lower()}|({'localhost','127.0.0.1'} if local_ip.startswith('127.') else set())|{h.lower() for h in allowed})
    except ValueError:return False

DEFAULT_NETWORKS=('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10')
PRIVATE_NETWORKS=tuple(ipaddress.IPv4Network(x) for x in DEFAULT_NETWORKS)

def validate_trusted_networks(values):
    if not isinstance(values,list) or len(values)>32 or any(not isinstance(x,str) or '/' not in x or len(x)>32 for x in values):
        raise ValueError('Trusted clients must be a list of at most 32 private IPv4 CIDRs.')
    result=[]
    for value in values:
        try:network=ipaddress.IPv4Network(value,strict=True)
        except ValueError:raise ValueError('Use a valid private IPv4 CIDR with a network address.')
        if not any(network.subnet_of(parent) for parent in PRIVATE_NETWORKS):
            raise ValueError('Trusted networks must be within private LAN / CGNAT ranges.')
        if str(network) not in result:result.append(str(network))
    return result

def trusted_client(ip,networks=None):
    try:
        ip=ipaddress.IPv4Address(ip)
        if ip.is_loopback:return True
        nets=PRIVATE_NETWORKS if networks is None else tuple(ipaddress.IPv4Network(x) for x in validate_trusted_networks(networks))
        return any(ip in n for n in nets)
    except (ValueError,TypeError):return False
