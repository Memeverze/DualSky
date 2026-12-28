"""Offline, signed, journaled program-only update. Never runs an unsigned bundle.

Keep all mutable receiver state outside the replacement set. A complete private
backup is taken before replacing any file. Interrupted transactions are
recoverable without running the changed installation.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from admin_auth import atomic_private
from appliance import instance_guard
from release_update import version, validate_asset

MANIFEST='package-manifest.json'
MARKER='update-maintenance.json'
JOURNAL='transaction.json'
MANAGED_DIRS={'web','python','licenses','tests','installer'}
SHA=re.compile(r'[a-f0-9]{64}\Z')
RESERVED=re.compile(r'(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?\Z',re.I)
# Unknown files, custom decoders and user config are never part of the payload.
def managed(name):
    if not isinstance(name,str) or len(name)>240 or '\\' in name or ':' in name:
        raise ValueError('Invalid package path')
    p=PurePosixPath(name)
    if p.is_absolute() or p.as_posix()!=name or not p.parts or any(
        x in ('.','..') or x.endswith(('.', ' ')) or RESERVED.fullmatch(x)
        or any(ord(c)<32 or c in '<>"|?*' for c in x) for x in p.parts):
        raise ValueError('Invalid package path: '+name)
    if len(p.parts)==1:
        return 'replace' if name==MANIFEST or name=='INSTALL.txt' or p.suffix in ('.py','.md','.cmd','.ps1') else None
    if p.parts[0] in MANAGED_DIRS:
        if '__pycache__' in p.parts or p.suffix.lower() in ('.pyc','.pyo','.log','.sqlite3'):return None
        return 'replace'
    if p.parts[0]=='decoder' and len(p.parts)==2:
        if p.name in ('dump1090-dualsky.exe','README.md'):return 'replace'
        if p.suffix.lower()=='.dll':return 'keep'
    return None

def fingerprint(path):
    h=hashlib.sha256();size=0
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):
            h.update(chunk);size+=len(chunk)
    return {'sha256':h.hexdigest(),'size':size}

def assert_regular(path):
    """Refuse all junctions/reparse points, links and non-regular objects."""
    path=Path(path)
    info=path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400 or not (
            stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
        raise ValueError('Unsupported link/reparse/special file: '+str(path))
    return info

def safe_path(root,name):
    """Reject intermediate reparse points before reading or writing."""
    result=root
    for part in PurePosixPath(name).parts:
        result=result/part
        if os.path.lexists(result):assert_regular(result)
    return result

def tree_entries(root,skip=()):
    result=[]
    for base,dirs,files in os.walk(root,followlinks=False):
        base=Path(base)
        for name in dirs[:]:
            obj=base/name
            if obj in skip:dirs.remove(name);continue
            assert_regular(obj)
        for name in sorted(files):
            obj=base/name
            if obj in skip:continue
            info=assert_regular(obj)
            if not stat.S_ISREG(info.st_mode):raise ValueError('Unexpected file type')
            result.append((obj.relative_to(root).as_posix(),info.st_size))
    return sorted(result)

def read_package(payload):
    path=payload/MANIFEST;assert_regular(path)
    if path.stat().st_size>4*1024*1024:raise ValueError('Package manifest too large')
    doc=json.loads(path.read_text(encoding='utf-8'))
    if doc.get('format')!=1 or version(doc.get('version')) is None or not isinstance(doc.get('files'),list):
        raise ValueError('Unsupported update package manifest')
    found={};names=set()
    if not 0<len(doc['files'])<=5000:raise ValueError('Invalid package file count')
    for entry in doc['files']:
        name=entry['path'];policy=managed(name)
        if name==MANIFEST or not policy or policy!=entry.get('policy') or name.casefold() in names:
            raise ValueError('Disallowed or duplicate package path')
        names.add(name.casefold())
        item=safe_path(payload,name)
        if not item.is_file() or fingerprint(item)!={'sha256':entry['sha256'],'size':entry['size']}:
            raise ValueError('Package file integrity failed: '+name)
        found[name]=entry
    if not {'dualsky.py','python/python.exe','web/index.html','decoder/dump1090-dualsky.exe'}.issubset(found):
        raise ValueError('Incomplete payload')
    if set(dict(tree_entries(payload)))!=set(found)|{MANIFEST}:raise ValueError('Unexpected payload files')
    found[MANIFEST]={'path':MANIFEST,'policy':'replace',**fingerprint(path)}
    if sum(x['size'] for x in found.values())>512*1024**2:raise ValueError('Unpacked update exceeds size limit')
    return doc['version'],found

def build_payload(stage,out,tag):
    if version(tag) is None or out.exists():raise ValueError('Invalid payload destination/version')
    out.mkdir()
    entries=[]
    for name,_ in tree_entries(stage):
        policy=managed(name)
        if not policy or name==MANIFEST:continue
        src=stage/name;dst=out/name;dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(src,dst)
        entries.append({'path':name,'policy':policy,**fingerprint(dst)})
    atomic_private(out/MANIFEST,{'format':1,'version':tag,'files':entries})
    read_package(out)

def copy_atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(prefix='.dualsky-update-',dir=dst.parent)
    try:
        with os.fdopen(fd,'wb') as out, src.open('rb') as inp:
            shutil.copyfileobj(inp,out,1024*1024);out.flush();os.fsync(out.fileno())
        # ReplaceFileW preserves existing Windows file ACLs; newly created
        # files inherit the existing parent directory's ACL.
        if os.name=='nt' and dst.exists():
            import ctypes
            from ctypes import wintypes
            fn=ctypes.WinDLL('kernel32',use_last_error=True).ReplaceFileW
            fn.argtypes=[wintypes.LPCWSTR,wintypes.LPCWSTR,wintypes.LPCWSTR,wintypes.DWORD,ctypes.c_void_p,ctypes.c_void_p]
            fn.restype=wintypes.BOOL
            if not fn(str(dst),temp,None,0,None,None):raise ctypes.WinError(ctypes.get_last_error())
        else:os.replace(temp,dst)
    finally:Path(temp).unlink(missing_ok=True)

def same_or_below(p,parent):
    return p==parent or p.is_relative_to(parent)

def verify_layout(root,data,tx):
    for p in (root,data,tx):
        if not p.is_absolute() or str(p).startswith(('\\\\','//')):raise ValueError('Use absolute local paths')
        # Do not silently resolve an indirect path.
        for parent in [*reversed(p.parents),p]:
            if os.path.lexists(parent):assert_regular(parent)
    if same_or_below(tx,root) or same_or_below(tx,data) or same_or_below(root,tx) or same_or_below(data,tx):
        raise ValueError('Transaction must be outside both installation and data directories')
    if same_or_below(root,data):raise ValueError('Data directory cannot contain the installation')
    if not (root/'dualsky.py').is_file() or not data.is_dir():raise ValueError('Installation/data directory missing')

def installed_version(root):
    s=(root/'dualsky.py').read_text(encoding='utf-8')
    m=re.search(r'^VERSION\s*=\s*["\']([^"\']+)["\']\s*$',s,re.M)
    if not m or version(m[1]) is None:raise ValueError('Cannot determine installed version')
    return m[1]

def snapshot(src,dest,entries):
    dest.mkdir(parents=True,exist_ok=False)
    result={}
    for name,size in entries:
        obj=safe_path(src,name);dst=safe_path(dest,name)
        if obj.stat().st_size!=size:raise RuntimeError('Source changed during backup: '+name)
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(obj,dst)
        value=fingerprint(dst)
        if value['size']!=size or fingerprint(obj)!=value:raise RuntimeError('Backup verification failed: '+name)
        result[name]=value
    return result

def verify_snapshot(src,records):
    for name,value in records.items():
        obj=safe_path(src,name)
        if not obj.is_file() or fingerprint(obj)!=value:raise RuntimeError('Backup damaged: '+name)

def journal(tx,doc,state):
    doc.update(state=state,updated=int(time.time()))
    atomic_private(tx/JOURNAL,doc)

def rollback_locked(root,data,tx,doc):
    """Idempotent exact rollback of touched program files only."""
    if doc['root']!=str(root) or doc['data']!=str(data):raise ValueError('Transaction belongs to another installation')
    changes=doc['changes'];backup=tx/'original-install'
    # Verify every original file prior to touching any target. Fail closed
    # if a later manual change would be clobbered.
    for name,ch in changes.items():
        if not managed(name):raise ValueError('Invalid rollback path')
        old=ch['old'];obj=safe_path(root,name)
        if old is not None and fingerprint(safe_path(backup,name))!=old:raise RuntimeError('Rollback backup corrupted: '+name)
        if obj.exists() and fingerprint(obj) not in (old,ch['new']):
            raise RuntimeError('Program file changed since update: '+name)
    journal(tx,doc,'rolling_back')
    atomic_private(data/MARKER,{'transaction':str(tx),'state':'rolling_back'})
    for name,ch in changes.items():
        obj=safe_path(root,name)
        if ch['old'] is None:
            if obj.exists():obj.unlink()
        elif not obj.exists() or fingerprint(obj)!=ch['old']:
            copy_atomic(safe_path(backup,name),obj)
        if ch['old'] is not None and fingerprint(obj)!=ch['old']:raise RuntimeError('Rollback verification failed: '+name)
    journal(tx,doc,'rolled_back')
    (data/MARKER).unlink(missing_ok=True)

def apply_payload(root,data,config,tx,payload,expected,probe):
    """Internal testable core. Only the signed CLI may extract a real package."""
    verify_layout(root,data,tx)
    new,files=read_package(payload);old=installed_version(root)
    if version(new)!=version(expected) or version(new)<=version(old):raise ValueError('Unexpected version or downgrade')
    if not (same_or_below(config,root) or same_or_below(config,data)) or not config.is_file():
        raise ValueError('Configuration must be inside the installation or data directory')
    # Must never replace the selected data directory or config, even with an
    # unusual choice such as a directory inside web/.
    for name in files:
        dest=safe_path(root,name)
        if dest==config or same_or_below(dest,data) or same_or_below(data,dest):raise ValueError('Payload overlaps receiver data/configuration')
    with instance_guard(data,allow_update=True):
        if (data/MARKER).exists():raise RuntimeError('An earlier update requires recovery')
        if (tx/JOURNAL).exists():raise RuntimeError('Transaction directory already used')
        entries=tree_entries(root,skip=(data,)) if same_or_below(data,root) else tree_entries(root)
        data_entries=tree_entries(data,skip=(data/'instance.lock',))
        needed=sum(x[1] for x in entries+data_entries)
        # 256 MiB free reserve in addition to full verified backup.
        if shutil.disk_usage(tx).free<needed+256*1024**2:raise OSError('Insufficient free space for verified private backup')
        if shutil.disk_usage(root).free<sum(x['size'] for x in files.values())+128*1024**2:raise OSError('Insufficient space for program update')
        original=snapshot(root,tx/'original-install',entries)
        original_data=snapshot(data,tx/'original-data',data_entries)
        changes={}
        previous_manifest=root/MANIFEST
        prior_paths=None
        if previous_manifest.exists():
            prior=json.loads(previous_manifest.read_text(encoding='utf-8'))
            if prior.get('format')!=1 or not isinstance(prior.get('files'),list):raise ValueError('Invalid previous package manifest')
            prior_paths={item['path'].casefold() for item in prior['files']}|{MANIFEST.casefold()}
        for name,entry in files.items():
            target=safe_path(root,name)
            if target.exists() and entry['policy']=='keep':continue
            if target.exists() and prior_paths is not None and name.casefold() not in prior_paths:
                raise RuntimeError('New package file conflicts with an unmanaged local file: '+name)
            newfp={'sha256':entry['sha256'],'size':entry['size']}
            prev=original.get(name)
            if prev==newfp:continue
            if target.exists() and prev is None:raise RuntimeError('Target not present in verified backup: '+name)
            changes[name]={'old':prev,'new':newfp}
        if shutil.disk_usage(root).free<sum(x['size'] for x in files.values())+128*1024**2:
            raise OSError('Not enough free space after backup; no program files changed')
        doc={'format':1,'root':str(root),'data':str(data),'config':str(config),
             'previous':old,'target':new,'changes':changes,'install_backup':original,'data_backup':original_data}
        journal(tx,doc,'prepared')
        # Marker persists across power loss; new manager fails closed until
        # the transaction is committed or locally rolled back.
        atomic_private(data/MARKER,{'transaction':str(tx),'state':'applying'})
        journal(tx,doc,'applying')
        try:
            for name,ch in changes.items():
                obj=safe_path(root,name)
                if (fingerprint(obj) if obj.exists() else None)!=ch['old']:raise RuntimeError('Target changed before update: '+name)
                copy_atomic(safe_path(payload,name),obj)
                if fingerprint(obj)!=ch['new']:raise RuntimeError('Write verification failed: '+name)
            probe(root,config,new)
            # Verify every data and non-replaced original file stays intact.
            for name,fp in original.items():
                if name not in changes and fingerprint(safe_path(root,name))!=fp:
                    raise RuntimeError('Unexpected change to preserved install file: '+name)
            for name,fp in original_data.items():
                if fingerprint(safe_path(data,name))!=fp:raise RuntimeError('Unexpected change to receiver data: '+name)
            journal(tx,doc,'committed')
            (data/MARKER).unlink()
        except BaseException:
            journal(tx,doc,'rollback_required')
            rollback_locked(root,data,tx,doc)
            raise
        return doc

def rollback(root,data,tx):
    verify_layout(root,data,tx)
    with instance_guard(data,allow_update=True):
        doc=json.loads((tx/JOURNAL).read_text(encoding='utf-8'))
        if doc['state'] not in ('prepared','applying','rollback_required','rolling_back','committed','rolled_back'):
            raise RuntimeError('Unknown transaction state')
        if doc['state']=='committed':
            # After normal reception resumes, data may no longer be compatible
            # with old binaries. Never rewind a running history automatically.
            if set(dict(tree_entries(data,skip=(data/'instance.lock',data/MARKER))))!=set(doc['data_backup']):
                raise RuntimeError('Receiver data changed after update. Keep new data; restore the private snapshot separately.')
            try:verify_snapshot(data,doc['data_backup'])
            except (RuntimeError,OSError) as exc:raise RuntimeError('Receiver data changed after update. Keep new data; restore the private snapshot separately.') from exc
        if (data/MARKER).exists():
            marker=json.loads((data/MARKER).read_text(encoding='utf-8'))
            if marker.get('transaction')!=str(tx):raise RuntimeError('Different update transaction owns this data directory')
        rollback_locked(root,data,tx,doc)

def powershell():
    # Use the calling PowerShell 7 runtime. Launching Windows PowerShell 5.1
    # with inherited PS7 module paths can break Get-Acl and signature cmdlets.
    if os.name!='nt':raise RuntimeError('Windows PowerShell 7 required')
    raw=os.environ.get('DUALSKY_PWSH')
    if not raw:raise RuntimeError('Use Apply-DualSkyUpdate.ps1 from PowerShell 7')
    exe=Path(raw)
    if not exe.is_absolute() or exe.name.lower()!='pwsh.exe' or not exe.is_file():raise RuntimeError('Invalid PowerShell 7 runtime')
    assert_regular(exe)
    return exe

def verify_publisher(package,pin):
    if os.name!='nt':raise RuntimeError('Authenticode verification requires Windows')
    if not isinstance(pin,str) or not SHA.fullmatch(pin.lower()):raise ValueError('Provide independently trusted SHA-256 signer certificate fingerprint')
    # Env values are data, never interpolated into commands.
    env={**os.environ,'DUALSKY_PACKAGE':str(package),'DUALSKY_SIGNER':pin.upper()}
    ps=powershell()
    script="""$ErrorActionPreference='Stop'; $s=Get-AuthenticodeSignature -LiteralPath $env:DUALSKY_PACKAGE;
