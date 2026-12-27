"""Offline regression checks. Use a real app for the pinned-digest test."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SUMS = ROOT / "firmware/preflight/SHA256SUMS"
APP = ROOT / ".local/preflight/bluecheck-4m.bin"


class Evidence(unittest.TestCase):
    def test_split_boot(self):
        lines = [b"BLUECHECK BLOOD C6 160 " + x for x in (b"A", b"B")] * 6

        def capture(seq):
            return subprocess.run([sys.executable, ROOT / "tooling/check-heartbeats.py"],
                                  input=b"\r\n".join(seq), capture_output=True)

        for boot in (b"ROM boot", b"ESP-ROM:esp32c6-20220919", b"rst:0x1 (POWERON),boot:0xc"):
            with self.subTest(boot=boot):
                self.assertEqual(capture([boot] + lines).returncode, 0)
                bad = capture(lines[:6] + [boot] + lines[6:])
                self.assertEqual(bad.returncode, 1)
                self.assertIn(b"reset", bad.stderr)

    @unittest.skipUnless(APP.is_file(), "build preflight for the packed app comparison")
    def test_pinned_digest(self):
        def verify(directory):
            return subprocess.run(["sha256sum", "-c", SUMS], cwd=directory, capture_output=True)

        self.assertEqual(verify(APP.parent).returncode, 0)
        with tempfile.TemporaryDirectory(dir=ROOT / ".local") as temp:
            damaged = bytearray(APP.read_bytes())
            damaged[-1] ^= 1
            (Path(temp) / APP.name).write_bytes(damaged)
            self.assertEqual(verify(temp).returncode, 1)


if __name__ == "__main__":
    unittest.main()
