import unittest

import pymupdf

from fintwi.cards import metadata, metrics, region, safe, selected


class Cards(unittest.TestCase):
    def test_markup(self):
        s = safe("![bad](https://example.invalid) [[run]] <script>")
        for part in ("![", "[[", "<script", "https:"):
            self.assertNotIn(part, s)

    def test_exclusions(self):
        p = {
            "blocks": [
                {"type": "text", "md": t, "block": i}
                for i, t in enumerate(["analysis", "disclosure", "risk"])
            ],
            "number": 1,
        }
        self.assertEqual(
            [x["md"] for x in selected(p, {"exclude": {"1": [1]}})],
            ["analysis", "risk"],
        )

    def test_full_page_fallback(self):
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            p = {"dimensions": list(page.rect)[2:]}
            self.assertIsNone(region(page, p, None, [1, 2, 3, 4]))
            box = {"x": 5, "y": 6, "w": 20, "h": 30}
            self.assertIsNone(region(page, p, box, [5, 6, 10, 10]))
            self.assertIsNotNone(region(page, p, box, [1, 2, 90, 90]))
            page.set_rotation(180)
            self.assertIsNone(region(page, p, box, [1, 2, 90, 90]))

    def test_unqualified_numbers(self):
        self.assertFalse(metrics("export volume was 42 units", "", None, 1))
        self.assertIsNone(metadata([])["published"])

    def test_scan_rotation_and_columns(self):
        from fintwi.pages import align, miner
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            page.insert_text((30, 50), "left column")
            page.insert_text((320, 50), "right column")
            image = page.get_pixmap().tobytes("png")
            scan = pdf.new_page()
            scan.insert_image(scan.rect, stream=image)
            scan.set_rotation(90)
            box = dict(x=5, y=6, w=20, h=30)
            self.assertIsNone(region(scan, {"dimensions": list(scan.rect)[2:]},
                                     box, [1, 2, 90, 90]))
            pages = miner([dict(page_idx=0, type="text", text=t)
                           for t in ["left column", "right column"]], 1)
            align(pages, [scan.get_text()])
            self.assertEqual(pages[0]["status"], "review")
            self.assertEqual(pages[0]["text"], "left column\nright column")

    def test_dual_column_and_continued_table(self):
        import tempfile
        import json
        from pathlib import Path
        from fintwi.cards import render
        from fintwi.pages import llama
        blocks = [
            [{"type": "text", "md": "Left column"},
             {"type": "text", "md": "Right column"},
             {"type": "table", "md": "Period | Amount\nA | 123"}],
            [{"type": "table", "md": "B | 456"},
             {"type": "chart", "md": "Unverified trend"}],
        ]
        rows = [dict(page_number=i, success=True, items=b,
                     markdown="\n".join(x["md"] for x in b))
                for i, b in enumerate(blocks, 1)]
        with tempfile.TemporaryDirectory() as td, pymupdf.open() as pdf:
            for row in rows:
                pdf.new_page().insert_text((40, 40), row["markdown"])
            folder = Path(td)
            render(folder, llama(rows, rows, 2), pdf,
                   {"provider": "llamaparse", "sha256": "a"*64}, {})
            r = json.loads((folder / "report.json").read_bytes())
            self.assertEqual(r["pages"][0]["text"], rows[0]["markdown"])
            self.assertIn("456", r["pages"][1]["text"])
            self.assertNotIn("456", r["pages"][0]["text"])
            self.assertEqual([x["page"] for x in r["figures"]], [1, 2, 2])
            self.assertFalse(r["metrics"])
            self.assertIn("published", r["missing"])
