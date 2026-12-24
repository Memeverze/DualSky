"""Generate a private MLAT-only Ultrafeeder Compose project from YOUR ADSB.im backup.

No container is installed or started, no credentials are printed, and no
existing feeder config is modified. Disable original MLAT clients before use.
"""
import argparse
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import uuid
import zipfile

IMAGE='ghcr.io/sdr-enthusiasts/docker-adsb-ultrafeeder:latest'

def one(d,key):
    v=d.get(key)
    return v[0] if isinstance(v,list) and v else v

def parse_backup(path):
    # Read only the known root file. Never extract arbitrary archive entries.
    with zipfile.ZipFile(path) as z:
        info=z.getinfo('config.json')
        if info.file_size>4*1024*1024:raise ValueError('Unexpectedly large configuration')
        return json.loads(z.read(info))

def host_name(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9.-]{1,253}',value):
        raise ValueError('Invalid host (use IPv4/LAN hostname)')
    return value

def port_num(value):
    n=int(value)
    if not 1<=n<=65535:raise ValueError('Invalid port')
    return n

def make_compose(d,receiver,mlat_port,adsb_port,map_bind,map_port):
    receiver=host_name(receiver)
    mlat_port=port_num(mlat_port);adsb_port=port_num(adsb_port)
    if mlat_port==adsb_port:raise ValueError('MLAT input cannot be combined ADS-B input')
    map_port=port_num(map_port)
    # Never implicitly expose an admin/map endpoint on all interfaces.
    bind=ipaddress.IPv4Address(map_bind)
    if bind.is_unspecified or not (bind.is_private or bind.is_loopback):
        raise ValueError('Map bind must be a specific private IPv4 or 127.0.0.1')
    lat=float(one(d,'FEEDER_LAT'));lon=float(one(d,'FEEDER_LONG'));alt=float(one(d,'FEEDER_ALT_M'))
    if not all(map(math.isfinite,(lat,lon,alt))) or not -90<=lat<=90 or not -180<=lon<=180 or not -500<=alt<=9000:
        raise ValueError('Invalid antenna coordinate/altitude in backup; correct it before enrollment')
    station=one(d,'MLAT_SITE_NAME_SANITIZED') or one(d,'MLAT_SITE_NAME')
    if not isinstance(station,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',station):
        raise ValueError('Backup has an invalid MLAT station name')
    raw=one(d,'FEEDER_ULTRAFEEDER_CONFIG') or ''
    connections=[f'adsb,{receiver},{adsb_port},beast_in']
    seen=set()
    for entry in raw.split(';'):
        parts=entry.strip().split(',')
        if parts[0]!='mlat':continue
        if len(parts)<4:raise ValueError('Missing MLAT identity in backup')
        host=host_name(parts[1]);port=port_num(parts[2])
        if (host,port) in seen:raise ValueError('Duplicate MLAT destination in backup')
        found=[a[5:] for a in parts[3:] if a.startswith('uuid=')]
        if len(found)!=1:raise ValueError('Destination needs exactly one explicit UUID')
        identity=str(uuid.UUID(found[0]))
        return_port=39000+len(seen)
        connections.append(f'mlat,{host},{port},{return_port},uuid={identity},input_connect={receiver}:{mlat_port},input_type=dump1090')
        seen.add((host,port))
    if not seen:raise ValueError('No configured MLAT destinations in backup')
    if len(seen)>29:raise ValueError('More than 29 destination clients; split carefully to stay within DualSky fanout limit')
    # Local readsb map may consume the combined stream. No ADS-B outbound
    # connection is added; all mlat clients use the selected direct port.
    env={'TZ':'Europe/Oslo','LAT':str(lat),'LONG':str(lon),'ALT':f'{alt}m',
         'MLAT_USER':station,'ULTRAFEEDER_CONFIG':';'.join(connections),
         'TAR1090_PAGETITLE':'DualSky MLAT','TAR1090_ENABLE_AC_DB':'true',
         'TAR1090_DEFAULTCENTERLAT':str(lat),'TAR1090_DEFAULTCENTERLON':str(lon),
         'ADSBX_STATS':'disabled','MLATHUB_DISABLE':'false'}
    return {'services':{'dualsky-mlat':{'image':IMAGE,'restart':'unless-stopped',
            'environment':env,'ports':[f'{bind}:{map_port}:80'],
            'tmpfs':['/run:exec,size=128M','/tmp:size=64M','/var/log:size=32M'],
            'volumes':['dualsky_mlat_history:/var/globe_history','dualsky_mlat_graphs:/var/lib/collectd']}},
            'volumes':{'dualsky_mlat_history':{},'dualsky_mlat_graphs':{}}},len(seen)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('backup',type=Path,help='Original ADSB.im configuration-only .backup')
    p.add_argument('--receiver',default='10.0.0.45',help='Windows DualSky IPv4 or hostname')
    p.add_argument('--mlat-port',default=30035,type=int)
    p.add_argument('--adsb-port',default=30005,type=int)
    p.add_argument('--map-bind',default='127.0.0.1',help='Specific private IP of Linux VM (or loopback)')
    p.add_argument('--map-port',default=1091,type=int)
    p.add_argument('--output',type=Path,default=Path('compose.mlat.json'))
    a=p.parse_args()
    doc,count=make_compose(parse_backup(a.backup),a.receiver,a.mlat_port,a.adsb_port,a.map_bind,a.map_port)
    # Exclusive create; no accidental overwrite or printing credentials.
    fd=os.open(a.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(doc,f,indent=2);f.write('\n')
    print(f'Created private {a.output} with {count} MLAT client configurations.')
    print('Review locally. Disable ALL corresponding ADSB.im MLAT clients before starting.')
    print(f'docker compose -p dualsky-mlat -f {a.output} config -q')
    print(f'docker compose -p dualsky-mlat -f {a.output} up -d')
    print('No container started by this generator.')
if __name__=='__main__':main()
