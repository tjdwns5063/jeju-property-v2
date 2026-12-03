#!/usr/bin/env python3
"""Dump one read-only V2 snapshot and verify it in a new, offline PostgreSQL 16."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

DB = ['-U', 'jeju_v2', '-d', 'jeju_property_v2']
PSQL = ['psql', '-XqAt', '-v', 'ON_ERROR_STOP=1', *DB]
READ_ONLY = ['-e', 'PGOPTIONS=-c default_transaction_read_only=on -c timezone=UTC']
SOURCE = ['docker', 'compose', 'exec', '-T', *READ_ONLY, 'db']
# Hash complete row contents, including the actual raw bodies, in primary-key order.
TABLES = {
    'source_payload': 'id',
    'listing': 'id',
    'crawl_run': 'id',
    'listing_observation': 'run_id, listing_id',
    'transaction_source_page': 'id',
    'transaction_backfill_run': 'id',
    'transaction_month_snapshot': 'id',
    'transaction_monthly_checkpoint': 'id',
    'transaction_row': 'snapshot_id, item_ordinal',
}


def manifest(command, snapshot=None):
    sql = ['BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY']
    if snapshot:
        sql.append(f"SET TRANSACTION SNAPSHOT '{snapshot}'")
    for table, key in TABLES.items():
        sql.append(f"""
            SELECT '{table}', count(*), encode(sha256(convert_to(coalesce(string_agg(
                encode(sha256(convert_to(to_jsonb(t)::text, 'UTF8')), 'hex'),
                '' ORDER BY {key}), ''), 'UTF8')), 'hex')
            FROM v2.{table} t
        """)
    lines = subprocess.check_output(command + PSQL + ['-c', ';'.join(sql)], text=True)
    return {name: {'rows': int(count), 'sha256': digest}
            for name, count, digest in (line.split('|') for line in lines.splitlines())}


def dump(path):
    with subprocess.Popen(SOURCE + PSQL, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as session:
        try:
            session.stdin.write("""
                BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
                SELECT current_database(), current_setting('transaction_read_only'),
                       pg_export_snapshot();
            """)
            session.stdin.flush()
            identity = session.stdout.readline().strip().split('|')
            if (identity[:2] != ['jeju_property_v2', 'on'] or len(identity) != 3
                    or not re.fullmatch(r'[0-9A-Fa-f-]+', identity[2])):
                raise RuntimeError('Could not verify read-only V2 snapshot')
            snapshot = identity[2]
            with path.open('xb') as archive:
                subprocess.run(SOURCE + ['pg_dump', *DB, '-Fc', '--snapshot', snapshot],
                               stdout=archive, check=True)
            return manifest(SOURCE, snapshot)
        finally:
            session.stdin.close()


def restore(path):
    cid = subprocess.check_output([
        'docker', 'run', '-d', '--network', 'none', '-e', 'POSTGRES_USER=jeju_v2',
        '-e', 'POSTGRES_DB=jeju_property_v2', '-e', 'POSTGRES_HOST_AUTH_METHOD=trust',
        'postgres:16'], text=True).strip()
    try:
        target = ['docker', 'exec', '-i', cid]
        for _ in range(120):
            probe = subprocess.run(target + ['pg_isready', '-q', '-h', '127.0.0.1', *DB])
            if probe.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError('Isolated PostgreSQL did not start')
        with path.open('rb') as archive:
            subprocess.run(target + ['pg_restore', *DB, '--exit-on-error', '--no-acl', '--no-owner', '--single-transaction'],
                           stdin=archive, check=True)
        return manifest(['docker', 'exec', '-i', *READ_ONLY, cid])
    finally:
        subprocess.run(['docker', 'rm', '-fv', cid], stdout=subprocess.DEVNULL, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('new_directory', type=Path, help='New private directory outside Git')
    directory = parser.parse_args().new_directory.resolve()
    if Path(__file__).resolve().parents[1] in (directory, *directory.parents):
        parser.error('Choose a backup directory outside the checkout')
    os.umask(0o077)
    directory.mkdir(mode=0o700)
    archive = directory / 'v2.dump'
    expected = dump(archive)
    actual = restore(archive)
    digest = hashlib.sha256()
    with archive.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    matched = expected == actual
    report = {'verified': matched, 'archive_sha256': digest.hexdigest(),
              'source': expected, 'restored': actual}
    (directory / 'verification.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
    return 0 if matched else 1


if __name__ == '__main__':
    raise SystemExit(main())