if ($s.Status -ne 'Valid' -or !$s.SignerCertificate) { throw 'No valid Windows-trusted Authenticode signature' };
$h=[Security.Cryptography.SHA256]::Create(); try { $pin=([BitConverter]::ToString($h.ComputeHash($s.SignerCertificate.RawData))).Replace('-','') } finally { $h.Dispose() };
if ($pin -cne $env:DUALSKY_SIGNER) { throw 'Publisher certificate pin mismatch' }"""
    subprocess.run([str(ps),'-NoProfile','-NonInteractive','-Command',script],env=env,check=True,timeout=30)

def assert_private_transaction(tx):
    if os.name!='nt':raise RuntimeError('Windows required')
    env={**os.environ,'DUALSKY_TX':str(tx)}
    ps=powershell()
    script="""$ErrorActionPreference='Stop'; $a=Get-Acl -LiteralPath $env:DUALSKY_TX;
$me=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value;
$allowed=@($me,'S-1-5-18','S-1-5-32-544');
if (!$a.AreAccessRulesProtected) { throw 'Transaction ACL must be private and not inherited' };
foreach ($r in $a.Access) { if ($r.AccessControlType -eq 'Allow') {
  $sid=$r.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value;
  if ($sid -notin $allowed) { throw 'Unexpected transaction access grant' }
}}"""
    subprocess.run([str(ps),'-NoProfile','-NonInteractive','-Command',script],env=env,check=True,timeout=30)

def assert_windows_stopped():
    if os.name!='nt':raise RuntimeError('Apply/rollback require a Windows installation')
    ps=powershell()
    script=r"""$ErrorActionPreference='Stop'; $svc=Get-CimInstance Win32_Service -Filter "Name='DualSky'";
