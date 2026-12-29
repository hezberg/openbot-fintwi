import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

from fintwi.build import build
from fintwi.layout import Layout
from fintwi.search import rebuild, search


class Pipeline(unittest.TestCase):
    def test_offline_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "input"
            out = Path(td) / "archive"
            folder = root / "llamaparse"
            folder.mkdir(parents=True)
            (root / "originals").mkdir()
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((30, 60), "A synthetic page")
                pdf.new_page().insert_text((30, 60), "Table continues")
                data = pdf.tobytes()
            (root / "originals/test.pdf").write_bytes(data)

            def sha(x):
                return hashlib.sha256(x).hexdigest()

            digest = sha(data)
            common = {"size": len(data), "pages": 2}
            sample = dict(common, path="test.pdf")
            (folder / "samples.json").write_text(json.dumps([sample]))
            receipt = dict(
                common,
                idx=0,
                sample_sha256=digest,
                final_job_status="COMPLETED",
                status="stored",
            )
            cache = {}
            for kind in ["items", "markdown"]:
                rows = []
                for i, text in enumerate(["A synthetic page", "Table continues"], 1):
                    page = {"success": True, "page_number": i}
                    if kind == "markdown":
                        page["markdown"] = text
                    else:
                        page["items"] = [
                            {"type": "text", "md": text},
                            {"type": "table", "md": "untrusted estimate"},
                        ]
                    rows.append(page)
                payload = json.dumps({"pages": rows}).encode()
                path = folder / "results" / kind / "00.json"
                path.parent.mkdir(parents=True)
                path.write_bytes(payload)
                cache[kind] = receipt[kind + "_sha256"] = sha(payload)
            (folder / "receipts.json").write_text(json.dumps({"0": receipt}))
            pin = dict(
                common, provider="llamaparse", index=0, sha256=digest, cache=cache
            )
            params = (root, out, pin, Layout({}))
            self.assertEqual(build(*params, {}), "created")
            with patch("fintwi.build.parse", side_effect=AssertionError):
                self.assertEqual(build(*params, {}), "exists")
            with self.assertRaises(ValueError):
                build(
                    *params,
                    {"summary": [{"page": 1, "quote": "unsupported", "text": "bad"}]},
                )
            index = Path(td) / "reader"
            self.assertEqual(rebuild(out, index, {digest: [1, 2]}), 2)
            self.assertEqual(search(index, "continues")[0]["page"], 2)
            self.assertEqual(len(search(index, "untrusted")), 2)
            self.assertFalse(search(index, "untrusted")[0]["metrics"])
            self.assertFalse(search(index, "untrusted")[0]["verified"])
            self.assertEqual(len(list(out.rglob("*.png"))), 2)
            next(out.rglob("*.png")).write_bytes(b"broken")
            with self.assertRaises(ValueError):
                rebuild(out, index, {digest: [1, 2]})
            self.assertEqual(search(index, "synthetic")[0]["page"], 1)
            with self.assertRaises(ValueError):
                build(*params, {})
