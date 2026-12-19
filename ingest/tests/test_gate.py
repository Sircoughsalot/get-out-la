import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gate

def feed(counts):
    return {'events': [{'ingestSource': s, 'id': f'{s}{i}'} for s, n in counts.items() for i in range(n)]}

class GateTests(unittest.TestCase):
    def test_healthy_run_passes(self):
        p, _ = gate.evaluate(feed({'a': 40, 'b': 20}), feed({'a': 41, 'b': 20}))
        self.assertEqual(p, [])
    def test_big_drop_blocked(self):
        p, _ = gate.evaluate(feed({'a': 20}), feed({'a': 60, 'b': 40}))
        self.assertTrue(any('fell from 100 to 20' in x for x in p))
    def test_big_source_vanishing_blocked(self):
        p, _ = gate.evaluate(feed({'a': 80}), feed({'a': 80, 'b': 12}))
        self.assertTrue(any('source b' in x for x in p))
    def test_small_previous_feed_not_gated(self):
        p, _ = gate.evaluate(feed({'a': 2}), feed({'a': 10}))
        self.assertEqual(p, [])
    def test_empty_new_feed_blocked_even_without_previous(self):
        p, n = gate.evaluate({'events': []}, None)
        self.assertTrue(p); self.assertTrue(n)
    def test_cli_exit_codes_and_force(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); (d/'new.json').write_text(json.dumps(feed({'a': 20}))); (d/'old.json').write_text(json.dumps(feed({'a': 100})))
            args = ['--new', str(d/'new.json'), '--old', str(d/'old.json')]
            self.assertEqual(gate.main(args), 1); self.assertEqual(gate.main(args + ['--force']), 0)
    def test_missing_new_feed_fails(self):
        self.assertEqual(gate.main(['--new', '/nonexistent/x.json']), 1)

if __name__ == '__main__':
    unittest.main()
