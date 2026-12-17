"""G18 uses an actual CLI-produced copy, not the Comfy fixture literal."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "produce_g18_iris_evidence.py"


class G18IrisEvidenceTests(unittest.TestCase):
    def test_legacy_export_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "iris.csrecipe.json"
            cmd = [sys.executable, "-B", str(SCRIPT), "--out", str(out)]
            first = subprocess.run(cmd, capture_output=True, text=True, cwd=tmp, timeout=30)
            self.assertEqual(first.returncode, 0, first.stderr)
            expected = out.read_bytes()
            self.assertEqual(len(expected), 3352)
            self.assertEqual(sha256(expected).hexdigest(),
                             "8d033e4c43379d8444f3da61bddd37457345cd7b8d071bb2c46e25b7ca98938f")
            repeated = subprocess.run(cmd, capture_output=True, text=True, cwd=tmp, timeout=30)
            self.assertEqual(repeated.returncode, 1)
            self.assertEqual(out.read_bytes(), expected)
