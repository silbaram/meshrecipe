"""Create fresh Windows verification projects from a game package and the MR-Dev base.

Only import the original editor settings, empty map and DXGI probe from MR-Dev.
Code, launchers and validators come from the installed adapters. No engine is launched.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess
import sys

from records import SCRIPTS, SKILL, digest, read, staged_output, write
import game_profiles

ADAPTERS = SKILL / "assets/desktop"
TEMPLATE_HASH = "d9d26a6a99b422213d2ba762b4b5dec06391a017259076aa7f214ca0de8fa023"
UNITY = "MeshRecipeUnity/Assets"
PREPARED_HASH = "94497d7ef33118675c069d594d395032b62113d687f793e758b409af2349bf2b"
LEGACY_PREPARED_HASH = "c1e3554899fb234e801f691bbafa593336c854da19240e8736ed0135878df5f8"


def put(src, dest, expected=None):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as source, dest.open("xb") as target:
        shutil.copyfileobj(source, target)
    if expected and digest(dest) != expected:
        raise ValueError(f"파일 해시 불일치  {src}")


def foundation(template, dest):
    names = ["MeshRecipeUnreal/Content/BenchmarkMap.umap", "Native/MeshRecipeDxgi.dll",
             UNITY+"/Plugins/x86_64/MeshRecipeDxgi.dll.meta", UNITY+"/Settings.meta"]
    for folder in (UNITY+"/Settings", "MeshRecipeUnity/Packages", "MeshRecipeUnity/ProjectSettings"):
        names.extend(p.relative_to(template).as_posix() for p in (template/folder).rglob("*") if p.is_file())
    # No generated prefabs, previous results, editor scripts or extra DLLs are inherited.
    if len(names) != 49:
        raise ValueError("처음 압축 해제한 MR-Dev 또는 이 도구로 만든 초기 검증 폴더를 지정하세요.")
    receipt = sha256()
    for name in sorted(names):
        if not (template/name).resolve().is_relative_to(template.resolve()):
            raise ValueError(name)
        put(template/name, dest/name)
        receipt.update(f"{name} {digest(dest/name)}\n".encode())
    if receipt.hexdigest() not in (TEMPLATE_HASH, PREPARED_HASH, LEGACY_PREPARED_HASH):
        raise ValueError("MR-Dev 원본 프로젝트 설정, 빈 맵 또는 메모리 도구가 다릅니다.")
    # Only the isolated test project uses this controlled renderer and LOD bias.
    settings = dest/"MeshRecipeUnity/ProjectSettings"
    build = settings/"EditorBuildSettings.asset"
    build.write_bytes(build.read_bytes().split(b"  m_Scenes:")[0]+b"  m_Scenes: []\n  m_configObjects: {}\n")
    quality = settings/"QualitySettings.asset"
    quality.write_bytes(quality.read_bytes().replace(b"    lodBias: 2", b"    lodBias: 1"))
    pipeline = dest/UNITY/"Settings/PC_RPAsset.asset"
    # URP restores this serialized setting when rendering, even after an Awake override.
    pipeline.write_bytes(pipeline.read_bytes().replace(b"  m_UseSRPBatcher: 0", b"  m_UseSRPBatcher: 1"))
    put(dest/"Native/MeshRecipeDxgi.dll", dest/UNITY/"Plugins/x86_64/MeshRecipeDxgi.dll")


def game_files(game, stage, copies=None, instancing=None):
    source = stage/"SourceModel"
    unity = stage/"EngineTests"/UNITY/"MeshRecipe"
    put(game/"manifest.json", source/"manifest.json")
    manifest = read(source/"manifest.json")
    levels = manifest["levels"]
    if len(levels) != 4 or not all("fbx_sha256" in row for row in levels):
        raise ValueError("4단계 LOD와 FBX가 필요합니다. --preset all로 생성하세요.")
    for i, row in enumerate(levels):
        folder = f"LOD{i}"
        if row["lod"] != i or row["glb"] != f"{folder}/model.glb" or row["fbx"] != f"{folder}/model.fbx":
            raise ValueError("LOD 경로 또는 번호 불일치")
        put(game/row["glb"], source/row["glb"], row["glb_sha256"])
        put(game/row["fbx"], unity/row["fbx"], row["fbx_sha256"])
        target = unity/folder
        put(game/folder/"fbx.json", target/"fbx.json")
        meta = read(target/"fbx.json")
        for asset in meta["textures"]:
            name = asset["file"]
            if not re.fullmatch(r"model\.fbm/\d+_(base_color|metallic_roughness|normal)\.(png|jpg)", name):
                raise ValueError(f"지원하지 않는 텍스처 경로  {name}")
            put(game/folder/name, target/name, asset["sha256"])
    placement = None
    for engine in ("unity", "unreal"):
        info = read(game/f"{engine}.json")
        if info["engine"] != engine or info["source_sha256"] != manifest["source_sha256"]:
            raise ValueError(f"다른 모델의 설정입니다  {engine}")
        old = info.get("placement", {})
        policy = game_profiles.placement(engine, old.get("copies", 1) if copies is None else copies,
                                         instancing or old.get("instancing", "auto"))
        info.update(placement=policy, mode=policy["mode"])
        if placement is not None and (policy["copies"], policy["instancing"]) != placement:
            raise ValueError("두 엔진의 배치 수량 또는 설정이 다릅니다. --copies와 --instancing을 지정하세요.")
        placement = policy["copies"], policy["instancing"]
        write(source/f"{engine}.json", info)
    game_profiles.copy_godot(source)
    profiles = game_profiles.create(source, manifest, "godot", *placement)
    manifest.setdefault("profiles", {}).update(profiles)
    manifest["placement"] = read(source/"godot.json")["placement"]
    write(source/"manifest.json", manifest, replace=True)


def prepare(game, template, out, copies=None, instancing=None):
    with staged_output(out, ".desktop-", "project") as stage:
        foundation(template/"EngineTests", stage/"EngineTests")
        for f in ADAPTERS.rglob("*"):
            if f.is_file() and f.suffix in {".cmd", ".cs", ".cpp", ".h", ".ini", ".uproject", ".py", ".md"}:
                dst = stage/f.relative_to(ADAPTERS)
                put(f, dst)
                if f.suffix == ".cmd":
                    dst.write_bytes(f.read_text(encoding="utf-8").replace("\n", "\r\n").encode())
        put(SKILL/"LICENSES/Apache-2.0.txt", stage/"MeshRecipe-Apache-2.0.txt")
        game_files(game, stage, copies, instancing)
        tools = stage/"EngineTests/tools"
        put(SCRIPTS/"game_evidence.py", tools/"game_evidence.py")
        subprocess.run([sys.executable, "-E", "-s", "-B", tools/"prepare_assets.py"], cwd=stage, check=True)
        config = read(stage/"EngineTests/asset-config.json")
        if config != read(stage/"EngineTests"/UNITY/"Resources/asset-config.json"):
            raise ValueError("설정 파일 불일치")
        lines = [f"{digest(p)}  {p.relative_to(stage).as_posix()}\n" for p in sorted(stage.rglob("*")) if p.is_file()]
        (stage/"SHA256SUMS.txt").write_text("".join(lines), encoding="utf-8")
    print(f"{out}  {len(lines)} files  Unity={config['recommended_mode']}  Unreal={config['unreal_mode']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("game", "template", "out"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--copies", type=int, choices=range(1, 101), metavar="1..100")
    parser.add_argument("--instancing", choices=["auto", "off", "on"])
    args = parser.parse_args()
    try:
        prepare(args.game.resolve(strict=True), args.template.resolve(strict=True), args.out.absolute(),
                args.copies, args.instancing)
    except (KeyError, TypeError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
