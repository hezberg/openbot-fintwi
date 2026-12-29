import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_source import SampleFiles
from fintwi.registry import validate_pin
from fintwi.layout import Layout

ENTRY = Path(__file__).resolve().parents[1] / 'fintwi'


class PortableTest(SampleFiles, unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.cwd = Path(td.name)
        self.root = self.cwd / '资料 input'
        self.en = self.root / 'llamaparse'
        self.samples = self.en / 'samples.json'
        self.pdf = self.root / 'originals' / 'a' / 'test.pdf'
        self.pin = self.seed(self.pdf, 0, b'one')
        self.manifest = self.cwd / 'pins.json'
        self.manifest.write_text(json.dumps([self.pin]))
        self.layout = self.cwd / 'layout.json'
        self.out = self.cwd / 'output'

    def cli(self, *args, code=0):
        proc = subprocess.run([ENTRY, 'import', '--offline', '--manifest', self.manifest.name,
                               '--shared', self.root.name, '--out', self.out.name, *args],
                              cwd=self.cwd, capture_output=True)
        self.assertEqual(proc.returncode, code, proc.stderr)
        self.assertNotIn(self.pin['sha256'].encode(), proc.stdout)
        self.assertNotIn(str(self.cwd).encode(), proc.stdout + proc.stderr)
        return json.loads(proc.stdout)[0] if proc.stdout else None

    def change_path(self, value):
        sample, = json.loads(self.samples.read_bytes())
        self.samples.write_text(json.dumps([dict(sample, path=value)]))

    def test_relocated_custom_layout(self):
        self.change_path('a/test.pdf')
        (self.root / 'originals').rename(self.root / '文档')
        self.en.rename(self.root / 'batch')
        self.layout.write_text(json.dumps({'originals': '文档', 'providers': {
            'llamaparse': {'root': 'batch', 'samples': 'records.json'}}}))
        (self.root / 'batch/samples.json').rename(self.root / 'batch/records.json')
        self.assertEqual(self.cli('--layout', self.layout.name)['status'], 'created')
        path, = self.out.rglob('source.json')
        self.assertEqual(json.loads(path.read_bytes())['origins'][0]['path'], '文档/a/test.pdf')
        before = path.stat().st_mtime_ns
        self.root = self.root.rename(self.cwd / 'new location')
        self.assertEqual(self.cli('--layout', self.layout.name)['status'], 'exists')
        self.assertEqual(path.stat().st_mtime_ns, before)

    def test_no_fixed_batch_size(self):
        self.samples.write_text(json.dumps([{}] * 123))
        pin = self.seed(self.pdf, 123, b'one')
        validate_pin(pin)
        self.manifest.write_text(json.dumps([pin]))
        self.assertEqual(self.cli()['status'], 'created')

    def test_relative_traversal(self):
        self.change_path('../originals/a/test.pdf')
        self.assertEqual(self.cli(code=2)['status'], 'review')
        self.assertFalse(self.out.exists())

    def test_unknown_and_unsafe_settings(self):
        for obj in [None, [], {'original': 'a'}, {'originals': '../bad'},
                    {'originals': str(self.root)}, {'providers': {'fake': {}}},
                    {'providers': {'llamaparse': {'items': '../{index}.json'}}},
                    {'providers': {'mineru': {'jobs': 'other'}}}]:
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                Layout(obj)

    def test_overlapping_output(self):
        self.cli('--out', self.root.name, code=1)
        self.assertFalse(self.out.exists())

    def test_example_layout(self):
        config = ENTRY.parent / 'examples/layout.json'
        self.assertEqual(self.cli('--layout', config)['status'], 'created')

    def test_mismatched_markdown(self):
        (self.en / 'results/markdown/00.json').write_bytes(b'wrong')
        self.assertEqual(self.cli(code=2)['reason'], 'markdown_mismatch')
        self.assertFalse(self.out.exists())

    def test_cli_sibling_directories(self):
        work = self.cwd / 'work'
        work.mkdir()
        self.cwd = work
        result = self.cli('--input', '../' + self.root.name, '--manifest', '../pins.json',
                          '--out', '../output')
        self.assertEqual(result['status'], 'created')
        self.assertEqual(len(list(self.out.rglob('source.json'))), 1)

    def test_custom_zip_layout(self):
        pin = self.seed(self.pdf, 0, b'one', True)
        self.manifest.write_text(json.dumps([pin]))
        folder = self.root / 'mineru'
        (folder / 'results/zips/00.zip').rename(folder / 'doc-0.zip')
        self.layout.write_text(json.dumps({'providers': {
            'mineru': {'zip': 'doc-{index}.zip'}}}))
        self.assertEqual(self.cli('--layout', self.layout.name)['status'], 'created')

    def test_private_location_never_echoed(self):
        ledger = dict(file_id='example', source='demo', folder_date='a',
                      drive_file_id='synthetic-reference', local_kept_until='unknown',
                      byte_size=self.pin['size'])
        mapping = self.cwd / 'locations.json'
        mapping.write_text(json.dumps({self.pin['sha256']: ledger}))
        row = self.cli('--locations', mapping)
        self.assertNotIn('synthetic-reference', json.dumps(row))
        self.assertEqual(row['status'], 'created')
        self.assertEqual(self.cli()['status'], 'exists')
        source, = self.out.rglob('source.json')
        self.assertEqual(json.loads(source.read_bytes())['origins'][0]['ledger'], ledger)
