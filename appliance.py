"""Data-directory instance guard, bounded dashboard HTTP server, config recovery."""
import contextlib
import datetime
import json
import os
from pathlib import Path
import socket
import ssl
import threading
from http.server import ThreadingHTTPServer
from admin_auth import atomic_private

@contextlib.contextmanager
def instance_guard(directory,allow_update=False):
    """OS-held lock; never delete the lock file (would create a race)."""
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    with (directory/'instance.lock').open('a+b') as f:
        f.seek(0,2)
        if not f.tell():f.write(b'0');f.flush()
        f.seek(0)
        if os.name=='nt':
            import msvcrt
            try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise RuntimeError('Another DualSky process owns this data directory.') from None
        else:
            import fcntl
            try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:raise RuntimeError('Another DualSky process owns this data directory.') from None
        try:
            if not allow_update and (directory/'update-maintenance.json').exists():
                raise RuntimeError('Interrupted update requires offline transaction recovery. See PHASE-1.md.')
            yield
        finally:
            f.seek(0)
            if os.name=='nt':msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(f,fcntl.LOCK_UN)

class DashboardHTTPServer(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,address,handler,tls=None):
        self.tls=tls
        self.slots=threading.BoundedSemaphore(32)
        super().__init__(address,handler)
    def get_request(self):
        request,addr=super().get_request()
        request.settimeout(10)
        return request,addr
    def process_request(self,request,client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request);return
        try:super().process_request(request,client_address)
        except BaseException:
            self.slots.release();raise
    def process_request_thread(self,request,client_address):
        try:
            if self.tls:
                try:request=self.tls.wrap_socket(request,server_side=True)
                except (ssl.SSLError,OSError):
                    self.shutdown_request(request);return
            super().process_request_thread(request,client_address)
        finally:self.slots.release()

def snapshot_config(directory, config):
    target=Path(directory)/'config-snapshots'
    target.mkdir(parents=True,exist_ok=True)
    name=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')+'.json'
    path=target/name
    atomic_private(path,config)
    for old in sorted(target.glob('*.json'))[:-30]:
        try:old.unlink()
        except OSError:pass
    return path

def restore_config(directory, config_path, name, validate):
    """Offline, validated restore; take rollback snapshot first."""
    import re
    if not re.fullmatch(r'\d{8}T\d{6}\.\d{6}Z\.json',name):raise ValueError('Choose a snapshot filename, not a path.')
    source=Path(directory)/'config-snapshots'/name
    if source.is_symlink():raise ValueError('Invalid snapshot.')
    with source.open(encoding='utf-8') as f:cfg=validate(json.load(f))
    current=Path(config_path)
    if current.exists():
        try:
            with current.open(encoding='utf-8') as f:before=json.load(f)
        except (UnicodeError,json.JSONDecodeError):
            # Preserve invalid bytes before replacement; never parse them as
            # a backup or silently discard the damaged configuration.
            stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
            broken=Path(directory)/'config-snapshots'/(stamp+'.invalid')
            with broken.open('xb') as f:
                f.write(current.read_bytes());f.flush();os.fsync(f.fileno())
        else:snapshot_config(directory,before)
    atomic_private(current,cfg)

class DashboardSupervisor:
    """Repair the management listener independently of reception."""
    def __init__(self,address,handler,tls,stop,report,ready=None,retry_seconds=10):
        self.address=address;self.handler=handler;self.tls=tls;self.stop=stop;self.report=report
        self.ready=ready;self.retry_seconds=retry_seconds
        self.thread=threading.Thread(target=self.run,daemon=True,name='dashboard-supervisor')
    def start(self):self.thread.start()
    def run(self):
        opened=False
        while not self.stop.is_set():
            try:
                with DashboardHTTPServer(self.address,self.handler,self.tls) as server:
                    server.timeout=.5
                    self.report('Dashboard listener ready: '+str(self.address))
                    if not opened and self.ready:self.ready()
                    opened=True
                    while not self.stop.is_set():server.handle_request()
            except (OSError,RuntimeError) as exc:
                self.report('Dashboard listener unavailable; RF reception continues; retrying: '+str(exc))
                self.stop.wait(self.retry_seconds)
    def close(self):self.thread.join(3)

def paths_from_service_argv(root,argv):
    """Recognize only a service installed by this exact DualSky directory."""
    root=Path(root).resolve()
    try:
        if len(argv)!=7 or argv[1]!='-u' or Path(argv[0]).resolve()!=root/'python'/'python.exe' or Path(argv[2]).resolve()!=root/'service_host.py':
            return None
        if argv[3]!='--config' or argv[5]!='--data-dir':return None
        config,data=Path(argv[4]),Path(argv[6])
        if not config.is_absolute() or not data.is_absolute():return None
        if str(config).startswith(('\\\\','//')) or str(data).startswith(('\\\\','//')):return None
        if config.resolve()!=data.resolve()/'service-config.json':return None
        return config.resolve(),data.resolve()
    except (OSError,ValueError,TypeError):return None

def service_paths(root):
    """Read the local SCM service registration; do not start or alter it."""
    if os.name!='nt':return None
    import ctypes as c
    from ctypes import wintypes as w
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'SYSTEM\CurrentControlSet\Services\DualSky') as key:
            value,kind=winreg.QueryValueEx(key,'ImagePath')
        if kind==winreg.REG_EXPAND_SZ:value=os.path.expandvars(value)
        if not isinstance(value,str):return None
        shell=c.WinDLL('shell32',use_last_error=True)
        kernel=c.WinDLL('kernel32',use_last_error=True)
        shell.CommandLineToArgvW.argtypes=[w.LPCWSTR,c.POINTER(c.c_int)]
        shell.CommandLineToArgvW.restype=c.POINTER(w.LPWSTR)
        kernel.LocalFree.argtypes=[w.HLOCAL];kernel.LocalFree.restype=w.HLOCAL
        count=c.c_int();ptr=shell.CommandLineToArgvW(value,c.byref(count))
        if not ptr:return None
        try:argv=[ptr[i] for i in range(count.value)]
        finally:kernel.LocalFree(c.cast(ptr,w.HLOCAL))
        return paths_from_service_argv(root,argv)
    except (OSError,ValueError,TypeError):return None

def runtime_paths(root,config=None,data=None,demo=False,lookup=service_paths):
    root=Path(root).resolve()
    config=Path(config).expanduser().resolve() if config else None
    data=Path(data).expanduser().resolve() if data else None
    service=lookup(root) if not demo else None
    if service and (config is None or config==service[0]) and (data is None or data==service[1]):
        config=config or service[0];data=data or service[1]
    return config or root/'config.json',data or root/('demo-data' if demo else 'data')
