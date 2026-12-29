import unittest
import pymupdf
from fintwi.cards import safe, metadata, metrics, region, selected


class Cards(unittest.TestCase):
    def test_markup(self):
        s=safe('![bad](https://example.invalid) [[run]] <script>')
        for part in ('![','[[','<script','https:'):
            self.assertNotIn(part,s)

    def test_exclusions(self):
        p=dict(blocks=[dict(type='text',md=t,block=i) for i,t in enumerate(
            ['analysis','disclosure','risk'])],number=1)
        self.assertEqual([x['md'] for x in selected(p,{'exclude':{'1':[1]}})],
                         ['analysis','risk'])

    def test_full_page_fallback(self):
        with pymupdf.open() as pdf:
            page=pdf.new_page()
            p=dict(dimensions=list(page.rect)[2:])
            self.assertIsNone(region(page,p,None,[1,2,3,4]))
            box=dict(x=5,y=6,w=20,h=30)
            self.assertIsNone(region(page,p,box,[5,6,10,10]))
            self.assertIsNotNone(region(page,p,box,[1,2,90,90]))
            page.set_rotation(180)
            self.assertIsNone(region(page,p,box,[1,2,90,90]))

    def test_unqualified_numbers(self):
        self.assertFalse(metrics('export volume was 42 units','',None,1))
        self.assertIsNone(metadata([])['published'])
