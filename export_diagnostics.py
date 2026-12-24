"""Create a review bundle. Stop DualSky for a fully sealed 24-hour capture."""
import argparse
import datetime
import json
import os
import sqlite3
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

ROOT=Path(__file__).resolve().parent

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--hours',type=float,default=24,help='Capture hours to include, 0 = summary only (14-day history still included)')
    ap.add_argument('--output',type=Path,default=None)
    ap.add_argument('--omit-config',action='store_true',help='Do not include config.json; telemetry may still contain station settings')
    ap.add_argument('--data-dir',type=Path,help='Local data path (or DUALSKY_DATA_DIR)')
    ap.add_argument('--include-candidates',action='store_true',help='Include sealed sampled candidate research files (potentially large)')
    args=ap.parse_args()
    if not 0<=args.hours<=24:ap.error('hours must be between 0 and 24')
    data=Path(args.data_dir or os.environ.get('DUALSKY_DATA_DIR') or ROOT/'data').expanduser().resolve()
    if not data.is_dir():ap.error('No live data folder exists yet')
    out=args.output or ROOT/f'DualSky-review-{datetime.datetime.now():%Y%m%d-%H%M%S}.zip'
    now=time.time(); cut=now-args.hours*3600
    captured=[];incomplete=[]
    with tempfile.TemporaryDirectory() as tmp:
        dbcopy=Path(tmp)/'history.sqlite3'
        db=data/'history.sqlite3'
        if db.exists():
            with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=10)) as src, closing(sqlite3.connect(dbcopy)) as dst:
                src.backup(dst)
                with dst:
                    dst.execute('DELETE FROM samples WHERE ts < ?',(now-14*86400,))
                dst.execute('VACUUM')
        with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as z:
            if dbcopy.exists():z.write(dbcopy,'data/history.sqlite3')
            if not args.omit_config:z.write(ROOT/'config.json','config.json')
            for rx in ('rx0','rx1'):
                for f in (data/rx).glob('*.log'):
                    if f.is_file():z.write(f,f'data/{rx}/{f.name}')
            if args.hours:
                for f in sorted((data/'capture').glob('*')):
                    try:start=int(f.name.split('-')[0])
                    except ValueError:continue
                    if start+300<cut:continue
                    if f.name.endswith('.partial'):
                        incomplete.append(f.name);continue
                    if not f.name.endswith(('.dsc.gz','.events.jsonl.gz')):continue
                    try:
                        z.write(f,'data/capture/'+f.name,compress_type=zipfile.ZIP_STORED)
                        captured.append(f.name)
                    except FileNotFoundError:incomplete.append(f.name+' (rotated during export)')
            candidate_files=[]
            if args.include_candidates and args.hours:
                for f in sorted((data/'candidates').glob('*.jsonl.gz')):
                    if f.stat().st_mtime<cut:continue
                    try:
                        z.write(f,'data/candidates/'+f.name,compress_type=zipfile.ZIP_STORED)
                        candidate_files.append(f.name)
                    except FileNotFoundError:incomplete.append(f.name+' (rotated during export)')
            manifest={'format':'DualSky 1.4.2 prototype review','export_utc':now,'requested_capture_hours':args.hours,
                      'history_hours':336,'included_capture_files':captured,'included_candidate_files':candidate_files,'incomplete_or_skipped':incomplete,
                      'notes':['Stop DualSky first to seal active segments and ensure the final minutes are included.',
                               'Record flags: 0 ingress, 1 merged output, 3 merged output with matched duplicate. All other profiles/recording gaps indicated by telemetry.',
                               'Capture contains aircraft traffic, receiver configuration including site coordinates, and timestamps. Share only if intended.',
                               'Primary capture contains only decoder-exposed Beast frames subject to gaps and disk space. Optional candidate files contain sampled rejected data and shadow research, never feeder output.']}
            z.writestr('manifest.json',json.dumps(manifest,indent=2))
            z.write(ROOT/'capture.py','tools/capture.py');z.write(ROOT/'beast.py','tools/beast.py')
            z.write(ROOT/'capture_to_csv.py','tools/capture_to_csv.py')
    print(f'Exported {out} ({out.stat().st_size/1024**2:.1f} MiB), {len(captured)} sealed capture files')
    if incomplete:print(f'WARNING: {len(incomplete)} partial/skipped segments. Stop DualSky and export again for the latest sealed data.')

if __name__=='__main__':main()
