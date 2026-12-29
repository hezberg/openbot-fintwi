import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fintwi.search import rebuild, search


class Search(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        self.key = "a" * 64
        self.rev = "b" * 64
        parent = self.base / "documents" / self.key
        folder = parent / self.rev
        folder.mkdir(parents=True)
        (parent / "current").write_text(self.rev)
        self.report = folder / "report.json"
        self.data = {
            "document": self.key,
            "label": "Demo",
            "published": "2024-01-01",
            "institution": "Demo",
            "figures": [],
            "metrics": [],
            "pages": [
                {"number": i, "status": "matched", "text": t}
                for i, t in enumerate(['Sample 订单 50% "quoted"', "private note"], 1)
            ],
        }
        self.report.write_text(json.dumps(self.data))
        self.index = self.base / "read"
        self.scope = {self.key: [1]}
        rebuild(self.base, self.index, self.scope)

    def test_literal(self):
        for term in ["Sample", "订单", "50%", '"quoted"', "%", "单"]:
            self.assertEqual(len(search(self.index, term)), 1)
        self.assertFalse(search(self.index, "private"))
        self.assertFalse(search(self.index, "OR *"))
        self.assertFalse(search(self.index, "订单", since="2025-01-01"))
        self.assertFalse(search(self.index, "订单", institution="other"))

    def test_alias(self):
        self.assertTrue(
            search(self.index, "示例", aliases={"示例": [["sample"], ["订单"]]})
        )
        self.assertFalse(search(self.index, "示例"))

    def test_empty_scope(self):
        rebuild(self.base, self.index, {})
        self.assertEqual(search(self.index, "Sample"), [])

    def test_missing_and_interrupted(self):
        with (
            patch("fintwi.search.os.replace", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            rebuild(self.base, self.index, {})
        self.report.unlink()
        with self.assertRaises(FileNotFoundError):
            rebuild(self.base, self.index, self.scope)
        self.assertEqual(len(search(self.index, "订单")), 1)

    def test_partial_metadata(self):
        rebuild(self.base, self.index, {self.key: [2]})
        (row,) = search(self.index, "private")
        self.assertIsNone(row["title"])
        self.assertFalse(search(self.index, "Sample"))
