"""Explicit registry download from the tar1090-db project; no automatic network requests."""
import csv
import gzip
import os
import re
import tempfile
import urllib.request
from pathlib import Path

URL='https://github.com/wiedehopf/tar1090-db/raw/refs/heads/csv/aircraft.csv.gz'
ROOT=Path(__file__).resolve().parent
ICAO=re.compile(r'^[0-9a-fA-F]{6}$')

def convert(source,target):
    count=0
    with gzip.open(source,'rt',encoding='utf-8',errors='replace') as rows, open(target,'w',encoding='utf-8',newline='') as out:
        writer=csv.writer(out)
        writer.writerow(['icao','registration','type','operator'])
        for line in rows:
            # Upstream readsb parses semicolon-delimited ICAO, registration,
            # type, flags, long type, year, and owner/operator in that order.
            fields=line.rstrip('\r\n').split(';')
            if len(fields)>=3 and ICAO.fullmatch(fields[0]):
                writer.writerow([fields[0].lower(),fields[1],fields[2],fields[6] if len(fields)>6 else ''])
                count+=1
    if not count:raise ValueError('No valid aircraft registry rows; original registry preserved.')
    return count

def main():
    target=ROOT/'aircraft_registry.csv'
    print('Downloading optional registration/type database from tar1090-db...')
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        archive=Path(tmp)/'aircraft.csv.gz';converted=Path(tmp)/'aircraft_registry.csv'
        with urllib.request.urlopen(URL,timeout=30) as response, archive.open('wb') as f:
            total=0
            while True:
                data=response.read(1024*1024)
                if not data:break
                total+=len(data)
                if total>64*1024*1024:raise ValueError('Registry download larger than safety limit (64 MiB)')
                f.write(data)
        count=convert(archive,converted)
        os.replace(converted,target)
    print(f'Registry updated: {count} aircraft. DualSky reloads it automatically within 60 seconds.')

if __name__=='__main__':main()
