"""Fixed-sample surface review should publish only complete candidate comparisons."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import quality_gate
from records import digest, read, write
import surface
from test_silhouette import write_png


def plan():
    common = dict(direction=[0, 1, 0], points_mm=[[0, -20, 0], [1, -20, 0], [2, -20, 0]])
    return dict(views=[dict(name="rake", eye=[1, -2, 0], center_mm=[0, 0, 0], span_mm=45)],
                checks=[dict(**common, name="groove", kind="depth", rim="seal", floor="back", range_mm=[1, 7]),
                        dict(**common, name="plate", kind="fit", panel="lid", seat="body", range_mm=[-.1, .5]),
                        dict(**common, name="turn", kind="curve", mesh="shell", min_turn_deg=15, max_step_deg=12)])


class SurfaceTest(unittest.TestCase):
    def test_geometry_inputs(self):
        surface.validate(plan())
        for change in (dict(points_mm=[[0, 2, 0], [1, 3, 0]]), dict(points_mm=[[0, 2, 0]]),
                       dict(direction=[0, 0, 0]), dict(direction=[0, True, 1]), dict(kind="typo"),
                       dict(range_mm=[1, -1]), dict(range_mm=[0, float("nan")]), dict(rim=" "),
                       dict(name="plate"), dict(ignored=True)):
            p = plan()
            p["checks"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                surface.validate(p)
        for change in (dict(span_mm=-1), dict(eye=[0,0,0]), dict(center_mm=[1,2])):
            p = plan()
            p["views"][0].update(change)
            with self.assertRaises(ValueError):
                surface.validate(p)

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(surface, "SIZE", 2))
        self.args = SimpleNamespace(job=root, checks=root/"probe.json", out=root/"out")
        write(self.args.checks, plan())
        (root/"art").write_bytes(b"fixture")
        write(root/"job.json", dict(references={"art": digest(root/"art")}))
        versions = {}
        for name in ("base", "refined"):
            folder = root/name/"v01"
            (folder/"review").mkdir(parents=True)
            path = folder/"review/model.glb"
            path.write_bytes(name.encode())
            write(folder.parent/"result.json", {"hashes": {"review/model.glb": digest(path)}})
            versions[name] = (folder, name, {"source": {"objects": 5}})
        self.enterContext(patch.object(quality_gate, "collect", return_value=(versions, {})))

    def measure(self, problem=None):
        def invoke(exe, script, args, temp, log):
            if script.name == "board_blender.py":
                if problem == "board":
                    raise ValueError("이미지를 읽지 못했습니다.")
                for item in read(args[0])["boards"]:
                    self.joined = [Path(path).parent.name for path in item["renders"]]
                    write_png(Path(item["out"]), (4,2), lambda x,y: bytes([0,0,0,255]))
                return
            src, checks, out = args
            rows = [dict(name=r["name"], kind=r["kind"], values=[], status="unresolved", note="가림")
                    for r in read(checks)["checks"]]
            result = dict(glb_sha256=digest(src), checks_sha256=digest(checks), objects=5, rows=rows)
            if out.name == "refined":
                if problem == "hash":
                    result["checks_sha256"] = "0"*64
                if problem == "skip":
                    rows.pop()
                if problem == "empty":
                    rows[0]["status"] = "pass"
                if problem == "tamper":
                    self.args.checks.write_text("{}")
                if problem == "image":
                    write(out/"measurements.json", result)
                    return
            write(out/"measurements.json", result)
            alpha = 0 if problem == "blank" and out.name == "refined" else 255
            write_png(out/"01.png", (2,2), lambda x,y: bytes([0,0,0,alpha]))
            if problem == "crop" and out.name == "refined":
                write_png(out/"01.png", (2,1), lambda x,y: bytes([0,0,0,255]))
        surface.run(self.args, lambda: "blender", invoke)

    def test_candidates_are_also_joined_side_by_side(self):
        self.measure()
        self.assertEqual(self.joined, ["base", "refined"])
        self.assertTrue((self.args.out/"board/01.png").is_file())
        self.assertIn("(board/01.png)", (self.args.out/"report.md").read_text(encoding="utf-8"))

    def test_measurements_survive_a_missing_board(self):
        self.measure("board")
        self.assertTrue((self.args.out/"surface.json").is_file())
        self.assertNotIn("(board/", (self.args.out/"report.md").read_text(encoding="utf-8"))
        self.assertIn("나란히 보기 생략", sys.stdout.getvalue())

    def test_unresolved_is_not_a_pass(self):
        self.measure()
        root = self.args.out
        result = read(root/"surface.json")
        self.assertEqual(set(result), {"base","refined"})
        self.assertEqual(result["refined"]["rows"][0]["status"], "unresolved")
        self.assertIn("측정 불가", (root/"report.md").read_text(encoding="utf-8"))
        self.assertEqual(digest(root/"checks.json"), digest(self.args.checks))
        with self.assertRaises(FileExistsError):
            self.measure()

    def test_incomplete_or_stale_measurements_do_not_publish(self):
        for problem in ("hash", "skip", "empty", "image", "blank", "crop", "tamper"):
            with self.subTest(problem=problem), self.assertRaises((OSError, ValueError)):
                self.measure(problem)
            self.assertFalse(self.args.out.exists())
