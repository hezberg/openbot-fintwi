import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fintwi.source import verify
from fintwi.registry import register, ingest, validate_pin


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data)


class SampleFiles:
    def seed(self, path, n, content, zh=False):
        raw = b'%PDF-1.7\n' + content + b'\n%%EOF\n'
        write(path, raw)
        folder = self.root / 'mineru' if zh else self.en
        receipt = folder / 'receipts.json'
        manifest = folder / 'samples.json'
        sample = json.loads(manifest.read_bytes()) if manifest.exists() else []
        jobs = json.loads(receipt.read_bytes()) if receipt.exists() else {}
        info = dict(size=len(raw), pages=1)
        sample.append(dict(info, path=str(path), sha256=digest(raw), lang='zh' if zh else 'en'))
        job = dict(info, idx=n, file_name=path.name, status='stored')
        if zh:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w') as z:
                for k, v in [('_content_list.json', b'[]'), ('_full.md', b'body')]:
                    write(folder / f'results/content_list/{n:02}{k}', v)
                    z.writestr('full.md' if k == '_full.md' else 'a' + k, v)
            write(folder / f'results/zips/{n:02}.zip', buf.getvalue())
            cache = {'zip':digest(buf.getvalue())}
            job.update(sha256=digest(raw), zip_sha256=cache['zip'], service_state='done')
        else:
            job.update(sample_sha256=digest(raw), final_job_status='COMPLETED')
            cache = {}
            for kind in ('items', 'markdown'):
                payload = json.dumps({'pages':[], 'kind':kind}).encode()
                write(folder / f'results/{kind}/{n:02}.json', payload)
                cache[kind] = job[kind + '_sha256'] = digest(payload)
        jobs[str(n)] = job
        write(manifest, json.dumps(sample).encode())
        write(receipt, json.dumps(jobs).encode())
        return dict(info, provider='mineru' if zh else 'llamaparse', index=n, sha256=digest(raw), cache=cache)


