"""Canonical public GitHub release discovery and verified, non-executing staging.

An unsigned prototype is never installed automatically. A SHA256 digest from
GitHub verifies transfer integrity, not a trusted publisher signature.
"""
from __future__ import annotations
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import ssl
import tempfile
import threading
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request
from admin_auth import atomic_private

REPO='Memeverze/DualSky'
API='/repos/'+REPO+'/releases?per_page=50'
MAX_JSON=4*1024*1024
MAX_INSTALLER=100*1024*1024
VERSION_RE=re.compile(r'v?(\d{1,5}\.\d{1,5}\.\d{1,5}(?:\.\d{1,5})?)(?:-(alpha|beta|rc|prototype)(?:\.(\d{1,5}))?)?\Z')
STAGE={'alpha':0,'beta':1,'rc':2,'prototype':3,None:4}
SHA=re.compile(r'sha256:([0-9a-f]{64})\Z')

def version(value):
    if not isinstance(value,str):return None
    m=VERSION_RE.fullmatch(value)
    if not m:return None
    core=m.group(1);parts=tuple(map(int,core.split('.')))
    return (*parts,*([0]*(4-len(parts))),STAGE[m.group(2)],int(m.group(3) or 0))

def asset_name(tag,kind='Setup'):
    m=VERSION_RE.fullmatch(tag) if isinstance(tag,str) else None
    if not m or kind not in ('Setup','Update'):raise ValueError('Invalid release version or asset type')
    stage=m.group(2)
    suffix=('-'+stage.title()+('.'+m.group(3) if m.group(3) else '')) if stage else ''
    return 'DualSky-'+m.group(1)+suffix+'-'+kind+'-x64.exe'

def validate_asset(asset,kind=None):
    tag=asset['tag'];name=asset['name']
    kinds=(kind,) if kind else ('Setup','Update')
    if name not in [asset_name(tag,k) for k in kinds] or asset['url']!=f'https://github.com/{REPO}/releases/download/{tag}/{name}' or not isinstance(asset.get('sha256'),str) or not re.fullmatch(r'[0-9a-f]{64}',asset['sha256']) or type(asset.get('size')) is not int or not 0<asset['size']<=MAX_INSTALLER:
        raise ValueError('No verified canonical release asset available.')
    return asset

def release_asset(rel,tag,kind):
    name=asset_name(tag,kind)
    if not isinstance(rel.get('assets'),list):return None
    matches=[a for a in rel['assets'] if isinstance(a,dict) and a.get('name')==name]
    if len(matches)!=1:return None
    a=matches[0];url=f'https://github.com/{REPO}/releases/download/{tag}/{name}'
    size=a.get('size');sha=a.get('digest')
    if a.get('browser_download_url')!=url or type(size) is not int or not 0<size<=MAX_INSTALLER:return None
    match=SHA.fullmatch(sha) if isinstance(sha,str) else None
    return {'tag':tag,'name':name,'size':size,'sha256':match.group(1) if match else None,'url':url}

def candidate(releases,current,channel):
    if channel not in ('stable','prototype') or version(current) is None:raise ValueError('Invalid update channel/version.')
    if not isinstance(releases,list):raise ValueError('Unexpected GitHub response.')
    choices=[]
    for rel in releases[:50]:
        if not isinstance(rel,dict) or rel.get('draft') is not False or type(rel.get('prerelease')) is not bool:continue
        tag=rel.get('tag_name');key=version(tag)
        if key is None or key<=version(current):continue
        m=VERSION_RE.fullmatch(tag);stage=m.group(2)
        if bool(stage)!=rel['prerelease'] or channel=='stable' and stage is not None:continue
        asset=release_asset(rel,tag,'Setup')
        if asset is None:continue
        update=release_asset(rel,tag,'Update')
        choices.append((key,{**asset,'transaction_asset':update,
                            'release_url':f'https://github.com/{REPO}/releases/tag/{tag}',
                            'published':str(rel.get('published_at',''))[:40],'changelog':str(rel.get('body',''))[:12000]}))
    return max(choices,key=lambda x:x[0])[1] if choices else None

def fetch_releases(etag=None):
    conn=http.client.HTTPSConnection('api.github.com',timeout=8,context=ssl.create_default_context())
    headers={'User-Agent':'DualSky-updater','Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'}
    if etag:headers['If-None-Match']=etag
    try:
        conn.request('GET',API,headers=headers)
        with conn.getresponse() as res:
            if res.status==304:return None,etag
            if res.status!=200:raise OSError(f'GitHub release API HTTP {res.status}')
            result=bytearray();deadline=time.monotonic()+20
            while len(result)<=MAX_JSON:
                if time.monotonic()>deadline:raise OSError('Release check timeout')
                chunk=res.read1(min(65536,MAX_JSON+1-len(result)))
                if not chunk:break
                result.extend(chunk)
            if len(result)>MAX_JSON:raise OSError('GitHub release response too large')
            return json.loads(result),res.getheader('ETag')
    finally:conn.close()

class AssetRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        p=urlsplit(newurl)
        if p.scheme!='https' or p.hostname not in ('release-assets.githubusercontent.com','objects.githubusercontent.com') or p.port not in (None,443) or p.username or p.password or p.fragment:
            raise OSError('Unexpected release asset redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def stage_asset(asset,directory,opener=None):
    # Revalidate caller-supplied metadata before any download.
    validate_asset(asset)
    name=asset['name'];url=asset['url']
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    filename=directory/name
    if filename.is_symlink():raise ValueError('Staged file must not be a link')
    if filename.exists() and filename.stat().st_size==asset['size']:
        with filename.open('rb') as f:
            h=hashlib.sha256()
            for chunk in iter(lambda:f.read(65536),b''):h.update(chunk)
            if h.hexdigest()==asset['sha256']:return filename
    opener=opener or build_opener(ProxyHandler({}),AssetRedirect(),HTTPSHandler(context=ssl.create_default_context()))
    fd,temp=tempfile.mkstemp(prefix='.download-',dir=directory)
    try:
        h=hashlib.sha256();total=0;deadline=time.monotonic()+180
        with os.fdopen(fd,'wb') as f, opener.open(Request(url,headers={'User-Agent':'DualSky-updater'}),timeout=10) as res:
            while True:
                if time.monotonic()>deadline:raise OSError('Installer download timed out')
                data=res.read(min(65536,asset['size']+1-total))
                if not data:break
                total+=len(data)
                if total>asset['size']:raise OSError('Installer size exceeds metadata')
                h.update(data);f.write(data)
            if total!=asset['size'] or h.hexdigest()!=asset['sha256']:raise OSError('Installer checksum or length mismatch')
            f.flush();os.fsync(f.fileno())
        os.replace(temp,filename)
        return filename
    finally:
        try:os.unlink(temp)
        except FileNotFoundError:pass

class UpdateManager:
    def __init__(self,directory,current,fetch=fetch_releases,stage=stage_asset):
        self.directory=Path(directory);self.current=current;self.fetch=fetch;self.stage=stage
        self.path=self.directory/'update-settings.json';self.lock=threading.RLock()
        self.settings={'channel':'stable','auto_download':False,'enabled':True}
        try:
            doc=json.loads(self.path.read_text())
            if doc.get('channel') in ('stable','prototype') and type(doc.get('auto_download')) is bool and type(doc.get('enabled')) is bool:self.settings=doc
        except (OSError,ValueError,TypeError):pass
        self.wake=threading.Event();self.wake.set();self.download=False;self.manual_check=False
        self.etag=None;self.cache=[];self.available=None;self.checked=None;self.error=None;self.staged=None;self.busy=False
    def selected_asset(self):
        if not self.available:return None
        update=self.available.get('transaction_asset')
        return update if update and update['sha256'] else self.available

    def info(self):
        with self.lock:
            return {'current':self.current,'settings':dict(self.settings),'available':self.available,'checked':self.checked,'error':self.error,'staged':self.staged,'busy':self.busy,
                    'automatic_install':False,'install_note':'Offline transactional helper requires a trusted publisher signature and explicit local authorization.'}
    def configure(self,settings):
        s={k:settings.get(k) for k in ('channel','auto_download','enabled')}
        if s['channel'] not in ('stable','prototype') or any(type(s[k]) is not bool for k in ('auto_download','enabled')):raise ValueError('Invalid updater settings.')
        with self.lock:
            atomic_private(self.path,s);self.settings=s
            self.available=candidate(self.cache,self.current,s['channel'])
            self.staged=None
        self.wake.set()
    def request(self,download=False):
        with self.lock:
            if download and (not self.selected_asset() or not self.selected_asset()['sha256']):raise ValueError('No verified update available.')
            self.download=bool(download);self.manual_check=not download
        self.wake.set()
    def loop(self,stop):
        next_due=0
        while not stop.wait(.5):
            with self.lock:enabled=self.settings['enabled']
            if not self.wake.is_set() and (not enabled or time.monotonic()<next_due):continue
            self.wake.clear()
            with self.lock:
                download=self.download;manual=self.manual_check;self.download=False;self.manual_check=False;self.busy=True;self.error=None
            try:
                if not enabled and not download and not manual:continue
                if not download:
                    releases,etag=self.fetch(self.etag)
                    with self.lock:
                        if releases is not None:self.cache=releases
                        self.etag=etag;self.checked=time.time()
                        self.available=candidate(self.cache,self.current,self.settings['channel'])
                        download=self.settings['auto_download']
                with self.lock:asset=self.selected_asset()
                if download and asset and asset['sha256'] and not stop.is_set():
                    path=self.stage(asset,self.directory/'update-staging')
                    # Persist only canonical asset metadata, not API response or
                    # user locations. The offline helper rechecks digest/signature.
                    metadata={k:asset[k] for k in ('tag','name','size','sha256','url')}
                    atomic_private(path.parent/(path.name+'.json'),metadata)
                    with self.lock:self.staged=path.name
            except (OSError,ValueError,KeyError,TypeError,http.client.HTTPException) as e:
                with self.lock:self.error=str(e)[:250]
            finally:
                with self.lock:self.busy=False
                next_due=time.monotonic()+6*3600
