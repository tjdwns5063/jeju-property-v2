"""Inspect and manually recover stopped MOLIT journals with an explicit DB target."""
import argparse
import json
import os
from pathlib import Path
from uuid import UUID

from .molit_spool import Spool
from .molit_transactions import reconcile_run, store_month


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spool-root', required=True)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument('--list', action='store_true')
    actions.add_argument('--reconcile', metavar='RUN_UUID')
    actions.add_argument('--replay', metavar='RUN_UUID')
    args = parser.parse_args(argv)
    root = Path(args.spool_root)
    if args.list:
        if not root.is_absolute() or not root.is_dir() or root.stat().st_mode & 0o077:
            parser.error('Spool root must be an existing private absolute directory')
        for path in sorted(root.iterdir()):
            if not path.is_dir():
                continue
            try:
                run_id = UUID(path.name)
                if str(run_id) != path.name:
                    raise ValueError('Noncanonical journal directory')
                source = Spool(root, run_id)
                meta = source.read('run.json')
                status_path = path / 'status.json'
                status = source.read('status.json')['status'] if status_path.exists() else 'INTERRUPTED'
                pages = source.pages()
                print(json.dumps({'run_id': path.name, 'region': meta['region'], 'month': meta['month'],
                                  'status': status, 'fetch_complete': (path / 'fetch-complete.json').exists(),
                                  'pages': len(pages), 'incomplete_files': len(list(path.glob('.incomplete-*')))}))
            except (ValueError, KeyError, OSError) as exc:
                print(json.dumps({'run_id': path.name, 'status': 'INVALID', 'error': type(exc).__name__}))
        return 0
    dsn = os.environ.get('MOLIT_RECOVERY_DSN')
    if not dsn:
        parser.error('MOLIT_RECOVERY_DSN must explicitly identify the target database')
    import psycopg
    from psycopg.rows import dict_row
    run_id = args.reconcile or args.replay
    if not (root / str(UUID(run_id))).is_dir():
        parser.error('Journal does not exist')
    source = Spool(root, UUID(run_id))
    meta = source.read('run.json')
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        if args.reconcile:
            result = {'status': reconcile_run(conn, root, run_id), 'run_id': run_id}
        else:
            result = store_month(conn, meta['region'], meta['month'], meta['mode'], '',
                                 page_size=meta['page_size'], spool_root=root, replay_run=run_id)
        print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
