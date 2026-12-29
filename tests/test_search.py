import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fintwi.integrity import seal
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
                for i, t in enumerate(['Sample 订单 50% "quoted"', "second page"], 1)
            ],
        }
        self.report.write_text(json.dumps(self.data))
        for name in ("pages.jsonl", "card.md"):
            (folder / name).write_bytes(b"test")
        seal(folder, self.rev)
        self.index = self.base / "read"
        rebuild(self.base, self.index)

    def test_literal(self):
        for term in ["Sample", "订单", "50%", '"quoted"', "%", "单"]:
            self.assertEqual(len(search(self.index, term)), 1)
        self.assertFalse(search(self.index, "second", page=1))
        self.assertFalse(search(self.index, "OR *"))
        self.assertFalse(search(self.index, "订单", since="2025-01-01"))
        self.assertFalse(search(self.index, "订单", institution="other"))

    def test_alias(self):
        self.assertTrue(
            search(self.index, "示例", aliases={"示例": [["sample"], ["订单"]]})
        )
        self.assertFalse(search(self.index, "示例"))

    def test_missing_current_preserves_index(self):
        (self.report.parent.parent / "current").unlink()
        with self.assertRaises(FileNotFoundError):
            rebuild(self.base, self.index)
        self.assertTrue(search(self.index, "Sample"))

    def test_missing_and_interrupted(self):
        with (
            patch("fintwi.search.os.replace", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            rebuild(self.base, self.index)
        self.report.unlink()
        with self.assertRaises(FileNotFoundError):
            rebuild(self.base, self.index)
        self.assertEqual(len(search(self.index, "订单")), 1)

    def test_full_document(self):
        row, = search(self.index, "second", page=2)
        self.assertEqual(row["title"], "Demo")
        self.assertEqual(row["institution"], "Demo")

    def test_metric_evidence(self):
        from fintwi.metrics import metrics
        line = "**West:** export volume was 123 units (+10% yoy)"
        self.data["title"] = "Exports August 2024"
        self.data["pages"][0]["text"] = "Tools\n" + line
        m = metrics(line, "Tools", "August 2024", 1)[0]
        self.data["metrics"] = [m] + [dict(m, **change) for change in (
            {"value": "23"}, {"unit": "USD"}, {"period": "May 2024"},
            {"area": "East"}, {"kind": "forecast"}, {"page": 2})]
        for status in ("matched", "review"):
            self.data["pages"][0]["status"] = status
            self.report.write_text(json.dumps(self.data))
            seal(self.report.parent, self.rev)
            rebuild(self.base, self.index)
            result = search(self.index, "West", metric="volume")
            if status == "review":
                self.assertFalse(result)
                self.assertFalse(search(self.index, "West")[0]["metrics"])
            else:
                self.assertEqual(result[0]["metrics"], [m])

    def test_damaged_text_cannot_replace_index(self):
        self.data["pages"][0]["text"] = "changed"
        self.report.write_text(json.dumps(self.data))
        with self.assertRaises(ValueError):
            rebuild(self.base, self.index)
        self.assertFalse(search(self.index, "changed"))
        self.assertTrue(search(self.index, "Sample"))

    def test_existing_reader_survives_replacement(self):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.index / "search.db")) as db:
            db.execute("BEGIN")
            self.assertEqual(db.execute("SELECT count(*) FROM pages").fetchone(), (2,))
            self.data["pages"][0]["text"] = "updated"
            self.report.write_text(json.dumps(self.data))
            seal(self.report.parent, self.rev)
            rebuild(self.base, self.index)
            self.assertFalse(search(self.index, "Sample"))
            self.assertTrue(db.execute("SELECT 1 FROM pages WHERE body LIKE 'Sample%'").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM pages").fetchone(), (2,))

    def test_table_and_formula(self):
        t = "| Name | Percent |\n|---|---|\n| A | 2.7 |\n| B | 12.7 |"
        note = r"约 $10\%$"
        self.data["pages"][0].update(text=t+"\n"+note, parts=[[5,t,True],[6,note,False]],
                                     links=[dict(page=2,block=1,current_block=5)])
        self.report.write_text(json.dumps(self.data))
        seal(self.report.parent, self.rev)
        rebuild(self.base, self.index)
        hit, = search(self.index,"2.7%")
        self.assertEqual([m["label"] for m in hit["matches"]], ["A"])
        self.assertEqual(hit["related_tables"][0]["page"], 2)
        self.assertFalse(search(self.index,"7%"))
        for term in ("约10%", "10％", note):
            self.assertEqual(search(self.index,term)[0]["matches"][0]["block"],6)
