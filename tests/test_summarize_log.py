"""Tests for summarize_log.py (python3 -m unittest discover -s tests)."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import summarize_log as s

LINES = [
    {'time': '2026-12-20T13:00:00.000+00:00', 'mode': 'log', 'unit': 1, 'fc': 16, 'register': '0x8300', 'values': [3, 2, 5000], 'ok': True},
    {'time': '2026-12-20T13:00:01.000+00:00', 'mode': 'log', 'unit': 1, 'fc': 6, 'register': '0x3647', 'values': [3], 'ok': True},
    {'time': '2026-12-20T15:00:00.000+00:00', 'mode': 'log', 'unit': 1, 'fc': 16, 'register': '0x8300', 'values': [0, 0, 0], 'ok': True},
    {'time': '2026-12-21T09:00:00.000+00:00', 'mode': 'block', 'unit': 1, 'fc': 6, 'register': '0x3647', 'values': [0], 'ok': False},
    {'time': '2026-12-21T09:30:00.000+00:00', 'mode': 'block', 'unit': 1, 'fc': 23, 'hex': '17000100', 'ok': False},
]


def run(*args, lines=LINES, extra=''):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / 'writes.jsonl'
        p.write_text('\n'.join(json.dumps(x) for x in lines) + '\n' + extra)
        out = io.StringIO()
        with redirect_stdout(out):
            s.main([str(p), *args])
        return out.getvalue()


class SummarizeTest(unittest.TestCase):
    def test_table_per_register(self):
        out = run()
        self.assertIn('**Writes:** 5 from 2026-12-20 13:00:00 to 2026-12-21 09:30:00 (UTC); block: 2, log: 3', out)
        self.assertIn('| 0x8300 | 16 | 2 | 2026-12-20 13:00:00 | 2026-12-20 15:00:00 | [3, 2, 5000] (1), [0, 0, 0] (1) | 0 |', out)
        self.assertIn('| 0x3647 | 6 | 2 |', out)
        self.assertIn('| FC 23 (raw) | 23 | 1 |', out)
        self.assertNotIn('Timeline', out)

    def test_failed_counted(self):
        line = [l for l in run().splitlines() if l.startswith('| 0x3647')][0]
        self.assertTrue(line.endswith('| 1 |'))

    def test_since_until_and_timezone(self):
        out = run('--since', '2026-12-20T15:00', '--until', '2026-12-21T10:31', '--tz', 'Europe/Berlin')
        # 13:00 UTC = 14:00 Berlin is before --since 15:00 Berlin; 15:00 UTC = 16:00 Berlin is inside
        self.assertIn('**Writes:** 3 from 2026-12-20 16:00:00 to 2026-12-21 10:30:00 (Europe/Berlin)', out)

    def test_timeline(self):
        out = run('--timeline')
        self.assertIn('2026-12-20 13:00:00  log    FC16  0x8300  [3, 2, 5000]', out)
        self.assertIn('2026-12-21 09:00:00  block  FC6  0x3647  [0]  FAILED', out)

    def test_broken_lines_skipped(self):
        out = run(extra='not json\n{"mode": "log"}\n')
        self.assertIn('(2 unreadable lines skipped)', out)
        self.assertIn('**Writes:** 5', out)

    def test_empty(self):
        self.assertIn('No writes in the selected period.', run(lines=[]))

    def test_many_values_truncated(self):
        lines = [{'time': f'2026-12-20T10:{i:02d}:00+00:00', 'mode': 'log', 'fc': 6, 'register': '0x3647',
                  'values': [i], 'ok': True} for i in range(12)]
        self.assertIn('… 4 more', run(lines=lines))


if __name__ == '__main__':
    unittest.main()