class ImportTest(SampleFiles, unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.out = self.root / 'output'
        self.en = self.root / 'llamaparse'
        self.pdf = self.root / 'originals/a/test.pdf'
        self.pin = self.seed(self.pdf, 0, b'one')

    def test_swapped_cache_rejected_before_write(self):
        write(self.en / 'results/items/00.json', b'wrong report')
        with self.assertRaisesRegex(ValueError, 'items_mismatch'):
            verify(self.root, self.pin)
        self.assertFalse(self.out.exists())

    def test_repeat_and_alias(self):
        alias = self.seed(self.root / 'originals/a/another.pdf', 1, b'one')
        self.assertEqual(ingest(self.root, self.out, [self.pin, alias])[0], 0)
        manifests = list(self.out.rglob('source.json'))
        self.assertEqual(len(manifests), 1)
        self.assertEqual(len(json.loads(manifests[0].read_bytes())['origins']), 2)
        old = manifests[0].stat()
        code, rows = ingest(self.root, self.out, [alias, self.pin])
        self.assertEqual((code, [r['status'] for r in rows]), (0, ['exists', 'exists']))
        self.assertEqual(old.st_mtime_ns, manifests[0].stat().st_mtime_ns)

    def test_same_filename_different_docs(self):
        other = self.seed(self.root / 'originals/b/test.pdf', 1, b'two')
        self.assertEqual(ingest(self.root, self.out, [self.pin, other])[0], 0)
        self.assertEqual(len(list(self.out.rglob('source.json'))), 2)

    def test_partial_pdf(self):
        write(self.pdf, self.pdf.read_bytes()[:-6])
        self.assertEqual(ingest(self.root, self.out, [self.pin])[0], 2)
        self.assertFalse(list(self.out.rglob('source.json')))

    def test_outside_or_symlink(self):
        outside = self.root / 'private.pdf'
        self.pdf.rename(outside)
        self.pdf.symlink_to(outside)
        with self.assertRaises(ValueError):
            verify(self.root, self.pin)
        write(self.en / 'samples.json', json.dumps([dict(self.pin, path=str(outside))]).encode())
        with self.assertRaises(ValueError):
            verify(self.root, self.pin)

    def test_damaged_mineru(self):
        zh = self.seed(self.root / 'originals/c/n.pdf', 0, b'zh', True)
        self.assertEqual(verify(self.root, zh)['sha256'], zh['sha256'])
        folder = self.root / 'mineru/results'
        for name in ['content_list/00_full.md', 'content_list/00_content_list.json', 'zips/00.zip']:
            with self.subTest(name=name):
                path = folder / name
                original = path.read_bytes()
                write(path, b'!')
                with self.assertRaises(ValueError):
                    verify(self.root, zh)
                write(path, original)

    def test_missing_does_not_block_valid(self):
        other = self.seed(self.root / 'originals/b/b.pdf', 1, b'two')
        self.pdf.unlink()
        code, rows = ingest(self.root, self.out, [self.pin, other])
        self.assertEqual((code, [r['status'] for r in rows]), (2, ['missing', 'created']))

    def test_pin_validation(self):
        for wrong in [dict(index=-1), dict(index=True), dict(size=0), dict(cache={}), dict(sha256='../'), dict(provider='unknown')]:
            with self.assertRaises(ValueError):
                validate_pin(dict(self.pin, **wrong))

    def test_interrupted_update(self):
        v = verify(self.root, self.pin)
        register(self.out, v)
        path, = self.out.rglob('source.json')
        before = path.read_bytes()
        with patch.object(os, 'replace', side_effect=OSError('full')), self.assertRaises(OSError):
            register(self.out, dict(v, path='originals/alias.pdf'))
        self.assertEqual(before, path.read_bytes())
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_changed_while_reading(self):
        original = os.fstat
        def grow(fd):
            if original(fd).st_ino == self.pdf.stat().st_ino:
                with self.pdf.open('ab') as f:
                    f.write(b'x')
            return original(fd)
        with patch.object(os, 'fstat', side_effect=grow), self.assertRaisesRegex(ValueError, 'changed'):
            verify(self.root, self.pin)

    def test_source_without_optional_hash(self):
        path = self.en / 'samples.json'
        sample = json.loads(path.read_bytes())
        del sample[0]['sha256']
        write(path, json.dumps(sample).encode())
        self.assertEqual(verify(self.root, self.pin)['sha256'], self.pin['sha256'])
        write(self.pdf, self.pdf.read_bytes().replace(b'one', b'two'))
        with self.assertRaisesRegex(ValueError, 'pdf_mismatch'):
            verify(self.root, self.pin)

    def test_receipt_is_required(self):
        path = self.en / 'receipts.json'
        jobs = json.loads(path.read_bytes())
        jobs['0']['sample_sha256'] = 'a'*64
        write(path, json.dumps(jobs).encode())
        with self.assertRaisesRegex(ValueError, 'source_mismatch'):
            verify(self.root, self.pin)

    def test_two_writers(self):
        from concurrent.futures import ThreadPoolExecutor
        v = verify(self.root, self.pin)
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda _:register(self.out, v), range(2)))
        self.assertEqual(sorted(statuses), ['created', 'exists'])

    def test_no_overwrite_invalid_manifest(self):
        record = verify(self.root, self.pin)
        register(self.out, record)
        target, = self.out.rglob('source.json')
        write(target, b'bad data')
        self.assertEqual(ingest(self.root, self.out, [self.pin])[0], 2)
        self.assertEqual(target.read_bytes(), b'bad data')

    def test_all_failed_io(self):
        with patch.object(os, 'replace', side_effect=OSError('full')):
            self.assertEqual(ingest(self.root, self.out, [self.pin])[0], 1)
        self.assertFalse(list(self.out.rglob('source.json')))
