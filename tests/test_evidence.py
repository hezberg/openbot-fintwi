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

    def test_continuation(self):
        from fintwi.evidence import continuation
        def part(n, year):
            return continuation([
                dict(type="heading", md=f"### **Figure {n}. Results ({n} of 2)**"),
                dict(type="table", block=4, md=f"| Item | {year} |\n|---|---|\n| A | 5 |")
            ])
        self.assertEqual(part(1, 2025)[0], part(2, 2025)[0])
        self.assertNotEqual(part(1, 2025)[0], part(2, 2024)[0])

    def test_component_check(self):
        from fintwi.evidence import discrepancies
        raw = ("| Period | A (kg) | B (kg) | Total (kg) |\n|---|---|---|---|\n"
               "| May | 1.2 | 2 | 3.2 |\n| June | 2 | 4 | 7 |\n| July | | 2 | 4 |")
        issue, = discrepancies(raw)
        self.assertEqual(issue["row"], 2)
        self.assertFalse(list(discrepancies(raw.replace('A (kg)', 'A (oz)'))))

    def test_undated(self):
        m = metadata([dict(type="header", md="Sample | Global Markets Research | 31 February 2024")])
        self.assertIsNone(m["published"])
