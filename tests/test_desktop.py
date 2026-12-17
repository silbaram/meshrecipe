"""Engine handoff and receipt checks, with no engine installation or user assets."""
import copy
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/".agents/skills/meshrecipe/scripts"))
import game_desktop
import game_profiles
from records import write, read, digest

sys.path.insert(0, str(game_desktop.ADAPTERS / "EngineTests/tools"))


def module(name):
    path = game_desktop.ADAPTERS / "EngineTests/tools" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


check = module("check")
ue = module("unreal_import")


def png_bytes(value=100, width=1920, height=1080):
    def chunk(kind, data):
        return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data))
    header=struct.pack(">IIBBBBB",width,height,8,2,0,0,0)
    row=b"\0"+bytes([value,0,0])*(width-1)+bytes(3)
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",header)
            +chunk(b"IDAT",zlib.compress(row*height,1))+chunk(b"IEND",b""))


class DesktopTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def test_part_matching_preserves_meshes_for_slot_readback(self):
        def mesh(name):
            return SimpleNamespace(get_name=lambda: 'MR_Part_' + name,
                                   get_path_name=lambda: '/Game/' + name,
                                   get_bounds=lambda: SimpleNamespace(origin=(0, 0, 0)))
        parts = [mesh('Arm'), mesh('Head')]
        rows = [dict(name=name, center=[0, 0, 0]) for name in ('Head', 'Arm')]
        original = list(parts)
        with patch.object(ue, 'bind') as bind, patch.object(ue, 'vector', list):
            mapping = ue.match_parts(rows, parts, {})
            self.assertEqual(parts, original)
            self.assertEqual([r['asset'] for r in mapping], ['/Game/Head', '/Game/Arm'])
            self.assertEqual([c.args[0] for c in bind.call_args_list], original[::-1])
            with self.assertRaisesRegex(RuntimeError, 'Part name not unique'):
                ue.match_parts([rows[0], rows[0]], parts, {})
            self.assertEqual(parts, original)

    def test_thresholds(self):
        for engine in ("godot","unity","unreal"):
            for n in (1,10,49,50,100):
                expected = "combined" if n>=50 and engine!="unreal" else "lod"
                self.assertEqual(game_profiles.placement(engine,n)["mode"],expected)
                self.assertEqual(game_profiles.placement(engine,n,"on")["mode"],"combined")
                self.assertEqual(game_profiles.placement(engine,n,"off")["mode"],"lod")
        self.assertEqual(game_profiles.placement("godot",50,levels=1)["mode"],"instanced")
        self.assertEqual(game_profiles.placement("unity",1,levels=1)["mode"],"base")
        for value in (True,0,-1,1.2):
            with self.assertRaises(ValueError):
                game_profiles.placement("unity",value)

    def test_no_replacement_or_unverified_template(self):
        dst = self.root/"out"
        with self.assertRaises(ValueError):
            game_desktop.prepare(self.root,self.root,dst)
        self.assertFalse(dst.exists())
        dst.mkdir()
        (dst/"keep").write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            game_desktop.prepare(self.root,self.root,dst)
        self.assertEqual((dst/"keep").read_bytes(),b"keep")

    def test_check_help_from_template_and_standalone_copy(self):
        template = game_desktop.ADAPTERS / "EngineTests/tools"
        for name in ("check.py", "compare_optimization_images.py"):
            game_desktop.put(template/name, self.root/name)
        game_desktop.put(game_desktop.SCRIPTS/"game_evidence.py",self.root/"game_evidence.py")
        for folder in (template, self.root):
            result = subprocess.run([sys.executable,"-E","-s","-B",folder/"check.py","--help"],
                                    cwd=self.root,capture_output=True,check=True)
            self.assertIn(b"--repeat",result.stdout)

    def game(self):
        game = self.root/"game"
        game.mkdir()
        levels = []
        for i in range(4):
            folder = game/f"LOD{i}"
            folder.mkdir()
            for name in ("model.glb","model.fbx"):
                (folder/name).write_bytes(b"sample")
            h = digest(folder/"model.glb")
            levels.append(dict(lod=i,glb=f"LOD{i}/model.glb",fbx=f"LOD{i}/model.fbx",glb_sha256=h,
                               fbx_sha256=h,triangles=10-i,min_pixels=[480,210,80,0][i]))
            write(folder/"fbx.json",dict(textures=[],bindings={}))
        manifest = dict(source_sha256="test",levels=levels)
        manifest["profiles"] = game_profiles.create(game,manifest,"all",100)
        write(game/"manifest.json",manifest)
        return game

    def test_package_policy_and_binding(self):
        game = self.game()
        before = digest(game/"manifest.json")
        stage = self.root/"stage"
        game_desktop.game_files(game,stage)
        self.assertEqual(read(stage/"SourceModel/unity.json")["mode"],"combined")
        self.assertEqual(read(stage/"SourceModel/unreal.json")["mode"],"lod")
        self.assertEqual(read(stage/"SourceModel/manifest.json")["placement"]["instance_at"],50)
        self.assertEqual(before,digest(game/"manifest.json"))
        (game/"LOD1/model.fbx").write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            game_desktop.game_files(game,self.root/"bad")

    def test_invalid_texture(self):
        game = self.game()
        write(game/"LOD0/fbx.json",dict(textures=[dict(file="../side.py",sha256="x")]),replace=True)
        with self.assertRaises(ValueError):
            game_desktop.game_files(game,self.root/"invalid")

    def test_profiles_read_one_fbx_receipt_per_level(self):
        game = self.game()
        manifest = read(game/"manifest.json")
        fresh = self.root/"profiles"
        fresh.mkdir()
        with patch.object(game_profiles, "read", side_effect=lambda p: read(game/p.relative_to(fresh))) as load:
            game_profiles.create(fresh, manifest, "all", 100)
        self.assertEqual(load.call_count, 4)
        for engine in ("godot", "unity", "unreal"):
            self.assertEqual(read(fresh/f"{engine}.json"), read(game/f"{engine}.json"))

    def test_desktop_checks_all_godot_views_and_pivot_bindings(self):
        manifest = read(self.game()/"manifest.json")
        manifest["levels"][0]["objects"] = 4
        manifest["parts"] = dict(pivots_enabled=True, groups=[dict(name="Wheel",nodes=["Rim","Tire"])],
                                 colliders_enabled=True, colliders=[{}])
        common = dict(manifest_sha256="signature", source_sha256="test", passed=True)
        camera = dict(order=check.ORDER, boundaries_passed=True, passed=True, samples=241,
                      transitions=[{"from":a, "to":b, "passed":True}
                                   for a,b in zip(check.ORDER,check.ORDER[1:])])
        views = [dict(view=v,lod=i,passed=True,valid=True) for v in range(3) for i in range(1,4)]
        pairs = [{**r, "from":r["lod"]-1, "to":r["lod"],
                  "diameter":manifest["levels"][r["lod"]-1]["min_pixels"]} for r in views]
        quality = dict(**common, gpu="RTX 3070", camera=camera, views=views, switch_pairs=pairs,
                       level_sha256=[r["glb_sha256"] for r in manifest["levels"]])
        physics = dict(**common, lod0_sha256=quality["level_sha256"][0], mesh_count=4,
                       pivots=[dict(name="Wheel",meshes=2)], pivot_count=1, collider_count=1,
                       physics_hits=dict(rest=1,rotated=1,restored=1),crowd_cleanup=True)
        (self.root/"visual").mkdir()
        def replay(q=quality, p=physics):
            write(self.root/"visual/quality.json",q,replace=True)
            write(self.root/"physics.json",p,replace=True)
            return check.godot_checks(None,self.root,manifest,"signature","3070",False)
        self.assertEqual(replay()[0], "RTX 3070")
        for change in (dict(views=[views[0]]*9), dict(camera=dict(camera,transitions=[])),
                       dict(switch_pairs=[dict(pairs[0],diameter=999)]+pairs[1:])):
            with self.assertRaisesRegex(ValueError, "Godot quality"):
                replay(q=dict(quality,**change))
        for change in (dict(source_sha256="other"), dict(pivots=[dict(name="Wheel",meshes=1)])):
            with self.assertRaisesRegex(ValueError, "Godot physics"):
                replay(p=dict(physics,**change))

    def test_distinct_names_after_import(self):
        with self.assertRaises(ValueError):
            ue.validate_parts(dict(node_metadata=[dict(name="Body")],
                                   parts=dict(groups=[dict(name="a-b"),dict(name="AB")])))

    def test_reject_bad_samples_and_stale_repeats(self):
        sample = dict(frames=120,frame_ms=[2]*120,p95_ms=2,fps=500,draws=1)
        check.validate_row(sample,False)
        for delta in (dict(frames=119),dict(p95_ms=3),dict(fps=250),dict(frame_ms=[float("nan")]*120),
                      dict(draws=True),dict(draws=float("inf"))):
            with self.assertRaises(ValueError):
                check.validate_row(dict(sample,**delta),False)
        cases = [dict(sample,copies=n,mode=m) for n,m in check.MATRIX]
        report = dict(results=cases,version="1",renderer="r",gpu="one",source_manifest_sha256="test")
        slow = copy.deepcopy(report)
        slow["results"][0]["p95_ms"] = 50
        self.assertEqual(check.summary([report,slow,report])[0]["p95_ms"],2)
        for changed in (dict(gpu="other"),dict(source_manifest_sha256="other"),dict(version="other")):
            with self.assertRaises(ValueError):
                check.summary([report,dict(slow,**changed)])

    def test_lod_pairs_match_at_each_copy_count(self):
        path = self.root/"results.json"
        sample = dict(draws=3, frames=120, frame_ms=[2]*120, p95_ms=2, fps=500, primitives=100)
        for engine, field in (("Godot", "counts"), ("Unity", "lod"), ("Unreal", "native_predicted_lod")):
            with self.subTest(engine=engine):
                rows = [dict(sample, copies=n, mode=m) for n,m in reversed(check.MATRIX)]
                def level(n, i):
                    return [n if j==i else 0 for j in range(4)] if engine=="Godot" else i
                for row in rows:
                    row[field] = level(row["copies"], 2 if row["mode"] in ("lod","combined") else 0)
                report = dict(results=rows, gpu="3070", resolution=[1920,1080], vsync=0,
                              manifest_sha256="abc", source_manifest_sha256="abc",
                              level_sha256=[], source_sha256="model", driver="vulkan", renderer="forward_plus")
                def validate():
                    write(path,report,replace=True)
                    check.validate(engine,path,dict(levels=[],source_sha256="model"),"abc","3070")
                if engine=="Godot":
                    validate()
                for mode in ("base", "instanced", "combined"):
                    row = next(r for r in rows if r["mode"]==mode and r["copies"]==50)
                    previous = row[field]
                    row[field] = level(50,1)
                    with self.assertRaisesRegex(ValueError,"LOD0" if mode!="combined" else "LOD mismatch"):
                        validate()
                    row[field] = previous
                if engine != "Godot":
                    for invalid in (None, True, -1, 4, 1.5):
                        row[field] = invalid
                        with self.assertRaisesRegex(ValueError,field):
                            validate()

    def test_unreal_rejects_missing_pose_and_physics_only(self):
        checks = {k+"_passed":True for k in ("quality","bounds","axis","pivots","colliders","restored",
                                            "lod_roundtrip","capture","physics_capture","resolution")}
        checks.update(pivots=0,colliders=0,captures_written=43,physics_captures=[])
        for i in range(3):
            checks[f"physics_stage_{i}"]=[]
        for stage in (-1,0,1,2):
            name="physics_background.png" if stage==-1 else f"physics_pose_{stage}.png"
            (self.root/name).write_bytes(png_bytes({-1:0,0:100,1:180,2:100}[stage]))
            checks["physics_captures"].append(dict(file=name,passed=True,stage=stage))
        report = dict(engine="Unreal",gpu="RTX 3070",vsync=0,resolution=[1920,1080],checks=checks,
                      source_manifest_sha256="test",native_lod_order=check.ORDER,
                      status="passed_after_automatic_setup",test_scope="matrix",
                      images=[dict(view=v,lod=i,passed=True) for v in range(3) for i in range(4)],
                      results=[dict(copies=n,mode=m,frames=120,frame_ms=[1]*120,p95_ms=1,fps=1000,draws=1,
                                    native_predicted_lod=2 if m in ("lod","combined") else 0)
                               for n,m in check.MATRIX])
        path=self.root/"results.json"
        def run(manifest=None):
            write(path,report,replace=True)
            check.validate("Unreal",path,manifest or {},"test","3070")
        run()
        report["test_scope"]="physics"
        with self.assertRaises(ValueError):
            run()
        report["test_scope"]="matrix"
        (self.root/"physics_pose_2.png").unlink()
        with self.assertRaises(OSError):
            run()
        (self.root/"physics_pose_2.png").write_bytes(png_bytes(0))
        with self.assertRaisesRegex(ValueError,"Flat capture"):
            run()
        checks["colliders"]=2
        hit=dict(index=0,shape="box",world_query_hit=True,direct_query_hit=True,physics_state=True,valid_body=True)
        for i in range(3):
            checks[f"physics_stage_{i}"]=[hit,hit]
        with self.assertRaisesRegex(ValueError,"Collision stage"):
            run({"parts":{"colliders":[{"shape":"box"}]*2}})

    def test_missing_and_corrupt_screenshots(self):
        for engine,count in (("Godot",16),("Unity",28),("Unreal",43)):
            extra=check.extra_captures(engine)
            self.assertEqual(len(set(extra))+8+(4 if engine=="Unreal" else 0),count)
        folder=self.root
        image=png_bytes()
        for name in check.extra_captures("Unreal"):
            (folder/name).write_bytes(image)
        old=folder/"optimization-quality.json"
        write(old,dict(passed=True))
        (folder/"quality_view0_lod0_mask.png").unlink()
        with self.assertRaisesRegex(FileNotFoundError,"lod0_mask"):
            check.check_images("Unreal",folder,old)
        path=folder/"test.png"
        for data in (b"test", image[:-1], image[:-5]+b"x"+image[-4:], png_bytes(width=1024)):
            path.write_bytes(data)
            with self.assertRaisesRegex(ValueError,"PNG"):
                check.images.scanlines(path)

    def test_poses_require_visible_movement_then_return(self):
        for stage,value in [("background",35),("pose_0",100),("pose_1",100),("pose_2",100)]:
            (self.root/f"physics_{stage}.png").write_bytes(png_bytes(value))
        with self.assertRaisesRegex(ValueError,"movement"):
            check.images.check_poses(self.root,True)
        (self.root/"physics_pose_1.png").write_bytes(png_bytes(150))
        (self.root/"physics_pose_2.png").write_bytes(png_bytes(35))
        with self.assertRaisesRegex(ValueError,"Missing object"):
            check.images.check_poses(self.root,True)
        (self.root/"physics_pose_2.png").write_bytes(png_bytes(150))
        with self.assertRaisesRegex(ValueError,"return"):
            check.images.check_poses(self.root,True)

    def test_unreal_auto_image(self):
        write(self.root/"unreal.json",dict(placement=dict(mode="lod",copies=100)))
        report=self.root/"auto-result.json"
        write(report,dict(engine="Unreal",test_scope="auto",status="auto_measured",resolution=[1920,1080],
                          vsync=0,gpu="gpu",source_manifest_sha256="abc",
                          checks=dict(captures_written=1,capture_passed=True,resolution_passed=True),
                          results=[dict(mode="lod",copies=100,draws=1,frames=120,frame_ms=[2]*120,p95_ms=2,
                                        fps=500,native_predicted_lod=2)]))
        with patch.object(check,"SOURCE",self.root):
            with self.assertRaisesRegex(FileNotFoundError,"auto_lod_100"):
                check.check_unreal_policy(report,"gpu","abc")
            expected=self.root/"auto_lod_100.png"
            expected.write_bytes(png_bytes())
            self.assertEqual(check.check_unreal_policy(report,"gpu","abc"),expected)

    def unity_report(self):
        write(self.root/"manifest.json",dict(levels=[]))
        write(self.root/"unity.json",dict(placement=dict(copies=100,mode="combined")))
        checks={k+"_passed":True for k in ("quality","bounds","axis","pivots","colliders","restored",
                                         "lod_roundtrip","prefab")}
        checks.update(pivots=0,colliders=0,images=[dict(view=v,lod=l,passed=True) for v in range(3) for l in range(4)])
        return dict(engine="Unity",gpu="3070",version="1",renderer="test",resolution=[1920,1080],vsync=0,
                    recommended_mode="combined",recommended_copies=100,status="passed_without_memory",
                    source_manifest_sha256=digest(self.root/"manifest.json"),lod_bias=1,srp_batcher=True,native_lod_order=check.ORDER,
                    checks=checks,results=[dict(copies=n,mode=m,draws=1,frames=120,frame_ms=[2]*120,p95_ms=2,
                                               fps=500,lod=2 if m in ("lod","combined") else 0)
                                           for n,m in check.MATRIX])

    def test_unity_summary_rejects_mixed_srp_settings(self):
        a = self.unity_report()
        b = dict(a, srp_batcher=False)
        with self.assertRaisesRegex(ValueError, "batching settings"):
            check.summary([a, b])
        del b["srp_batcher"]
        with self.assertRaisesRegex(ValueError, "batching settings"):
            check.summary([a, b])

    def test_deferred_image_review_requires_original_hashes(self):
        runs = self.root/"Runs"
        path = runs/"Unity/1-player/results.json"
        data = self.unity_report()
        options = SimpleNamespace(run=True,files=False,engine="Unity",repeat=1,gpu="3070",images=False)
        image = png_bytes()
        def player(command,action,**kwargs):
            if action=="run":
                path.parent.mkdir(parents=True)
                write(path,data)
                for name in check.extra_captures("Unity")+[f"{mode}_{n}.png" for n in (1,100) for mode in check.MODES]:
                    (path.parent/name).write_bytes(image)
        with patch.multiple(check,ROOT=self.root,RUNS=runs,SOURCE=self.root),patch.object(check,"execute",player):
            with patch.object(check.images,"scanlines",side_effect=AssertionError("decoded without --images")):
                folder=check.run_checks(options)
            record = read(folder/"Unity.json")
            self.assertFalse(record["images_checked"])
            self.assertEqual(len(record["evidence_sha256"]),29)
            options.run, options.images = False, True
            reviewed = check.run_checks(options)
            self.assertTrue(read(reviewed/"Unity.json")["images_checked"])
            capture = path.with_name("combined_100.png")
            capture.write_bytes(png_bytes(120))
            with self.assertRaisesRegex(ValueError,"Changed evidence"):
                check.run_checks(options)
            capture.write_bytes(image)
            # Older summaries may not have retained any optional image digests.
            del record["evidence_sha256"][capture.relative_to(self.root).as_posix()]
            write(folder/"Unity.json",record,replace=True)
            session = read(folder/"session.json")
            session["completed"]["Unity"] = digest(folder/"Unity.json")
            write(folder/"session.json",session,replace=True)
            with self.assertRaisesRegex(ValueError,"Unrecorded capture"):
                check.run_checks(options)

    def test_newer_failure_keeps_logs_and_blocks_stale_success(self):
        runs=self.root/"Runs"
        data=self.unity_report()
        options=SimpleNamespace(run=True,files=False,engine="Unity",repeat=3,gpu="3070",images=False)
        def player(command,action,**kwargs):
            if action=="build":
                return
            attempt=len(check.files("Unity"))+1
            report=runs/f"Unity/{attempt}-player/results.json"
            report.parent.mkdir(parents=True)
            if attempt==4:
                write(report,dict(errors=["player stopped"]))
                (runs/"Unity-player.log").write_bytes(b"failed log")
                raise subprocess.CalledProcessError(3,command)
            write(report,data)
        with patch.multiple(check,ROOT=self.root,RUNS=runs,SOURCE=self.root),patch.object(check,"execute",player):
            folder=check.run_checks(options)
            self.assertEqual(read(folder/"session.json")["status"],"passed")
            (runs/"Unity/z-player").mkdir()
            write(runs/"Unity/z-player/results.json",{"wrong": True})
            options.run=False
            options.repeat=None
            review=check.run_checks(options)
            self.assertEqual(review.parent,runs/"Reviews")
            self.assertEqual(read(review/"Unity.json")["runs"],read(folder/"Unity.json")["runs"])
            with self.assertRaisesRegex(ValueError,"Different repeat"):
                check.latest_session(["Unity"],2)
            with self.assertRaisesRegex(ValueError,"not tested together"):
                check.latest_session(["Godot","Unity"],3)
            (runs/"Unity/z-player/results.json").unlink()
            write(runs/"Unity/1-player/results.json",dict(data,version="2"),replace=True)
            with self.assertRaisesRegex(ValueError,"Changed evidence"):
                check.run_checks(options)
            options.run=True
            with self.assertRaises(subprocess.CalledProcessError):
                check.run_checks(options)
            latest=sorted((runs/"Summaries").iterdir())[-1]
            session=read(latest/"session.json")
            self.assertEqual((session["status"],session["engine"],session["attempt"],session["exit_code"]),
                             ("failed","Unity",1,3))
            self.assertIn("player stopped",session["player_detail"])
            self.assertEqual((latest/"Unity-1.log").read_bytes(),b"failed log")
            options.run=False
            with self.assertRaisesRegex(ValueError,"Latest test failed"):
                check.run_checks(options)

    def test_interrupted_runs_do_not_mix_with_old_reports(self):
        with patch.object(check,"RUNS",self.root):
            for name in ("1","2"):
                (self.root/"Summaries"/name).mkdir(parents=True)
            write(self.root/"Summaries/1/session.json",dict(engines=["Godot"],status="passed",
                                                           completed={"Godot":"test"},repeat=3))
            write(self.root/"Summaries/2/session.json",dict(engines=["Godot"],status="running"))
            with self.assertRaisesRegex(ValueError,"Latest test running"):
                check.latest_session(["Godot"],3)
            with self.assertRaisesRegex(ValueError,"No recorded"):
                check.latest_session(["Unreal"],3)
            (self.root/"Summaries/3").mkdir()
            with self.assertRaisesRegex(ValueError,"Missing test record"):
                check.latest_session(["Godot"],3)
