"""DualSky unattended supervisor and optional Windows SCM service entry point.

No RF or web requests are handled here. The child owns its normal decoder
job, data lock and outputs. Quiet reception is not a restart condition.
"""
from __future__ import annotations
import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from collections import deque
from winjob import WindowsJob

ROOT=Path(__file__).resolve().parent
MARKER='DUALSKY_MONITOR_HEARTBEAT'
SERVICE_NAME='DualSky'

def shutdown_child(child,timeout=25):
    if child.poll() is not None:return
    try:
        child.stdin.write('stop\n');child.stdin.flush()
    except (OSError,ValueError,AttributeError):pass
    try:child.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        child.kill();child.wait(timeout=10)

def supervise(command,stop,log,startup_timeout=180,heartbeat_timeout=120,restart_limit=5,cooldown=300):
    failures=deque()
    while not stop.is_set():
        now=time.monotonic()
        while failures and now-failures[0]>900:failures.popleft()
        if len(failures)>=restart_limit:
            log.error('Restart budget exhausted; degraded until retry in %s seconds',cooldown)
            if stop.wait(cooldown):break
            continue
        child=None;job=WindowsJob();reader=None
        try:
            child=subprocess.Popen(command,cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                   text=True,encoding='utf-8',errors='replace',bufsize=1,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            job.add(child)
            heartbeat=[time.monotonic(),False]
            def consume(stream):
                for line in stream:
                    if line.strip()==MARKER:heartbeat[:]=[time.monotonic(),True]
                    elif 'setup code' not in line.lower():
                        log.info('manager: %s',line.rstrip()[:2000])
            reader=threading.Thread(target=consume,args=(child.stdout,),daemon=True);reader.start()
            log.info('Receiver manager started (PID %s)',child.pid)
            while not stop.wait(1):
                if child.poll() is not None:
                    log.error('Manager exited with code %s',child.returncode);break
                timeout=heartbeat_timeout if heartbeat[1] else startup_timeout
                if time.monotonic()-heartbeat[0]>timeout:
                    log.error('Essential monitor heartbeat stale; graceful recovery requested');break
        except OSError as exc:log.error('Manager start failed: %s',exc)
        finally:
            if child is not None:
                shutdown_child(child)
                job.close()
                if reader:reader.join(3)
                for f in (child.stdin,child.stdout):
                    if f:f.close()
            else:job.close()
        if stop.is_set():break
        failures.append(time.monotonic())
        stop.wait(min(60,2**min(6,len(failures))))

def run_scm(work,stop,log):
    import ctypes as c
    from ctypes import wintypes as w
    adv=c.WinDLL('advapi32',use_last_error=True)
    class Status(c.Structure):
        _fields_=[(x,w.DWORD) for x in ('service_type','state','accepted','win32_exit','service_exit','checkpoint','wait_hint')]
    MAIN=c.WINFUNCTYPE(None,w.DWORD,c.POINTER(w.LPWSTR))
    HANDLER=c.WINFUNCTYPE(w.DWORD,w.DWORD,w.DWORD,c.c_void_p,c.c_void_p)
    class Table(c.Structure):
        _fields_=[('name',w.LPWSTR),('main',MAIN)]
    adv.RegisterServiceCtrlHandlerExW.argtypes=[w.LPCWSTR,HANDLER,c.c_void_p];adv.RegisterServiceCtrlHandlerExW.restype=w.HANDLE
    adv.SetServiceStatus.argtypes=[w.HANDLE,c.POINTER(Status)];adv.SetServiceStatus.restype=w.BOOL
    adv.StartServiceCtrlDispatcherW.argtypes=[c.POINTER(Table)];adv.StartServiceCtrlDispatcherW.restype=w.BOOL
    handle=None
    def report(state,accepted=0,exitcode=0,checkpoint=0,hint=0):
        if handle:
            obj=Status(0x10,state,accepted,exitcode,0,checkpoint,hint)
            adv.SetServiceStatus(handle,c.byref(obj))
    @HANDLER
    def control(code,event,evdata,ctx):
        if code in (1,5): # STOP, SHUTDOWN
            report(3,0,checkpoint=1,hint=35000);stop.set()
        return 0
    @MAIN
    def entry(argc,argv):
        nonlocal handle
        handle=adv.RegisterServiceCtrlHandlerExW(SERVICE_NAME,control,None)
        if not handle:return
        report(2,checkpoint=1,hint=10000)
        report(4,1|4)
        try:work()
        except Exception:
            log.exception('Service host failed');report(1,exitcode=1064);return
        report(1)
    table=(Table*2)(Table(SERVICE_NAME,entry),Table(None,MAIN()))
    if not adv.StartServiceCtrlDispatcherW(table):raise c.WinError(c.get_last_error())

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',required=True,type=Path)
    p.add_argument('--data-dir',required=True,type=Path)
    p.add_argument('--console',action='store_true',help='Run supervisor interactively for testing.')
    p.add_argument('--demo',action='store_true',help='Offline simulation only; never starts SDR or Beast.')

    a=p.parse_args();directory=a.data_dir.resolve();directory.mkdir(parents=True,exist_ok=True)
    log=logging.getLogger('dualsky-service');log.setLevel(logging.INFO)
    handler=RotatingFileHandler(directory/'service.log',maxBytes=1024*1024,backupCount=3,encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'));log.addHandler(handler)
    stop=threading.Event()
    command=[sys.executable,'-u',str(ROOT/'dualsky.py'),'--supervised','--no-browser','--config',str(a.config.resolve()),'--data-dir',str(directory)]
    if a.demo:command.append('--demo')
    work=lambda:supervise(command,stop,log)
    if a.console:
        try:work()
        except KeyboardInterrupt:stop.set()
    elif os.name=='nt':run_scm(work,stop,log)
    else:raise RuntimeError('Windows SCM mode requires Windows; use --console for test.')
if __name__=='__main__':main()
