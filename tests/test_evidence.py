import unittest
from fintwi.cards import metadata


class Evidence(unittest.TestCase):
    def test_header(self):
        m = metadata([dict(type='header', md='Sample | Global Markets Research | 12 October 2025')])
        self.assertEqual(m['published'], '2025-10-12')

    def test_percent(self):
        from fintwi.evidence import locate
        parts = [[2, r'约$10\%$', False],
                 [5, '| Age | Percent | Count |\n|---|---|---|\n| A | 7.8 | 9 |', True]]
        self.assertEqual(locate(parts, ['约10%'])[0]['block'], 2)
        hit, = locate(parts, ['7.8%'])
        self.assertEqual((hit['block'], hit['row'], hit['column']), (5, 1, 2))
        for term in ['9%', '0%', '8%']:
            self.assertFalse(locate(parts, [term]))
