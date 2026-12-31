#!/usr/bin/env python3
"""Negative tests of flow/status.py: every way to get a false PASS must be refused."""
import json
import os
import shutil
import subprocess
import sys
import unittest

import status

STATUS = [sys.executable, str(status.ROOT / "flow/status.py"), "run", "t", "--", sys.executable, "-c"]
PRE = f"import sys; sys.path.insert(0, {str(status.ROOT / 'flow')!r}); import status as s\n"
OK = "s.item('a', 'PASS', evidence='x')"


class Neg(unittest.TestCase):
    def setUp(self):
        os.environ["STATUS_DIR"] = "build/neg/status"
        shutil.rmtree(status.status_dir(), ignore_errors=True)

    def run_checker(self, body):
        r = subprocess.run(STATUS + [PRE + body], capture_output=True, text=True)
        return r.returncode, status.load("t")

    def expect(self, body, verdict):
        rc, d = self.run_checker(body)
        self.assertEqual((rc, d["verdict"]), (status.EXIT[verdict], verdict), d["reasons"])
        return d

    def test_baseline_passes(self):
        self.expect(f"sys.exit(s.write('t', [{OK}]))", "PASS")

    def test_empty_items(self):
        self.expect("sys.exit(s.write('t', []))", "FAIL")

    def test_crash_before_write(self):
        self.expect("raise RuntimeError", "FAIL")

    def test_crash_after_write(self):
        self.expect(f"s.write('t', [{OK}]); raise RuntimeError", "FAIL")

    def test_no_file_but_exit_0(self):
        self.expect("pass", "FAIL")

    def test_stale_file_is_not_reused(self):
        self.expect(f"sys.exit(s.write('t', [{OK}]))", "PASS")
        self.expect("pass", "FAIL")

    def test_truncated_file(self):
        self.expect(f"s.write('t', [{OK}]); (s.status_dir() / 't.json').write_text('{{')", "FAIL")

    def test_fail_item(self):
        self.expect(f"sys.exit(s.write('t', [{OK}, s.item('b', 'FAIL', reason='r')]))", "FAIL")

    def test_not_run_item(self):
        self.expect(f"sys.exit(s.write('t', [{OK}, s.item('b', 'NOT_RUN', reason='r')]))", "INCOMPLETE")

    def test_only_skipped(self):
        self.expect("sys.exit(s.write('t', [s.item('b', 'SKIP', reason='r')]))", "INCOMPLETE")

    def test_malformed_items(self):
        for bad in ("s.item('b', 'PASS')", "s.item('b', 'SKIP')", "s.item('b', 'WAIVED', reason='r')",
                    "s.item('b', 'pass', evidence='x')", OK):
            with self.subTest(bad):
                d = self.expect(f"sys.exit(s.write('t', [{OK}, {bad}]))", "FAIL")
                self.assertEqual(d["items"][0]["id"], "checker-ran")

    def test_edited_afterwards(self):
        def edit(fn):
            status.write("t", [status.item("a", "PASS", evidence="x"), status.item("b", "FAIL", reason="r")])
            fn()
            with self.assertRaises(ValueError):
                status.load("t")
        f = status.status_dir() / "t.json"
        edit(lambda: f.write_text(json.dumps({**json.loads(f.read_text()), "verdict": "PASS"})))
        edit(lambda: (status.status_dir() / "evidence/t/a.log").write_text("y"))


if __name__ == "__main__":
    unittest.main()
