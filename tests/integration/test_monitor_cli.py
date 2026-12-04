"""Exercise the JSON CLI against a disposable, synthetic artifact root."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


class MonitorCliTest(unittest.TestCase):
    def test_deterministic_inspection_and_no_writes(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("DF-EXAMPLE-R2", "DF-EXAMPLE"):
                attempt = root / name
                attempt.mkdir()
                (attempt / "prepared.json").write_text("{}", encoding="utf-8")
            (root / "alias").symlink_to(root / "DF-EXAMPLE", target_is_directory=True)
            (root / "unrelated").mkdir()

            def snapshot() -> dict[Path, bytes]:
                return {path: path.read_bytes() for path in root.rglob("*.json")}

            before = snapshot()
            command = [sys.executable, "-B", "-m", "devflow.monitor", "--root"]
            project = Path(__file__).resolve().parents[2]
            env = {"PYTHONPATH": str(project / "src")}
            first = subprocess.run(
                [*command, str(root)], capture_output=True, check=True, env=env
            )
            second = subprocess.run(
                [*command, str(root)], capture_output=True, check=True, env=env
            )
            self.assertEqual(first.stdout, second.stdout)
            attempts = json.loads(first.stdout)["attempts"]
            self.assertEqual(
                [item["task_id"] for item in attempts], ["DF-EXAMPLE", "DF-EXAMPLE-R2"]
            )
            self.assertTrue(all(item["evidence"] == "incomplete" for item in attempts))
            self.assertTrue(all("parent_task_id" not in item for item in attempts))
            self.assertEqual(snapshot(), before)

            missing = root / "missing"
            result = subprocess.run(
                [*command, str(missing)], capture_output=True, check=False, env=env
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(
                json.loads(result.stdout)["error"], "unreadable-artifact-root"
            )
            self.assertFalse(missing.exists())
