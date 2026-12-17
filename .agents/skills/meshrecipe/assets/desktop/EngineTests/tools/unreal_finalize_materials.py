"""Verify saved UE assets in a clean editor, then publish only after clean exit."""
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT/'Runs/Import/Unreal'
CONTENT = ROOT/'EngineTests/MeshRecipeUnreal/Content'
RUN_ID = os.environ.get('MR_IMPORT_ID', '')


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def candidate():
    report = read(OUTPUT/'import.json')
    config = read(ROOT/'EngineTests/asset-config.json')
    runtime = read(OUTPUT/'candidate.json')
    if (not RUN_ID.isdigit() or not report['passed'] or report['run_id'] != RUN_ID
            or runtime['ue_import_id'] != RUN_ID
            or report['source_manifest_sha256'] != config['source_manifest_sha256']
            or any(runtime.get(k) != v for k, v in config.items() if k != 'results_root')):
        raise RuntimeError('Import failed, stale report or source configuration changed')
    return runtime


def verify_assets(ue, runtime, report):
    def load(path, cls):
        if not path.startswith('/Game/MeshRecipe/Imports/I_' + RUN_ID + '/'):
            raise RuntimeError('Asset outside current import: ' + path)
        asset = ue.load_asset(path)
        if not isinstance(asset, cls):
            raise RuntimeError('Missing asset: ' + path)
        return asset

    paths = runtime['ue_materials']
    if not paths or len(set(paths)) != len(runtime['materials']) or len(paths) != len(runtime['materials']):
        raise RuntimeError('Material list does not match source')
    for row, path in zip(runtime['materials'], paths):
        material = load(path, ue.Material)
        usage = material.get_editor_property('used_with_instanced_static_meshes')
        report['materials'].append({'name': row['name'], 'used_with_instanced_static_meshes': usage})
        if not usage:
            raise RuntimeError('Instancing usage was not saved: ' + path)
    for field in ('ue_mask_material', 'ue_floor_material'):
        load(runtime[field], ue.Material)
    native = load(runtime['ue_native_lod'], ue.StaticMesh)
    subsystem = ue.get_editor_subsystem(ue.StaticMeshEditorSubsystem)
    sizes = list(subsystem.get_lod_screen_sizes(native))
    expected = runtime['ue_screen_sizes']
    if (subsystem.get_lod_count(native) != len(expected) or len(sizes) != len(expected)
            or any(not math.isclose(x, y, abs_tol=1e-5) for x, y in zip(sizes, expected))):
        raise RuntimeError('Saved LOD thresholds differ from import')
    parts = [x['asset'] for x in runtime['ue_parts']]
    meshes = runtime['ue_levels'] + parts + [runtime['ue_native_lod']]
    if (len(parts) != len(runtime['node_metadata']) or len(runtime['ue_levels']) != len(expected)
            or len(set(meshes)) != len(meshes) or set(runtime['ue_slots']) != set(meshes)):
        raise RuntimeError('Imported mesh inventory does not match source')
    for path in meshes:
        mesh = load(path, ue.StaticMesh)
        if (not mesh.static_materials or mesh.get_editor_property('nanite_settings').enabled
                or any(not slot.material_interface or slot.material_interface.get_path_name() not in paths
                       for slot in mesh.static_materials)):
            raise RuntimeError('Unbound material slot or Nanite enabled: ' + path)
        if [slot.material_interface.get_path_name() for slot in mesh.static_materials] != runtime['ue_slots'][path]:
            raise RuntimeError('Material slot order or assignment changed: ' + path)
    report.update(screen_sizes=sizes, bound_meshes=len(meshes))


def digest():
    return hashlib.sha256((OUTPUT/'candidate.json').read_bytes()).hexdigest()


def fbx_diagnostics(log):
    # Some UE builds log the same issue at Display and Warning levels.
    if not log.is_file():
        return None
    issues = set()
    for line in log.read_text(encoding='utf-8-sig', errors='replace').lower().splitlines():
        if 'fbximport:' not in line and 'logstaticmesh:' not in line:
            continue
        if 'no smoothing group' in line or '스무딩 그룹 정보가 없' in line:
            issues.add('missing_smoothing_groups')
        if any(term in line for term in ('nearly zero', '거의 0', 'degenerate tangent')):
            if 'tangent' in line or '탄젠트' in line:
                issues.add('invalid_tangent')
            if 'binormal' in line or 'bi-normal' in line or '바이노멀' in line:
                issues.add('invalid_binormal')
    return sorted(issues)


def activate():
    runtime = candidate()
    verified = read(OUTPUT/'material-usage.json')
    if not verified['passed'] or verified['run_id'] != RUN_ID or verified['candidate_sha256'] != digest():
        raise RuntimeError('No successful readback for this import')
    if not (CONTENT/'BenchmarkMap.umap').is_file():
        raise RuntimeError('Missing benchmark map')
    active = CONTENT/'asset-config.json'
    if active.exists():
        with (OUTPUT/f'previous-{RUN_ID}.json').open('xb') as backup:
            backup.write(active.read_bytes())
    staging = active.with_name('asset-config-' + RUN_ID + '.tmp')
    with staging.open('xb') as file:
        file.write((OUTPUT/'candidate.json').read_bytes())
    staging.replace(active)
    print('Activated', runtime['ue_native_lod'], 'with', len(runtime['ue_parts']), 'parts')
    if verified.get('fbx_diagnostics'):
        print('Review Runs/Import/Unreal/import.log:', ', '.join(verified['fbx_diagnostics']))


def main():
    import unreal
    report = {'passed': False, 'run_id': RUN_ID, 'materials': [], 'errors': []}
    try:
        runtime = candidate()
        verify_assets(unreal, runtime, report)
        report.update(passed=True, candidate_sha256=digest(),
                      fbx_diagnostics=fbx_diagnostics(OUTPUT/'import.log'))
    except Exception:
        report['errors'].append(traceback.format_exc())
        unreal.log_error(report['errors'][-1])
    finally:
        (OUTPUT/'material-usage.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        unreal.SystemLibrary.quit_editor()


if __name__ == '__main__':
    if '--check-import' in sys.argv:
        candidate()
    elif '--activate' in sys.argv:
        activate()
    else:
        main()
