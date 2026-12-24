"""Convert .dsc.gz files into a streaming CSV for offline timing analysis."""
import argparse
import csv
from pathlib import Path
from capture import read_capture

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory',type=Path,help='Directory with .dsc.gz capture segments')
    p.add_argument('output',type=Path)
    args=p.parse_args()
    count=0
    with args.output.open('w',newline='',encoding='utf-8') as f:
        w=csv.writer(f)
        w.writerow(['session_file','utc_ns','monotonic_ns','connection_epoch','receiver','beast_type','event','beast_timestamp','signal','payload_hex'])
        for path in sorted(args.directory.glob('*.dsc.gz')):
            for utc,mono,epoch,rx,kind,flags,body in read_capture(path):
                w.writerow([path.name,utc,mono,epoch,f'RX{rx+1}',hex(kind),{0:'ingress',1:'merged',3:'merged_duplicate'}.get(flags,flags),
                            int.from_bytes(body[:6],'big'),body[6],body[7:].hex()])
                count+=1
    print(f'Wrote {count} frames to {args.output}')
if __name__=='__main__':main()
