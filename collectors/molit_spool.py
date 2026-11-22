"""Durable, private MOLIT response journal. Never stores request credentials."""
import base64
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID


class Spool:
    def __init__(self, root, run_id, *, create=True):
        root = Path(root)
        if not root.is_absolute() or not root.is_dir():
            raise ValueError('Spool root must be an existing absolute persistent directory')
        if root.stat().st_mode & 0o077:
            raise PermissionError('Spool root must be private (0700)')
        self.path = root / str(UUID(str(run_id)))
        if not self.path.exists():
            if not create:
                raise FileNotFoundError('Journal directory does not exist')
            self.path.mkdir(mode=0o700)
            self._sync_dir(root)
        if self.path.stat().st_mode & 0o077:
            raise PermissionError('Spool run directory must be private')

    @staticmethod
    def _sync_dir(path):
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def write(self, name, value):
        fd, tmp = tempfile.mkstemp(prefix='.incomplete-', dir=self.path)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                json.dump(value, out, ensure_ascii=True, separators=(',', ':'))
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, self.path / name)
            self._sync_dir(self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def read(self, name):
        with (self.path / name).open(encoding='utf-8') as src:
            return json.load(src)

    def response(self, page, response, meta):
        raw = response.content
        entry = dict(meta, page=page, http_status=response.status_code,
                     received_at=datetime.now(timezone.utc).isoformat(),
                     sha256=hashlib.sha256(raw).hexdigest(),
                     xml_base64=base64.b64encode(raw).decode('ascii'))
        # A retry never overwrites an earlier response.
        n = 1
        while (self.path / f'page-{page:06d}-{n:03d}.json').exists():
            n += 1
        self.write(f'page-{page:06d}-{n:03d}.json', entry)

    def pages(self):
        result = []
        for name in sorted(self.path.glob('page-*.json')):
            entry = self.read(name.name)
            raw = base64.b64decode(entry['xml_base64'], validate=True)
            if hashlib.sha256(raw).hexdigest() != entry['sha256']:
                raise ValueError('Spool response hash mismatch')
            result.append((entry, raw))
        return result
