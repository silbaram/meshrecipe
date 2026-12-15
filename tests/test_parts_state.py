"""Only disposable packages are used. The Blender subprocess is replaced with a local audit."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

if __package__:
    from .test_part_schema import DOC, SOURCE, parts
else:
    from test_part_schema import DOC, SOURCE, parts
import records


class PartStateTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.src = self.home / "source"
        self.src.mkdir()
        (self.src / "part.py").write_bytes(SOURCE.encode())
        records.write(self.src / "manifest.json", DOC)
        self.name = DOC["id"]
        self.candidate = parts.propose(self.home, self.src)
        self.package = parts.folder(self.home, self.name)
        self.receipt = self.package / "state.json"
        self.sha = self.candidate["manifest"]

    def simulate_build(self, exe, script, argv, root, log):
        rows = records.read(root / "worker.json")["instances"]
        snapshot = Path(rows[0]["path"])
        self.assertNotEqual(snapshot, self.package)
        self.assertEqual({f.name for f in snapshot.iterdir()}, {"part.py", "manifest.json"})
        self.assertEqual(records.digest(snapshot / "manifest.json"), self.sha)
        self.assertEqual((snapshot / "part.py").read_bytes(), SOURCE.encode())
        out = root / "result"
        out.mkdir()
        (out / "angle.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(32))
        instances = [dict(name=r["name"], params=r["params"], signature="a" * 64) for r in rows]
        records.write(out / "audit.json", dict(passed=True, reimport=dict(passed=True),
                      locks=dict(passed=True), blender="fixture", instances=instances))
        return snapshot

    def certify(self, invoke=None):
        with mock.patch("job.blender_exe", return_value="fixture"), \
                mock.patch("job.invoke", side_effect=invoke or self.simulate_build):
            return parts.certify(self.home, self.name, True, self.sha)

    def test_repeated_verification_still_checks_review(self):
        expected = self.certify()
        with mock.patch("parts.worker", side_effect=AssertionError("already verified")):
            for reviewed, sha in ((False, self.sha), (True, "0" * 64), (True, None)):
                with self.subTest(reviewed=reviewed, sha=sha), self.assertRaises(ValueError):
                    parts.certify(self.home, self.name, reviewed, sha)
            self.assertEqual(parts.certify(self.home, self.name, True, self.sha), expected)

    def test_candidate_cannot_lose_code_pin_or_gain_verified_status(self):
        for change in (dict(id="another-v001"), dict(status="pending"), dict(previous="verified"),
                       dict(status="archived", previous="bogus"), dict(status="verified",
                            proof={"part.py": records.digest(self.package / "part.py")})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                records.write(self.receipt, dict(self.candidate, **change), replace=True)
                parts.state_of(self.package)
        manifest = self.package / "manifest.json"
        records.write(manifest, dict(DOC, preview="angle.png"), replace=True)
        records.write(self.receipt, dict(self.candidate, manifest=records.digest(manifest)), replace=True)
        with mock.patch("parts.worker") as worker, self.assertRaises(ValueError):
            parts.certify(self.home, self.name, True, records.digest(manifest))
        worker.assert_not_called()

    def test_stop_before_repeat_if_original_or_snapshot_changes(self):
        for original in (False, True):
            def change(*args):
                snapshot = self.simulate_build(*args)
                target = self.package if original else snapshot
                (target / "part.py").write_bytes(SOURCE.encode() + b"# changed")

            invoke = mock.Mock(side_effect=change)
            with self.subTest(original=original), self.assertRaises(ValueError):
                self.certify(invoke)
            self.assertEqual(invoke.call_count, 1)
            self.assertEqual(records.read(self.receipt), self.candidate)

    def test_restore_requires_both_successful_audits_and_matching_signature(self):
        self.certify()
        archived = parts.transition(self.home, self.name, "archive")
        for key in archived["proof"]:
            state = deepcopy(archived)
            del state["proof"][key]
            records.write(self.receipt, state, replace=True)
            with self.subTest(key=key), self.assertRaises(ValueError):
                parts.transition(self.home, self.name, "restore")
            self.assertEqual(records.read(self.receipt)["status"], "archived")
        key = next(k for k in archived["proof"] if "/repeat/" in k)
        file = self.package / key
        audit = records.read(file)
        for change in (dict(passed="false"), dict(locks={"passed": False}), dict(reimport={"passed": False}),
                       dict(instances=audit["instances"][:1]), dict(blender="other"),
                       dict(instances=[dict(row, signature="b" * 64) for row in audit["instances"]])):
            records.write(file, dict(audit, **change), replace=True)
            archived["proof"][key] = records.digest(file)
            records.write(self.receipt, archived, replace=True)
            with self.subTest(change=change), self.assertRaises(ValueError):
                parts.transition(self.home, self.name, "restore")
            self.assertEqual(records.read(self.receipt)["status"], "archived")

    def test_archive_and_restore_candidate_preserves_sources_without_promotion(self):
        origin = dict(source="studio:wheel-v001", revision="0" * 64,
                      files={key: records.digest(self.src / key) for key in ("manifest.json", "part.py")})
        for _ in range(2):
            st = parts.propose(self.home, self.src, origin)
            self.assertEqual(st["origin"], self.candidate["origin"])
            self.assertEqual(st["also_seen"], [origin])
        parts.transition(self.home, self.name, "archive")
        with self.assertRaises(ValueError):
            self.certify()
        self.assertEqual(parts.transition(self.home, self.name, "restore"), st)
        with self.assertRaises(ValueError):
            parts.pack(self.home, self.name, self.home / "out")
        records.write(self.src / "manifest.json", dict(DOC, title="edited"), replace=True)
        with self.assertRaisesRegex(ValueError, "변경"):
            parts.propose(self.home / "other", self.src, origin)

    def test_failed_or_tampered_pack_is_not_published_and_can_be_retried(self):
        state = self.certify()
        out = self.home / "out"
        dest = out / "parts" / self.name

        def change(src, dst):
            records.copy(src, dst)
            if dst.name == "angle.png":
                dst.write_bytes(b"changed")

        with mock.patch("parts.copy", side_effect=change), self.assertRaises(ValueError):
            parts.pack(self.home, self.name, out)
        self.assertFalse(dest.exists())
        parts.pack(self.home, self.name, out)
        records.verify(dest, records.read(dest / "manifest.json")["files"])
        self.assertEqual(records.digest(dest / "angle.png"), state["proof"]["angle.png"])
        with self.assertRaises(FileExistsError):
            parts.pack(self.home, self.name, out)
