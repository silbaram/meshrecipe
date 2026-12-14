"""Run the packaged skill alone, without a project checkout or a prior library."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe"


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
