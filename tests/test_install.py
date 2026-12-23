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
    from .skill_discovery import observe, observe_claude
else:
    from skill_discovery import observe, observe_claude

SKILL = Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe"


class DiscoveryTest(unittest.TestCase):
    """Offline event fixtures. Only the separate live probe calls Codex or Claude Code."""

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


class ClaudeDiscoveryTest(unittest.TestCase):
    """Offline stream-json fixtures for the same verdicts."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name).resolve() / "시험 프로젝트/.claude/skills/meshrecipe/SKILL.md"
        self.target.parent.mkdir(parents=True)
        self.body = "# MeshRecipe\nfirst\nlast"
        self.target.write_text(f"---\nname: meshrecipe\n---\n\n{self.body}\n", encoding="utf-8")
        self.end = dict(type="result", subtype="success", is_error=False, result="계획")

    def call(self, name="Skill", **arguments):
        block = dict(type="tool_use", id="toolu_1", name=name, input=arguments or dict(skill="meshrecipe"))
        return dict(type="assistant", message=dict(content=[block]))

    def loaded(self, body=None, folder=None, synthetic=True):
        text = f"Base directory for this skill: {folder or self.target.parent}\n\n{body or self.body}"
        return dict(type="user", isSynthetic=synthetic, message=dict(content=[dict(type="text", text=text)]))

    def result(self, *events):
        return observe_claude(events, self.target)

    def test_verified_load(self):
        for body in (self.body, self.body.replace("\n", "\r\n"), self.body + "\n\nARGUMENTS: 공구함"):
            with self.subTest(body=body):
                read, answer, proof = self.result(self.call(), self.loaded(body), self.end)
                self.assertIs(read, True)
                self.assertEqual(answer, "계획")
                self.assertEqual(proof["matched_path"], str(self.target.parent))

    def test_no_load(self):
        self.assertEqual(self.result(self.end), (False, "계획", None))
        other = self.call(skill="blender-image-to-3d")
        self.assertIs(self.result(other, self.loaded(folder="C:/other"), self.end)[0], False)

    def test_inconclusive_evidence(self):
        elsewhere = self.target.parents[3] / "other/meshrecipe"
        for events in ([self.call(), self.end], [self.call(), self.loaded(self.body[:-2]), self.end],
                       [self.call(), self.loaded(self.body + "stale"), self.end],
                       [self.call(), self.loaded(folder=elsewhere), self.end],
                       [self.call(), self.loaded(synthetic=False), self.end],
                       [self.call("Read", file_path=str(self.target)), self.end],
                       [self.call(), self.loaded()], [self.call(), self.loaded(), dict(self.end, is_error=True)]):
            with self.subTest(events=events):
                self.assertIsNone(self.result(*events)[0])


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

    def test_license_texts_and_blender_starters_ship_with_the_skill(self):
        licenses = self.skill / "LICENSES"
        self.assertEqual((licenses / "Apache-2.0.txt").read_bytes(),
                         (SKILL.parents[2] / "LICENSE").read_bytes())
        self.assertIn("END OF TERMS AND CONDITIONS",
                      (licenses / "GPL-3.0-or-later.txt").read_text(encoding="utf-8"))
        self.assertTrue((self.skill / "LICENSING.md").is_file())
        for name in ("assembly_base.py", "reuse_base.py", "surface_blender.py",
                     "clash_blender.py", "board_blender.py"):
            self.assertIn("# SPDX-License-Identifier: GPL-3.0-or-later",
                          (self.skill / "scripts" / name).read_text(encoding="utf-8"))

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

    def test_material_result_survives_legacy_windows_pipe(self):
        self.env["PYTHONIOENCODING"] = "cp949"
        home = self.workspace / "재질·도장🟠"
        result = json.loads(self.cli("material_library.py", "--home", home, "verify"))
        self.assertEqual(Path(result["root"]), home / "materials")

    def test_material_commands_in_standalone_install(self):
        self.assertIn("--apply", self.cli("material_sync.py", "push", "--help"))
        if __package__:
            from .test_material_format import DOC, PNG
        else:
            from test_material_format import DOC, PNG
        src = self.workspace / "도장"
        (src/"src").mkdir(parents=True)
        (src/"src/base.png").write_bytes(PNG)
        (src/"r.png").write_bytes(PNG)
        (src/"manifest.json").write_text(json.dumps(DOC), encoding="utf-8")
        def material(*args):
            return json.loads(self.cli("material_library.py", *args))
        self.assertEqual(material("register", src)["added_images"], 1)
        self.assertEqual(material("revise", src)["registered"], [])
        self.assertEqual(material("versions", "paint"), ["paint-v001"])
        self.assertEqual(Path(material("verify")["root"]), self.home/".meshrecipe/materials")
        out = self.workspace / "사본"
        material("restore", "paint-v001", "--out", out)
        self.assertEqual((out/"src/base.png").read_bytes(), PNG)
        rows = json.loads(self.cli("catalog.py", "search", "도장", "--kind", "material"))
        self.assertEqual([row["id"] for row in rows], ["paint-v001"])
        self.assertEqual(rows[0]["previews"]["base_color"], rows[0]["previews"]["roughness"])
        gallery = self.workspace / "재질.html"
        self.cli("catalog.py", "browse", "--kind", "material", "--out", gallery)
        page = gallery.read_text(encoding="utf-8")
        self.assertIn("material/paint-v001", page)
        self.assertIn('data-map="roughness"', page)
        self.assertFalse((self.skill / "materials").exists())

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
