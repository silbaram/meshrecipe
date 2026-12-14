"""Run the packaged skill alone, without a project checkout or a prior library."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .skill_discovery import observe
else:
    from skill_discovery import observe

SKILL = Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe"


class DiscoveryTest(unittest.TestCase):
    """Offline event fixtures. Only the separate live probe calls Codex."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve() / "test-cd-run" / "시험 프로젝트"
        self.relative = ".agents/skills/meshrecipe/SKILL.md"
        self.target = self.project / self.relative
        self.target.parent.mkdir(parents=True)
        self.header = "---\nname: meshrecipe\ndescription: test\n---\n"
        self.content = self.header + "\n# MeshRecipe\nfirst\nlast\n"
        self.target.write_text(self.content, encoding="utf-8")
        self.reply = dict(type="item.completed", item=dict(type="agent_message", text="MeshRecipe"))
        self.end = dict(type="turn.completed")

    def read(self, **changes):
        item = dict(id="item_2", type="command_execution", exit_code=0,
                    command=r"Get-Content .agents\skills\meshrecipe\SKILL.md",
                    aggregated_output=self.content)
        return dict(type="item.completed", item={**item, **changes})

    def result(self, *reads):
        return observe([*reads, self.reply, self.end], self.target)

    def test_no_read_and_unrelated_skill(self):
        self.assertEqual(self.result(), (False, "MeshRecipe", None))
        other = self.read(command="cat other/SKILL.md", aggregated_output="name: meshrecipe-other")
        self.assertIs(self.result(other)[0], False)

    def test_full_project_read_with_retry(self):
        failure = self.read(id="item_1", exit_code=-1)
        self.assertIsNone(self.result(failure)[0])
        self.assertIsNone(self.result(self.read(status="failed"))[0])
        output = "\ufeff" + self.content.replace("\n", "\r\n") + "\r\n"
        for path in (self.relative, "./" + self.relative, str(self.target),
                     self.target.as_posix(), str(self.target).replace("\\", "\\\\")):
            with self.subTest(path=path):
                event = self.read(command=f"Get-Content -LiteralPath '{path}' -Raw", aggregated_output=output)
                read, answer, proof = self.result(failure, event)
                self.assertIs(read, True)
                self.assertEqual(answer, "MeshRecipe")
                self.assertEqual(proof["id"], "item_2")
                self.assertEqual(proof["command"], event["item"]["command"])
                self.assertEqual(proof["skill_sha256"], proof["output_sha256"])
        combined = self.read(aggregated_output="before\n" + self.content + "after\n")
        self.assertIs(self.result(combined)[0], True)

    def test_partial_or_stale_body(self):
        for content in ("", self.header, self.content[:-3], self.content.replace("first", "stale")):
            with self.subTest(content=content):
                event = self.read(command=f"Get-Content {self.relative} -TotalCount 4", aggregated_output=content)
                read, _, proof = self.result(event)
                self.assertIsNone(read)
                self.assertFalse(proof["full_document"])
        self.target.write_text(self.header, encoding="utf-8")
        with self.assertRaises(ValueError):
            self.result(self.read(aggregated_output=self.header))

    def test_identical_body_from_another_location(self):
        for prefix in ("$HOME/", "../", "C:/other/", "/tmp/", "~/", "other/", "other\\"):
            with self.subTest(prefix=prefix):
                event = self.read(command=f"cat '{prefix}{self.relative}'")
                read, _, proof = self.result(event)
                self.assertIsNone(read)
                self.assertIsNone(proof["matched_path"])
        for cmd in (f"cd ..; cat {self.relative}", f"cat {self.relative} ~/{self.relative}",
                    f"cat {self.relative}.old"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.result(self.read(command=cmd))[0])

    def test_incomplete_turn(self):
        comment = dict(type="item.completed", item=dict(self.reply["item"], phase="commentary"))
        started = dict(self.read(), type="item.started")
        for events in ([started, self.reply, self.end], [self.read(), self.reply], [self.read(), comment, self.end],
                       [self.read(), dict(type="turn.failed"), self.reply, self.end]):
            self.assertIsNone(observe(events, self.target)[0])


class InstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.workspace = self.home / "새 작업"
        self.workspace.mkdir()
        self.skill = self.home / ".agents/skills/meshrecipe"
        shutil.copytree(SKILL, self.skill, ignore=shutil.ignore_patterns("__pycache__"))
        self.env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                        BLENDER_EXE=sys.executable, PYTHONUTF8="1")
        self.env.pop("MESHRECIPE_HOME", None)
        self.env.pop("BLENDER_FOURVIEW_HOME", None)

    def cli(self, script, *args):
        res = subprocess.run([sys.executable, "-B", self.skill / "scripts" / script, *args],
                             cwd=self.workspace, capture_output=True, encoding="utf-8", env=self.env)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def test_install_and_both_routes(self):
        info = json.loads(self.cli("job.py", "doctor"))
        home = self.home / ".meshrecipe"
        self.assertEqual(Path(info["library"]), home / "library")
        self.assertEqual(len(info["roles"]), 8)
        self.assertFalse(home.exists())
        img = self.workspace / "시안.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\n")
        for route, spec in (("simple", ["medium", "low", "medium", "medium"]),
                            ("precision", ["high", "high", "xhigh", "high"])):
            job = Path(info["runs"]) / route
            self.cli("job.py", "start", "--job", job, "--route", route, "--reason", "test",
                     "--reference", img)
            meta = json.loads((job / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["library"], info["library"])
            roles = [meta["analyst"], *meta["agents"], meta["reviewer"]]
            self.assertEqual([a["effort"] for a in roles], spec)
            self.assertEqual(meta["matches"], [])
        self.assertFalse((self.skill / "library").exists())

    def test_prior_user_data_is_still_visible(self):
        previous = self.home / ".blender-fourview" / "library"
        previous.mkdir(parents=True)
        self.assertEqual(Path(json.loads(self.cli("job.py", "doctor"))["library"]), previous)
        modern = self.home / ".meshrecipe"
        modern.mkdir()
        self.assertEqual(Path(json.loads(self.cli("job.py", "doctor"))["library"]), modern / "library")

    def test_library_paths(self):
        old = self.workspace / "library"
        (old / "items/case-v001").mkdir(parents=True)
        (old / "items/case-v001/manifest.json").touch()
        (old / "index.html").touch()
        self.assertEqual(Path(json.loads(self.cli("job.py", "doctor"))["library"]), old)
        custom = self.workspace / "custom"
        self.env["MESHRECIPE_HOME"] = str(custom)
        self.cli("library.py", "index")
        self.assertTrue((custom / "library/index.html").is_file())
        self.assertEqual((old / "index.html").stat().st_size, 0)
        self.assertEqual(Path(json.loads(self.cli("job.py", "doctor"))["runs"]), custom / "runs")


if __name__ == "__main__":
    unittest.main()
