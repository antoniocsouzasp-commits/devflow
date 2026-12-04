"""Synthetic supervised records for read-only monitor tests."""

import json
import os
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from devflow.development.workflow import File, digest
from devflow.monitor import inspect_root
from devflow.monitor.artifacts import RECORD_LIMIT, InvalidArtifact

BASELINE = "a" * 40
COMMIT = "b" * 40
PATH = "tests/example.py"
SOURCE = File(False, b"synthetic source marker\n")
ORIGINAL = File(False, b"older synthetic source\n")
TASK_ID = "DF-EXAMPLE-R1"
PASSED = "quality-passed-review-required"
FAILED = "quality-failed-review-required"


class MonitorTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.run = self.root / TASK_ID
        self.task_sha = self.write(
            "task.json",
            {
                "version": 1,
                "task_id": TASK_ID,
                "baseline": BASELINE,
                "objective": "synthetic private objective",
                "allowed_paths": ["tests/"],
                "acceptance_criteria": ["synthetic criterion"],
            },
        )
        self.write(
            "prepared.json",
            {
                "task_id": TASK_ID,
                "baseline": BASELINE,
                "task_sha256": self.task_sha,
                "git_sha256": digest({}),
                "workspace": "/synthetic/workspace",
                "baseline_files": {},
            },
        )

    def write(self, path: str, value: object) -> str:
        destination = self.run / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        raw = (json.dumps(value, indent=2) + "\n").encode()
        destination.write_bytes(raw)
        return sha256(raw).hexdigest()

    def attempt(self) -> dict:
        return inspect_root(self.root)["attempts"][0]

    def collect(
        self,
        paths: tuple[str, ...] = (PATH,),
        *,
        before: File | None = None,
        after: File | None = SOURCE,
    ) -> str:
        return self.collect_changes(dict.fromkeys(paths, (before, after)))

    def collect_changes(
        self,
        files: dict[str, tuple[File | None, File | None]],
    ) -> str:
        baseline = {path: old.identity() for path, (old, _) in files.items() if old}
        tree = {path: new.identity() for path, (_, new) in files.items() if new}
        self.write(
            "prepared.json",
            {
                "task_id": TASK_ID,
                "baseline": BASELINE,
                "task_sha256": self.task_sha,
                "git_sha256": digest({}),
                "workspace": "/synthetic/workspace",
                "baseline_files": baseline,
            },
        )
        candidate = {
            "task_id": TASK_ID,
            "task_sha256": self.task_sha,
            "baseline": BASELINE,
            "tree_sha256": digest(tree),
            "changed": [
                {"path": path, "before": baseline.get(path), "after": tree.get(path)}
                for path in sorted(files)
            ],
        }
        self.candidate_sha = digest(candidate)
        self.write(
            "collection/candidate.json",
            {
                "candidate": candidate,
                "candidate_sha256": self.candidate_sha,
                "review": {
                    path: {
                        "before": old.evidence() if old else None,
                        "after": new.evidence() if new else None,
                    }
                    for path, (old, new) in files.items()
                },
            },
        )
        return self.candidate_sha

    def authorize(self) -> None:
        self.write(
            "validation/authorization.json",
            {
                "candidate_sha256": self.candidate_sha,
            },
        )

    def quality(self, state: str = PASSED) -> str:
        codes = {"git-whitespace": 1, "isolation": 0}
        if state == "validation-required":
            codes["isolation"] = 1
        else:
            codes.update(
                dict.fromkeys(("pytest", "coverage", "ruff", "ruff-format", "mypy"), 0)
            )
            if state == FAILED:
                codes["pytest"] = 1
        self.quality_sha = self.write(
            "validation/quality.json",
            {
                "candidate_sha256": self.candidate_sha,
                "state": state,
                "human_approved": False,
                "checks": {
                    name: {
                        "returncode": code,
                        "truncated": False,
                        "output": "synthetic log secret" if name == "pytest" else "",
                    }
                    for name, code in codes.items()
                },
            },
        )
        return self.quality_sha

    def promote(
        self,
        approval_overrides: dict[str, object] | None = None,
        result_overrides: dict[str, object] | None = None,
        *,
        checkpoint: int = 14,
        version: int = 1,
        changes: object = None,
    ) -> None:
        common = {
            "version": version,
            "task_id": TASK_ID,
            "checkpoint": checkpoint,
            "autonomous_execution_authorized": False,
        }
        manifest = (
            {"approved_changes": changes}
            if version == 2
            else {
                "source_sha256": SOURCE.identity()["sha256"],
                "approved_path": PATH,
            }
        )
        approval_sha = self.write(
            "promotion/approval.json",
            {
                **common,
                **manifest,
                "baseline": BASELINE,
                "candidate_sha256": self.candidate_sha,
                "quality_sha256": self.quality_sha,
                "decision": "approved-for-promotion",
                "human_approved": True,
                "approval_method": "operator-executed-promotion",
                "approved_at": "2026-12-04T21:53:28.756633+00:00",
                **(approval_overrides or {}),
            },
        )
        self.write(
            "promotion/result.json",
            {
                **common,
                "state": "promoted",
                "commit": COMMIT,
                "remote_commit": COMMIT,
                "approval_sha256": approval_sha,
                "completed_at": "2026-12-04T16:53:38.898448-05:00",
                "production_deployment": False,
                **(result_overrides or {}),
            },
        )

    def test_lifecycle(self) -> None:
        self.assertEqual(self.attempt()["state"], "prepared")
        candidate = self.collect()
        self.assertEqual(self.attempt()["state"], "collected")
        self.assertEqual(self.attempt()["candidate_sha256"], candidate)
        self.authorize()
        self.assertEqual(self.attempt()["state"], "validation-required")
        self.assertEqual(self.attempt()["evidence"], "incomplete")
        self.quality("validation-required")
        self.assertEqual(self.attempt()["state"], "validation-required")
        self.assertEqual(self.attempt()["evidence"], "complete")
        self.quality(FAILED)
        self.assertEqual(self.attempt()["state"], FAILED)
        outcomes = {
            check["name"]: check["outcome"]
            for check in self.attempt()["quality_checks"]
        }
        self.assertEqual(outcomes["pytest"], "failed")
        self.assertEqual(outcomes["git-whitespace"], "passed")
        self.quality()
        self.assertEqual(self.attempt()["state"], PASSED)
        self.assertIsNone(self.attempt()["human_approved"])

    def test_coherent_promotion(self) -> None:
        self.collect()
        self.authorize()
        self.quality()
        self.promote()
        item = self.attempt()
        self.assertEqual(item["state"], "promoted")
        self.assertEqual(item["evidence"], "complete")
        self.assertIs(item["human_approved"], True)
        self.assertEqual(
            item["promotion"],
            {
                "version": 1,
                "checkpoint": 14,
                "local_commit": COMMIT,
                "reported_remote_commit": COMMIT,
                "remote_verification": "stored-evidence-only",
            },
        )
        self.assertEqual(
            item["timestamps"]["approved_at"], "2026-12-04T21:53:28.756633+00:00"
        )
        self.assertTrue(all(value is None for value in item["telemetry"].values()))
        summary = json.dumps(item)
        for private in (
            "synthetic log secret",
            "synthetic private objective",
            "/synthetic/workspace",
            SOURCE.evidence()["base64"],
        ):
            self.assertNotIn(private, summary)

    def test_partial_promotion_and_missing_authorization(self) -> None:
        self.collect()
        self.quality()
        self.assertEqual(self.attempt()["state"], "collected")
        self.assertEqual(self.attempt()["issues"], {"authorization": "missing"})
        self.authorize()
        self.promote()
        (self.run / "promotion/result.json").unlink()
        item = self.attempt()
        self.assertEqual(item["state"], PASSED)
        self.assertEqual(item["issues"], {"result": "missing"})
        self.assertIs(item["human_approved"], True)
        self.assertIsNone(item["promotion"])
        (self.run / "promotion/approval.json").write_text("{}", encoding="utf-8")
        self.assertIsNone(self.attempt()["human_approved"])
        self.assertEqual(self.attempt()["evidence"], "invalid")
        self.promote()
        (self.run / "promotion/approval.json").unlink()
        item = self.attempt()
        self.assertEqual(item["state"], PASSED)
        self.assertEqual(item["issues"], {"approval": "missing"})
        self.assertIsNone(item["human_approved"])
        self.assertIsNone(item["promotion"])

    def test_other_positive_checkpoint_and_strict_integer_fields(self) -> None:
        self.collect()
        self.authorize()
        self.quality()
        self.promote(checkpoint=27)
        self.assertEqual(self.attempt()["promotion"]["checkpoint"], 27)
        for invalid in (True, 0, -1, 27.0, "27"):
            with self.subTest(checkpoint=invalid):
                self.promote({"checkpoint": invalid}, {"checkpoint": invalid})
                item = self.attempt()
                self.assertEqual(item["evidence"], "invalid")
                self.assertIsNone(item["human_approved"])
        self.promote(checkpoint=1, result_overrides={"checkpoint": True})
        self.assertEqual(self.attempt()["evidence"], "invalid")
        self.assertIsNone(self.attempt()["promotion"])

    def test_v2_exact_multifile_promotion(self) -> None:
        self.collect_changes(
            {
                "tests/added.py": (None, SOURCE),
                "tests/deleted.py": (ORIGINAL, None),
                "tests/modified.py": (ORIGINAL, File(True, SOURCE.contents)),
            }
        )
        self.authorize()
        self.quality()
        candidate = json.loads((self.run / "collection/candidate.json").read_bytes())
        changes = candidate["candidate"]["changed"]
        self.promote(version=2, changes=changes)
        item = self.attempt()
        self.assertEqual(item["state"], "promoted")
        self.assertEqual(item["promotion"]["version"], 2)
        self.assertIs(item["human_approved"], True)

        wrong_hash = deepcopy(changes)
        wrong_hash[1]["before"]["sha256"] = "c" * 64
        wrong_flag = deepcopy(changes)
        wrong_flag[2]["after"]["executable"] = 1
        for manifest in (
            changes[:-1],
            [*changes, changes[0]],
            changes[::-1],
            wrong_hash,
            wrong_flag,
        ):
            with self.subTest(manifest=manifest):
                self.promote(version=2, changes=manifest)
                item = self.attempt()
                self.assertEqual(item["state"], PASSED)
                self.assertEqual(item["evidence"], "invalid")
                self.assertIsNone(item["human_approved"])

        self.promote(version=2, changes=changes, result_overrides={"version": 1})
        item = self.attempt()
        self.assertEqual(item["state"], PASSED)
        self.assertEqual(item["evidence"], "invalid")
        self.assertIsNone(item["promotion"])
        self.assertIs(item["human_approved"], True)

    def test_pathological_json_is_invalid(self) -> None:
        self.collect()
        self.authorize()
        self.quality()
        for raw in (
            b'{"checkpoint":',
            b'{"checkpoint":' + b"[" * 80 + b"0" + b"]" * 80 + b"}",
            b'{"checkpoint":' + b"[" * 10000 + b"0" + b"]" * 10000 + b"}",
            b'{"checkpoint":' + b"9" * 5000 + b"}",
            b'{"checkpoint":1e' + b"9" * 100 + b"}",
        ):
            with self.subTest(raw=raw[:32], size=len(raw)):
                self.promote()
                (self.run / "promotion/approval.json").write_bytes(raw)
                item = self.attempt()
                self.assertEqual(item["state"], PASSED)
                self.assertEqual(item["issues"], {"approval": "invalid"})
                self.assertIsNone(item["human_approved"])

    def test_invalid_promotion_bindings(self) -> None:
        self.collect()
        self.authorize()
        self.quality()
        for key, value in {
            "task_id": "DIFFERENT",
            "baseline": "c" * 40,
            "candidate_sha256": "c" * 64,
            "quality_sha256": "c" * 64,
            "source_sha256": "c" * 64,
            "approved_path": "tests/another.py",
            "human_approved": False,
            "approved_at": "2026-12-04T21:53:28",
            "version": 2,
        }.items():
            with self.subTest(approval_key=key):
                self.promote({key: value})
                self.assertEqual(self.attempt()["state"], PASSED)
                self.assertEqual(self.attempt()["evidence"], "invalid")
        for key, value in {
            "task_id": "DIFFERENT",
            "checkpoint": 15,
            "state": "failed",
            "approval_sha256": "c" * 64,
            "remote_commit": "c" * 40,
            "commit": "bad",
            "completed_at": "2026-12-04T16:53:28.756632-05:00",
            "production_deployment": True,
        }.items():
            with self.subTest(result_key=key):
                self.promote(result_overrides={key: value})
                self.assertEqual(self.attempt()["state"], PASSED)
                self.assertEqual(self.attempt()["evidence"], "invalid")

    def test_raw_record_digests(self) -> None:
        self.collect()
        self.authorize()
        self.quality()
        for name in ("promotion/approval.json", "validation/quality.json"):
            with self.subTest(record=name):
                self.promote()
                path = self.run / name
                path.write_bytes(path.read_bytes() + b" ")
                self.assertEqual(self.attempt()["evidence"], "invalid")

    def test_modified_file_can_promote_and_deleted_file_cannot(self) -> None:
        for after, expected in ((SOURCE, "promoted"), (None, PASSED)):
            with self.subTest(after=after):
                self.collect(before=ORIGINAL, after=after)
                self.authorize()
                self.quality()
                self.promote()
                self.assertEqual(self.attempt()["state"], expected)
                if after is None:
                    self.assertEqual(self.attempt()["issues"], {"promotion": "invalid"})

    def test_failed_quality_and_multifile_candidate_cannot_promote(self) -> None:
        for paths, state in (((PATH,), FAILED), ((PATH, "tests/other.py"), PASSED)):
            with self.subTest(paths=paths, state=state):
                self.collect(paths)
                self.authorize()
                self.quality(state)
                self.promote()
                self.assertEqual(self.attempt()["state"], state)
                self.assertEqual(self.attempt()["evidence"], "invalid")

    def test_malformed_conflicting_and_unsafe_records(self) -> None:
        self.collect()
        self.authorize()
        self.quality()
        quality = self.run / "validation/quality.json"
        original = quality.read_bytes()
        conflict = json.loads(original)
        conflict["checks"]["pytest"]["returncode"] = 1
        for raw in (b'{"state":1,"state":2}', b"\xff", json.dumps(conflict).encode()):
            with self.subTest(raw=raw[:20]):
                quality.write_bytes(raw)
                self.assertEqual(self.attempt()["state"], "validation-required")
                self.assertEqual(self.attempt()["issues"], {"quality": "invalid"})
        quality.unlink()
        self.assertEqual(self.attempt()["evidence"], "incomplete")
        os.mkfifo(quality)
        self.assertEqual(self.attempt()["issues"], {"quality": "invalid"})
        quality.unlink()
        outside = self.root / "outside.json"
        outside.write_bytes(original)
        quality.symlink_to(outside)
        self.assertEqual(self.attempt()["issues"], {"quality": "invalid"})
        quality.unlink()
        os.link(outside, quality)
        self.assertEqual(self.attempt()["issues"], {"quality": "invalid"})

    def test_candidate_bytes_and_paths_are_checked(self) -> None:
        self.collect()
        record = self.run / "collection/candidate.json"
        value = json.loads(record.read_bytes())
        value["review"][PATH]["after"]["base64"] = "ZmFrZQ=="
        self.write("collection/candidate.json", value)
        self.assertEqual(self.attempt()["issues"], {"candidate": "invalid"})
        self.collect(("../example.py",))
        self.assertEqual(self.attempt()["issues"], {"candidate": "invalid"})

    def test_bound_and_symlink_directories(self) -> None:
        collection = self.run / "collection"
        collection.symlink_to(self.root, target_is_directory=True)
        self.assertEqual(self.attempt()["issues"], {"candidate": "invalid"})
        with self.assertRaises(OSError):
            inspect_root(collection)
        with self.assertRaises(InvalidArtifact):
            inspect_root(self.root / ".." / self.root.name)
        (self.run / "task.json").write_bytes(b" " * (RECORD_LIMIT + 1))
        self.assertEqual(self.attempt()["issues"]["task"], "invalid")
