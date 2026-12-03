"""Create an encrypted restic snapshot, or restore and compare its DB and spool."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from scripts.verify_v2_backup import dump, restore


def hashes(root):
    result = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError('Unexpected spool symlink')
        if path.is_file():
            with path.open('rb') as stream:
                result[str(path.relative_to(root))] = hashlib.file_digest(stream,'sha256').hexdigest()
    return result


def backup(stage, spool):
    if not spool.is_dir():
        raise ValueError('Spool directory is missing')
    before = hashes(spool)
    tables = dump(stage/'v2.dump')
    shutil.copytree(spool, stage/'spool')
    if not before == hashes(stage/'spool') == hashes(spool):
        raise RuntimeError('Spool changed during dump; retry')
    (stage/'manifest.json').write_text(json.dumps({'tables':tables,'spool':before}))
    logs = subprocess.check_output(['restic','backup','--json','--tag','jeju-v2',
                                    'v2.dump','manifest.json','spool'], cwd=stage, text=True)
    return next(row['snapshot_id'] for row in map(json.loads,logs.splitlines()) if 'snapshot_id' in row)


def drill(stage, snapshot):
    subprocess.run(['restic','restore',snapshot,'--target',str(stage),'--verify'],check=True)
    manifest = json.loads((stage/'manifest.json').read_text())
    if hashes(stage/'spool') != manifest['spool'] or restore(stage/'v2.dump') != manifest['tables']:
        raise RuntimeError('Restored data differs from the captured snapshot')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action',required=True)
    create = sub.add_parser('backup')
    create.add_argument('spool',type=Path)
    create.add_argument('--marker',type=Path,required=True)
    sub.add_parser('drill').add_argument('snapshot')
    retention = sub.add_parser('retention')
    retention.add_argument('--apply',action='store_true')
    args = parser.parse_args()
    if args.action == 'retention':
        command = ['restic','forget','--tag','jeju-v2','--group-by','host,tags',
                   '--keep-daily','7','--keep-weekly','4','--keep-monthly','12']
        subprocess.run(command + (['--prune'] if args.apply else ['--dry-run']), check=True)
        return
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as directory:
        if args.action == 'drill':
            drill(Path(directory), args.snapshot)
        else:
            started = time.time()
            snapshot = backup(Path(directory),args.spool)
            # Verify the uploaded snapshot exists before advertising backup freshness.
            subprocess.run(['restic','cat','snapshot',snapshot],stdout=subprocess.DEVNULL,check=True)
            args.marker.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w',dir=args.marker.parent,delete=False) as f:
                f.write(str(started))
            os.replace(f.name,args.marker)
            print(snapshot)


if __name__=='__main__':
    main()
