"""Optional official ADSB.im installation hand-off.

No upstream binaries/scripts execute on Windows. Explicit local requests fetch
a release from the canonical public GitHub API; a kit contains the exact tagged
upstream script and a review/checksum guide for a separate Linux host.
"""
from __future__ import annotations
import base64
import hashlib
import http.client
import io
import json
import re
import ssl
import zipfile
from urllib.parse import quote, urlsplit
import time

REPOSITORY = 'adsbim/adsb-feeder-image'
PROJECT = 'https://github.com/' + REPOSITORY
API = '/repos/' + REPOSITORY
TAG = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z')
MAX_RESPONSE = 2*1024*1024

def api_json(path):
    # Only the canonical GitHub HTTPS API, with no caller-controlled host,
    # proxies, credentials or redirect following.
    if not path.startswith(API+'/'):raise ValueError('Invalid upstream API path')
    conn=http.client.HTTPSConnection('api.github.com',timeout=5,context=ssl.create_default_context())
    try:
        conn.request('GET',path,headers={'User-Agent':'DualSky-ADSBim-addon','Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'})
        r=conn.getresponse()
        if r.status!=200:raise OSError(f'Official ADSB.im API HTTP {r.status}')
        body=bytearray();end=time.monotonic()+10
        while True:
            if time.monotonic()>end:raise OSError('Upstream response timeout')
            chunk=r.read1(min(65536,MAX_RESPONSE+1-len(body)))
            if not chunk:break
            body.extend(chunk)
            if len(body)>MAX_RESPONSE:raise OSError('Upstream response exceeds size limit')
        data=json.loads(body)
        if not isinstance(data,dict):raise ValueError('Expected upstream JSON object')
        return data
    finally:conn.close()

def checked_release(doc):
    tag=doc.get('tag_name')
    if not isinstance(tag,str) or not TAG.fullmatch(tag) or doc.get('draft') is not False or doc.get('prerelease') is not False:
        raise ValueError('No stable tagged upstream release')
    assets=[]
    for a in (doc.get('assets') or [])[:150]:
        if not isinstance(a,dict):continue
        name=a.get('name');url=a.get('browser_download_url');size=a.get('size')
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_.+-]{1,200}',name):continue
        if not isinstance(url,str):continue
        u=urlsplit(url)
        if u.scheme!='https' or u.netloc!='github.com' or u.query or u.fragment or u.path!=f'/{REPOSITORY}/releases/download/{tag}/{name}':continue
        if type(size) is not int or size<0:continue
        digest=a.get('digest')
        assets.append({'name':name,'url':url,'bytes':size,'sha256':digest[7:] if isinstance(digest,str) and re.fullmatch(r'sha256:[0-9a-f]{64}',digest) else None})
    return {'tag':tag,'published':str(doc.get('published_at',''))[:40],
            'url':PROJECT+'/releases/tag/'+quote(tag,safe=''),'assets':assets,'checked':time.time()}

def latest(fetch=api_json):
    return checked_release(fetch(API+'/releases/latest'))

def fetch_blob(path,tag,fetch=api_json):
    if not TAG.fullmatch(tag) or path not in ('src/tools/app-install.sh','LICENSE','COPYING'):raise ValueError('Invalid tagged source path')
    data=fetch(API+'/contents/'+path+'?ref='+quote(tag,safe=''))
    if data.get('type')!='file' or data.get('encoding')!='base64':raise ValueError('Upstream did not return a regular source file')
    raw=base64.b64decode(''.join(data.get('content','').split()),validate=True)
    if not 0<len(raw)<=256*1024 or data.get('size')!=len(raw):raise ValueError('Unexpected upstream file size')
    # Git blob integrity (not an independent signature); also give a SHA256
    # checksum for transport from Windows to the Linux VM.
    checksum=hashlib.sha1(f'blob {len(raw)}\0'.encode()+raw,usedforsecurity=False).hexdigest()
    if data.get('sha')!=checksum:raise ValueError('Upstream Git blob mismatch')
    return raw,checksum

def make_kit(release,fetch=api_json):
    tag=release['tag']
    if not TAG.fullmatch(tag):raise ValueError('Invalid release tag')
    raw,blob=fetch_blob('src/tools/app-install.sh',tag,fetch)
    if not raw.startswith(b'#!/bin/bash'):raise ValueError('Unexpected upstream installer type')
    digest=hashlib.sha256(raw).hexdigest()
    license_data=None
    for name in ('LICENSE','COPYING'):
        try:license_data=fetch_blob(name,tag,fetch)[0];break
        except (OSError,ValueError):continue
    # No launcher that executes the code automatically, and no secrets or
    # host-specific settings inside the archive.
    guide=f"""ADSB.im official-source add-on installation kit
Upstream release: {tag}
Project: {PROJECT}
Release: {release['url']}
Source: {PROJECT}/blob/{tag}/src/tools/app-install.sh
Git blob: {blob}
Script SHA256: {digest}

This is the unmodified tagged upstream installer. DualSky has not executed it.
Use a NEW supported Debian-based Linux host or VM only. If /opt/adsb already
exists, use the existing feeder and its own System/Management update controls;
do not reinstall it. Back up the existing system first. ADSB.im manages its
own Docker stack, updates, aggregator accounts and keys.

On your new Linux host, extract this kit, read the script and upstream
documentation (https://adsb.im/home), and verify the transfer:

  sha256sum -c SHA256SUMS.txt

After reviewing the upstream script and confirming dependencies, explicitly
run: sudo bash ./app-install.sh -t {tag}

The script can download dependencies and change system services as root.
The Git blob check and SHA256 transfer hash are not a signature or security
audit. ADSB.im may fetch other upstream components during installation.

Open ADSB.im's setup interface (usually http://<feeder-ip>:1099).
Configure a network Beast source pointing at DualSky TCP 30005 (combined
ADS-B); keep MLAT on the separately elected single-clock TCP 30035. Do not
pass DualSky's physical USB receivers through to the feeder VM. Do not feed
the combined multi-clock output to an MLAT client. Configure provider accounts
and MLAT in the official UI; do not run a duplicate MLAT client for the same
identity. Enable the optional add-on in DualSky and enter its tar1090 base URL.
"""
    f=io.BytesIO()
    with zipfile.ZipFile(f,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('app-install.sh',raw)
        z.writestr('SHA256SUMS.txt',digest+'  app-install.sh\n')
        z.writestr('README.txt',guide)
        if license_data:z.writestr('UPSTREAM-LICENSE.txt',license_data)
    return f.getvalue()
