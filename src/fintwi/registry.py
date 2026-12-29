"""Single-machine, offline source registration. No original or OCR copies."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from .layout import Layout, PROVIDERS
from .source import read_stable, verify

FIELDS = {'provider', 'index', 'sha256', 'size', 'pages', 'cache'}
LOCATION = {'file_id', 'source', 'folder_date', 'drive_file_id', 'local_kept_until', 'byte_size'}


def validate_pin(pin):
    if not isinstance(pin, dict) or pin.keys() != FIELDS:
        raise ValueError('bad_fields')
    provider = pin['provider']
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError('bad_provider')
    if (not isinstance(pin['cache'], dict) or pin['cache'].keys() != set(PROVIDERS[provider].cache)
            or any(not isinstance(d, str) or not re.fullmatch('[a-f0-9]{64}', d)
                   for d in (pin['sha256'], *pin['cache'].values()))):
        raise ValueError('bad_digest')
    if (any(type(pin[k]) is not int for k in ('index', 'size', 'pages'))
            or pin['index'] < 0 or min(pin['size'], pin['pages']) <= 0):
        raise ValueError('bad_numbers')


def encode(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=2) + '\n').encode()


@contextmanager
def locked_directory(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def publish(target, data):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)


def register(out: Path, record: dict, location=None):
    origin = {'path': record['path'], 'index': record['index']}
    if location is not None:
        if (not isinstance(location, dict) or location.keys() != LOCATION
                or location['byte_size'] != record['size']
                or any(not isinstance(location[k], str) or not location[k].strip()
                       for k in LOCATION - {'byte_size'})
                or location['folder_date'] != Path(record['path']).parent.name):
            raise ValueError('location_mismatch')
        origin['ledger'] = location
    core = {k: record[k] for k in FIELDS - {'index'}}
    core['schema_version'] = 1
    rev = hashlib.sha256(encode(core)).hexdigest()
    directory = out / record['sha256'] / rev
    if directory.resolve() != directory.absolute():
        raise ValueError('unsafe_output')
    target = directory / 'source.json'
    with locked_directory(directory):
        origins = []
        status = 'created'
        try:
            old = json.loads(read_stable(directory, target))
        except FileNotFoundError:
            pass
        else:
            status = 'linked'
            if not isinstance(old, dict):
                raise ValueError('conflict')
            origins = old.pop('origins', None)
            if old != core or not isinstance(origins, list) or not origins:
                raise ValueError('conflict')
            for item in origins:
                if (not isinstance(item, dict) or type(item.get('index')) is not int
                        or not isinstance(item.get('path'), str)):
                    raise ValueError('conflict')
                if (item['index'], item['path']) == (origin['index'], origin['path']):
                    if origin == item or 'ledger' not in origin:
                        return 'exists'
                    if 'ledger' in item:
                        raise ValueError('location_conflict')
                    origins.remove(item)
                    break
        origins.append(origin)
        origins.sort(key=lambda x: (x['index'], x['path']))
        publish(target, encode(dict(core, origins=origins)))
        return status


def ingest(shared, out, pins, locations=None, layout=None):
    if not isinstance(pins, list) or not pins:
        raise ValueError('empty_batch')
    layout = layout or Layout({})
    metadata = {}
    rows = []
    failed = False
    for pos, pin in enumerate(pins):
        row = {'position': pos}
        try:
            validate_pin(pin)
            row.update(provider=pin['provider'], index=pin['index'])
            verified = verify(shared, pin, layout, metadata)
            location = None
            if locations is not None:
                if not isinstance(locations, dict) or not locations.get(pin['sha256']):
                    raise ValueError('location_missing')
                location = locations[pin['sha256']]
            row['status'] = register(out, verified, location)
        except FileNotFoundError:
            row.update(status='missing', reason='missing_file')
        except ValueError as e:
            msg = str(e)
            row.update(status='review', reason=msg if re.fullmatch('[a-z_]+', msg) else 'invalid_data')
        except OSError:
            row.update(status='failed', reason='io_error')
            failed = True
        rows.append(row)
    return (1 if failed else 2 if any('reason' in r for r in rows) else 0), rows
