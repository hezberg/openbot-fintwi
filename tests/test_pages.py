import unittest

from fintwi.feed import preview
from fintwi.pages import align, compact, llama, miner


class Pages(unittest.TestCase):
    def test_mixed_pages(self):
        a, b, c = [x * 55 for x in "abc"]
        pages = miner(
            [
                {"page_idx": i, "text": t, "type": "text"}
                for i, t in enumerate([a + b + c[:30], "", c[30:]])
            ],
            3,
        )
        align(pages, [a, b, c])
        self.assertEqual([p["text"] for p in pages], [a, b, c])
        self.assertEqual(pages[1]["spans"][0]["page"], 1)
        self.assertEqual(len(pages[2]["spans"]), 2)

    def test_uncertain(self):
        for native in (["", ""], ["a" * 50] * 2):
            pages = miner(
                [
                    {"page_idx": i, "text": t, "type": "text"}
                    for i, t in enumerate(["a" * 100, ""])
                ],
                2,
            )
            align(pages, native)
            self.assertTrue(all(p["status"] == "review" for p in pages))
            self.assertEqual(compact("".join(p["text"] for p in pages)), "a" * 100)

    def test_missing_and_duplicate(self):
        first = {"page_number": 1, "success": True, "items": []}
        for data in [[first], [first, first]]:
            with self.assertRaises(ValueError):
                llama(data, data, 2)
        with self.assertRaises(ValueError):
            miner([], 1)

    def test_feed(self):
        r = {"file_id": "file", "byte_size": 4}
        self.assertEqual(preview([r, r], set(), {}), ["unverified", "duplicate"])
        self.assertEqual(preview([r], {"file"}, {}), ["known"])

    def test_overlapping_anchors(self):
        a,b,c = [x*50 for x in 'abc']
        pages = miner([dict(page_idx=i,text=t,type='text')
                       for i,t in enumerate([a,b+c])],2)
        align(pages,[a+b,b+c])
        self.assertEqual([p['status'] for p in pages],['review','review'])
        self.assertEqual([p['raw'] for p in pages],[p['text'] for p in pages])
