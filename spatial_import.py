"""Offline import of readsb history_N.json(.gz) snapshots as reference counts."""
import argparse
import json
from pathlib import Path
from appliance import instance_guard
from spatial import SpatialStore,validate_spatial,read_snapshot,history_sample

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--config',required=True,type=Path)
    ap.add_argument('--data-dir',required=True,type=Path)
    ap.add_argument('snapshots',nargs='+',type=Path)
    a=ap.parse_args()
    cfg=validate_spatial(json.loads(a.config.read_text(encoding='utf-8-sig')))
    if not cfg['spatial']['enabled']:raise SystemExit('Enable spatial collection before import.')
    if not a.data_dir.is_dir():raise SystemExit('Select the existing DualSky data directory.')
    files=[]
    for path in a.snapshots:
        if path.is_dir():files.extend(sorted(path.glob('history_*.json'))+sorted(path.glob('history_*.json.gz')))
        else:files.append(path)
    if not files or len(files)>5000:raise SystemExit('Provide between 1 and 5000 structured history snapshots per import.')
    counts={'imported':0,'duplicate_or_outside_retention':0,'invalid':0}
    # Same guard as manager; never write against the running production instance.
    with instance_guard(a.data_dir):
        store=SpatialStore(a.data_dir,cfg['spatial'])
        for path in files:
            try:
                sample=history_sample(cfg['site'],[r.get('device_identity') for r in cfg['receivers']],read_snapshot(path))
                counts['imported' if store.record(sample) else 'duplicate_or_outside_retention']+=1
            except (OSError,ValueError,TypeError,KeyError,OverflowError):counts['invalid']+=1
    print(json.dumps(counts,indent=2))

if __name__=='__main__':main()