if ($svc -and ($svc.State -ne 'Stopped' -or $svc.StartMode -ne 'Disabled')) { throw 'Stop and temporarily disable DualSky service startup first' };
$p=Get-CimInstance Win32_Process | Where-Object {$_.Name -match '^(python|pythonw|py)\.exe$' -and $_.CommandLine -match '(dualsky|service_host)\.py'};
if ($p) { throw 'Stop all receiver manager processes first' }"""
    subprocess.run([str(ps),'-NoProfile','-NonInteractive','-Command',script],check=True,timeout=30)

def probe_install(root,config,new):
    if version(installed_version(root))!=version(new):raise RuntimeError('Installed version does not match payload')
    py=root/'python/python.exe'
    # Network-only decoder probe: no SDR opened and no data directory writes.
    subprocess.run([str(py),'-B',str(root/'dualsky.py'),'--config',str(config),'--probe','--no-browser'],
                   cwd=root,check=True,timeout=90)

def signed_apply(root,data,config,tx,manifest,pin):
    assert_windows_stopped();verify_layout(root,data,tx);assert_private_transaction(tx)
    if tx.exists() and (tx/JOURNAL).exists():raise RuntimeError('Transaction already used')
    assert_regular(manifest)
    if manifest.parent!=data/'update-staging' or manifest.stat().st_size>32768:raise ValueError('Select canonical metadata from update-staging')
    meta=json.loads(manifest.read_text(encoding='utf-8'))
    validate_asset(meta,kind='Update')
    if manifest.name!=meta['name']+'.json':raise ValueError('Staging metadata name mismatch')
    if version(meta['tag'])<=version(installed_version(root)):raise ValueError('Update is not newer than installed version')
    source=safe_path(manifest.parent,meta['name'])
    # Verify a private copy, then execute only that copy. The operator-protected
    # transaction folder must not be writable by the receiver service account.
    if shutil.disk_usage(tx).free<meta['size']+768*1024**2:raise OSError('Insufficient free space to extract and verify update payload')
    local=tx/'verified-bundle.exe'
    if local.exists():raise RuntimeError('Transaction directory already used')
    if not source.is_file() or source.stat().st_size!=meta['size']:raise ValueError('Staged bundle size mismatch')
    shutil.copy2(source,local)
    if fingerprint(local)!={'sha256':meta['sha256'],'size':meta['size']}:raise ValueError('Staged bundle digest mismatch')
    verify_publisher(local,pin)
    payload=tx/'payload'
    if payload.exists():raise RuntimeError('Payload directory already exists')
    # Dedicated extract-only Inno package; no services, registry, shortcuts,
    # drivers or post-install process. It never targets the live installation.
    subprocess.run([str(local),'/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-','/DIR='+str(payload)],
                   cwd=tx,check=True,timeout=180)
    assert_windows_stopped()
    return apply_payload(root,data,config,tx,payload,meta['tag'],probe_install)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='command',required=True)
    b=sub.add_parser('build-payload');b.add_argument('stage',type=Path);b.add_argument('out',type=Path);b.add_argument('version')
    for command in ('apply','rollback'):
        a=sub.add_parser(command)
        for key in ('root','data','transaction'):a.add_argument('--'+key,required=True,type=Path)
        if command=='apply':
            a.add_argument('--config',required=True,type=Path);a.add_argument('--manifest',required=True,type=Path);a.add_argument('--signer',required=True)
        a.add_argument('--confirm',action='store_true',required=True,help='Explicit local maintenance authorization.')
    a=p.parse_args()
    if a.command=='build-payload':build_payload(a.stage,a.out,a.version);return
    if a.command=='apply':
        print('Creating private offline backup, verifying and applying signed update.',flush=True)
        doc=signed_apply(a.root,a.data,a.config,a.transaction,a.manifest,a.signer)
        print('Committed: '+doc['target']+'. Restart manually and verify live reception.')
    else:
        assert_windows_stopped();assert_private_transaction(a.transaction);rollback(a.root,a.data,a.transaction);print('Rollback verified. Restart manually.')

if __name__=='__main__':
    try:main()
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,subprocess.SubprocessError) as e:
        print('Update refused or failed: '+str(e),file=sys.stderr);sys.exit(1)
