"""Verify original PDF and OCR artifacts against pinned receipt digests, offline."""
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import zipfile
import zlib

from .layout import Layout, PROVIDERS, relative

MAX_BYTES = 128 * 1024 * 1024


def _stamp(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def read_stable(root: Path, path: Path) -> bytes:
    """Read a bounded regular file beneath root without following any symlink."""
    root, path = root.absolute(), path.absolute()
    if not path.is_relative_to(root) or '..' in path.parts or path == root:
        raise ValueError('unsafe_path')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    parent = os.open(path.anchor, flags | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
        before = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('not_regular')
        if before.st_size > MAX_BYTES:
            raise ValueError('too_large')
        fd = os.open(path.name, flags, dir_fd=parent)
        with os.fdopen(fd, 'rb') as stream:
            if _stamp(before) != _stamp(os.fstat(fd)):
                raise ValueError('changed')
            data = stream.read(before.st_size + 1)
            if (len(data) != before.st_size or _stamp(before) != _stamp(os.fstat(fd))
                    or _stamp(before) != _stamp(path.lstat())):
                raise ValueError('changed')
            return data
    finally:
        os.close(parent)


def _record(base, file, key, metadata):
    try:
        if file not in metadata:
            metadata[file] = json.loads(read_stable(base, base / file))
        row = metadata[file][key]
    except (KeyError, IndexError, TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError('invalid_metadata') from exc
    if not isinstance(row, dict):
        raise ValueError('invalid_metadata')
    return row


def _check_members(base, raw, members, file):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for key, suffix in members:
                matches = [m for m in z.infolist() if m.filename.endswith(suffix)]
                if len(matches) != 1:
                    raise ValueError('invalid_members')
                local = read_stable(base, base / file(key))
                if matches[0].file_size != len(local) or z.read(matches[0]) != local:
                    raise ValueError('member_mismatch')
    except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error) as exc:
        raise ValueError('invalid_zip') from exc


def verify(shared: Path, pin: dict, layout=None, metadata=None) -> dict:
    """Verify one validated pin. Metadata is a snapshot scoped to one batch."""
    shared = Path(os.path.abspath(shared))
    layout = layout or Layout({})
    if metadata is None:
        metadata = {}
    provider, idx = pin['provider'], pin['index']
    spec = PROVIDERS[provider]

    def file(key):
        return layout.file(provider, key, idx)

    receipt = _record(shared, file('receipts'), str(idx), metadata)
    sample = _record(shared, file('samples'), idx, metadata)
    if (receipt.get(spec.status_key) != spec.success or receipt.get('status') != 'stored'
            or type(receipt.get('idx')) is not int or receipt['idx'] != idx):
        raise ValueError('invalid_receipt')
    if (receipt.get(spec.source_key) != pin['sha256']
            or sample.get('sha256') not in (None, '', pin['sha256'])):
        raise ValueError('source_mismatch')
    for row in (sample, receipt):
        if any(type(row.get(k)) is not int or row[k] != pin[k] for k in ('size', 'pages')):
            raise ValueError('source_mismatch')
    if not isinstance(sample.get('path'), str):
        raise ValueError('invalid_path')
    originals = shared / layout.originals
    path = Path(sample['path'])
    if path.is_absolute():
        path = originals / relative(str(path.relative_to(originals)))
    else:
        path = originals / relative(sample['path'])
    pdf = read_stable(originals, path)
    digest = hashlib.sha256(pdf).hexdigest()
    if len(pdf) != pin['size'] or digest != pin['sha256']:
        raise ValueError('pdf_mismatch')
    if not pdf.startswith(b'%PDF-') or not pdf.rstrip().endswith(b'%%EOF'):
        raise ValueError('invalid_pdf')
    del pdf
    cache = {}
    for kind in spec.cache:
        raw = read_stable(shared, shared / file(kind))
        cache[kind] = hashlib.sha256(raw).hexdigest()
        if not cache[kind] == pin['cache'][kind] == receipt.get(kind + '_sha256'):
            raise ValueError(kind + '_mismatch')
        if kind == 'zip':
            _check_members(shared, raw, spec.members, file)
    return dict(path=str(path.relative_to(shared)), sha256=digest, size=pin['size'],
                pages=pin['pages'], provider=provider, index=idx, cache=cache)
