"""Stage a new UE 5.5 import. Reimport-Unreal.cmd validates it in a second editor."""
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import traceback

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'Runs/Import/Unreal'
CONFIG_PATH = ROOT / 'EngineTests/asset-config.json'
RUN_ID = os.environ.get('MR_IMPORT_ID', '')
BASE = '/Game/MeshRecipe/Imports/I_' + RUN_ID


def key(name):
    return ''.join(c for c in name.lower() if c.isalnum())


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def save_json(name, data):
    (OUTPUT/name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def unique(rows, label):
    names = [key(row['name']) for row in rows]
    if not names or '' in names or len(set(names)) != len(names):
        raise ValueError('Missing or duplicate ' + label + ' names after FBX normalization')


def validate_parts(config):
    # Reject invalid graphs before the C++ runtime traverses the parent links.
    unique(config['node_metadata'], 'mesh')
    if config['parts']['groups']:
        unique(config['parts']['groups'], 'pivot')
    nodes = {r['name'] for r in config['node_metadata']}
    assigned = set()
    groups = {''}
    for g in config['parts']['groups']:
        members = set(g['nodes'])
        if (g['parent'] not in groups or g['name'] in groups or not members <= nodes
                or members & assigned or len(members) != len(g['nodes'])
                or not math.isclose(math.hypot(*g['axis']), 1, abs_tol=1e-4)):
            raise ValueError('Invalid pivot or part membership: ' + g['name'])
        groups.add(g['name'])
        assigned.update(members)
    for shape in config['parts']['colliders']:
        if shape['group'] not in groups:
            raise ValueError('Missing collider group')
        if shape['shape'] == 'box' and len(shape['size']) == 3 and min(shape['size']) > 0:
            continue
        if (shape['shape'] == 'cylinder' and min(shape['height'], shape['radius']) > 0
                and math.isclose(math.hypot(*shape['axis']), 1, abs_tol=1e-4)):
            continue
        raise ValueError('Invalid or unsupported collider: ' + shape['shape'])


def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('Input changed: ' + str(path))


def preflight(config, root):
    source = (root/config['source_root']).resolve()
    if not source.is_relative_to(root.resolve()):
        raise ValueError('FBX source must be in the test project')
    verify(root/'SourceModel/manifest.json', config['source_manifest_sha256'])
    unique(config['materials'], 'material')
    validate_parts(config)
    levels = config['levels']
    if [r['lod'] for r in levels] != list(range(4)):
        raise ValueError('Benchmark expects LOD0 through LOD3')
    sizes = [1.0] + [float(r['min_pixels'])/1080 for r in levels[:-1]]
    if not all(a > b > 0 for a, b in zip(sizes, sizes[1:])):
        raise ValueError('Invalid LOD thresholds')
    for level in levels:
        folder = source / f"LOD{level['lod']}"
        info = read(folder/'fbx.json')
        if (not info['passed'] or info['fbx_sha256'] != level['fbx_sha256']
                or info['source_sha256'] != level['glb_sha256']):
            raise ValueError('Inconsistent FBX metadata: ' + str(folder))
        verify(folder/'model.fbx', level['fbx_sha256'])
        if level['lod'] == 0:
            files = {row['file']:row['sha256'] for row in info['textures']}
            for row in config['materials']:
                for link in ('albedo_path', 'normal_path', 'mr_path'):
                    name = row[link]
                    if name:
                        path = (folder/name).resolve()
                        if not path.is_relative_to(folder.resolve()) or name not in files:
                            raise ValueError('Invalid texture: ' + name)
                        verify(path, files[name])
    return source, sizes


def prop(obj, name, value):
    obj.set_editor_property(name, value)


def save(asset):
    if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
        raise RuntimeError('Save failed: ' + asset.get_path_name())


def import_fbx(lod, combine, destination):
    # Never reuse a mesh solely because an old folder has the expected asset count.
    options = unreal.FbxImportUI()
    for name, value in {
        'import_mesh': True, 'import_as_skeletal': False,
        'mesh_type_to_import': unreal.FBXImportType.FBXIT_STATIC_MESH,
        'automated_import_should_detect_type': False,
        'import_materials': False, 'import_textures': False,
    }.items():
        prop(options, name, value)
    data = options.static_mesh_import_data
    with_tangents = read(SOURCE/f'LOD{lod}/fbx.json').get('export_tangents') is True
    normals = unreal.FBXNormalImportMethod
    for name, value in {
        'combine_meshes': combine, 'auto_generate_collision': False,
        'generate_lightmap_u_vs': False, 'transform_vertex_to_absolute': True,
        'convert_scene': True, 'convert_scene_unit': True, 'build_nanite': False,
        'remove_degenerates': True,
        'normal_import_method': (normals.FBXNIM_IMPORT_NORMALS_AND_TANGENTS if with_tangents
                                 else normals.FBXNIM_IMPORT_NORMALS),
        'normal_generation_method': unreal.FBXNormalGenerationMethod.MIKK_T_SPACE,
    }.items():
        prop(data, name, value)
    task = unreal.AssetImportTask()
    task.filename = str(SOURCE/f'LOD{lod}/model.fbx')
    task.destination_path = destination
    task.destination_name = f'MR_LOD{lod}' if combine else 'MR_Part'
    task.automated = True
    task.replace_existing = False
    task.save = True
    task.options = options
    task.factory = unreal.FbxFactory()
    TOOLS.import_asset_tasks([task])
    meshes = [unreal.load_asset(p) for p in task.imported_object_paths]
    return [m for m in meshes if isinstance(m, unreal.StaticMesh)]


def texture(path, role):
    if not path:
        return None
    if (path, role) in TEXTURES:
        return TEXTURES[path, role]
    task = unreal.AssetImportTask()
    task.filename = str(SOURCE/'LOD0'/path)
    task.destination_path = BASE + '/Materials/Textures'
    task.destination_name = f'T_{role}_{len(TEXTURES):03d}_' + key(Path(path).stem)
    task.automated = True
    task.replace_existing = False
    task.save = True
    TOOLS.import_asset_tasks([task])
    if len(task.imported_object_paths) != 1:
        raise RuntimeError('Texture failed to import: ' + path)
    tex = unreal.load_asset(task.imported_object_paths[0])
    compression = unreal.TextureCompressionSettings
    prop(tex, 'compression_settings', {
        'normal': compression.TC_NORMALMAP, 'mr': compression.TC_MASKS,
        'albedo': compression.TC_DEFAULT,
    }[role])
    prop(tex, 'srgb', role == 'albedo')
    if role == 'normal':
        prop(tex, 'flip_green_channel', True)
    save(tex)
    TEXTURES[path, role] = tex
    return tex


def expr(material, cls):
    return unreal.MaterialEditingLibrary.create_material_expression(material, cls)


def constant(material, value):
    node = expr(material, unreal.MaterialExpressionConstant)
    prop(node, 'r', float(value))
    return node


def color(material, values):
    node = expr(material, unreal.MaterialExpressionConstant3Vector)
    prop(node, 'constant', unreal.LinearColor(*values[:3], 1))
    return node


def connect(node, out, target):
    if not unreal.MaterialEditingLibrary.connect_material_property(node, out, target):
        raise RuntimeError('Cannot connect material property: ' + str(target))


def multiply(material, a, aout, b):
    node = expr(material, unreal.MaterialExpressionMultiply)
    link = unreal.MaterialEditingLibrary.connect_material_expressions
    if not link(a, aout, node, 'A') or not link(b, '', node, 'B'):
        raise RuntimeError('Cannot bind texture factors')
    return node


def sample(material, tex, role):
    node = expr(material, unreal.MaterialExpressionTextureSample)
    prop(node, 'texture', tex)
    types = unreal.MaterialSamplerType
    prop(node, 'sampler_type', {'albedo': types.SAMPLERTYPE_COLOR,
                               'mr': types.SAMPLERTYPE_MASKS,
                               'normal': types.SAMPLERTYPE_NORMAL}[role])
    return node


def new_material(name):
    material = TOOLS.create_asset(name, BASE+'/Materials', unreal.Material, unreal.MaterialFactoryNew())
    if not material:
        raise RuntimeError('Unable to create material: ' + name)
    return material


def make_material(row):
    material = new_material('M_' + key(row['name']))
    prop(material, 'two_sided', row['double_sided'])
    mp = unreal.MaterialProperty
    if row['alpha_mode'] == 'BLEND':
        prop(material, 'blend_mode', unreal.BlendMode.BLEND_TRANSLUCENT)
    elif row['alpha_mode'] == 'MASK':
        prop(material, 'blend_mode', unreal.BlendMode.BLEND_MASKED)
        prop(material, 'opacity_mask_clip_value', row.get('alpha_cutoff', 0.5))
    elif row['alpha_mode'] != 'OPAQUE':
        raise ValueError('Unsupported alpha mode')
    albedo = texture(row['albedo_path'], 'albedo')
    normal = texture(row['normal_path'], 'normal')
    mr = texture(row['mr_path'], 'mr')
    factor = color(material, row['base_color'])
    if albedo:
        base = sample(material, albedo, 'albedo')
        factor = multiply(material, base, 'RGB', factor)
    connect(factor, '', mp.MP_BASE_COLOR)
    if mr:
        packed = sample(material, mr, 'mr')
    for channel, name, target in [('B', 'metallic', mp.MP_METALLIC), ('G', 'roughness', mp.MP_ROUGHNESS)]:
        strength = constant(material, row[name])
        connect(multiply(material, packed, channel, strength) if mr else strength, '', target)
    if normal:
        connect(sample(material, normal, 'normal'), 'RGB', mp.MP_NORMAL)
    connect(color(material, row['emission']), '', mp.MP_EMISSIVE_COLOR)
    if row['alpha_mode'] != 'OPAQUE':
        opacity = constant(material, row['base_color'][3])
        target = mp.MP_OPACITY if row['alpha_mode'] == 'BLEND' else mp.MP_OPACITY_MASK
        connect(multiply(material, base, 'A', opacity) if albedo else opacity, '', target)
    editor = unreal.MaterialEditingLibrary
    editor.set_material_usage(material, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    editor.layout_material_expressions(material)
    editor.recompile_material(material)
    save(material)
    return material


def bind(mesh, materials):
    if not mesh.static_materials:
        raise RuntimeError('Mesh has no slots: ' + mesh.get_path_name())
    for i, slot in enumerate(mesh.static_materials):
        old = slot.material_interface
        candidates = [key(str(slot.material_slot_name)), key(old.get_name()) if old else '']
        try:
            candidates.append(key(str(slot.get_editor_property('imported_material_slot_name'))))
        except Exception:
            pass  # Not exposed for every FBX import path.
        matches = set(candidates).intersection(materials)
        if not matches:
            matches = {name for name in materials if any(c.endswith(name) for c in candidates)}
        if len(matches) != 1:
            raise RuntimeError('Unmatched material ' + str(candidates))
        mesh.set_material(i, materials[matches.pop()])
    settings = mesh.get_editor_property('nanite_settings')
    settings.enabled = False
    prop(mesh, 'nanite_settings', settings)
    save(mesh)


def helpers(materials):
    mask = new_material('Helper_Mask')
    prop(mask, 'two_sided', True)
    prop(mask, 'shading_model', unreal.MaterialShadingModel.MSM_UNLIT)
    connect(color(mask, [1, 1, 1]), '', unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    unreal.MaterialEditingLibrary.recompile_material(mask)
    save(mask)
    floor = materials.get('06graphite')  # Preserve the reference scene when available.
    if not floor:
        floor = new_material('Helper_Floor')
        connect(color(floor, [.06]*3), '', unreal.MaterialProperty.MP_BASE_COLOR)
        connect(constant(floor, .9), '', unreal.MaterialProperty.MP_ROUGHNESS)
        unreal.MaterialEditingLibrary.recompile_material(floor)
        save(floor)
    return floor, mask


def vector(v):
    return [v.x, v.y, v.z]


def match_parts(rows, meshes, materials):
    if len(meshes) != len(rows):
        raise RuntimeError(f'Expected {len(rows)} physics parts, found {len(meshes)}')
    # Keep the imported mesh inventory intact for the slot snapshot after binding.
    remaining = list(meshes)
    mapping = []
    for row in rows:
        name = key(row['name'])
        matches = [m for m in remaining if key(m.get_name()) in (name, 'mrpart' + name)]
        if len(matches) != 1:
            raise RuntimeError('Part name not unique: ' + row['name'])
        mesh = matches[0]
        remaining.remove(mesh)
        bind(mesh, materials)
        mapping.append({'name': row['name'], 'asset': mesh.get_path_name(),
                        'source': row['center'], 'actual': vector(mesh.get_bounds().origin)})
    return mapping


def fit(mapping):
    # Prefer the UE FBX axis convention when centres alone leave signs ambiguous.
    candidates = []
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            error = sum(sum((r['actual'][i]-100*signs[i]*r['source'][perm[i]])**2
                            for i in range(3)) for r in mapping)/len(mapping)
            candidates.append((error, perm, signs))
    error, perm, signs = min(candidates, key=lambda t: (t[0], t[1] != (0, 2, 1)))
    if not math.isfinite(error) or error > .01:
        raise RuntimeError('FBX source coordinate fit failed: ' + str(error))
    return error, list(perm), list(signs)


def run(config, report):
    global SOURCE, TOOLS, TEXTURES
    SOURCE, sizes = preflight(config, ROOT)
    TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
    TEXTURES = {}
    subsystem = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    assets = unreal.EditorAssetLibrary
    if not RUN_ID.isdigit() or assets.does_directory_exist(BASE):
        raise RuntimeError('Use Reimport-Unreal.cmd for a fresh import directory')
    levels = []
    for lod in range(len(sizes)):
        imported = import_fbx(lod, True, BASE+f'/ImportedLOD{lod}')
        if len(imported) != 1:
            raise RuntimeError('Combined FBX did not yield one complete mesh')
        mesh = imported[0]
        bounds = mesh.get_bounds()
        report['raw_import'].append({
            'lod': lod, 'path': mesh.get_path_name(), 'materials': len(mesh.static_materials),
            'bounds_origin': vector(bounds.origin), 'bounds_extent': vector(bounds.box_extent),
            'imported_tangents': read(SOURCE/f'LOD{lod}/fbx.json').get('export_tangents') is True,
        })
        levels.append(mesh)
    materials = {key(row['name']): make_material(row) for row in config['materials']}
    for mesh in levels:
        bind(mesh, materials)
    floor, mask = helpers(materials)
    native = assets.duplicate_asset(levels[0].get_path_name().split('.')[0], BASE+'/NativeLOD')
    for lod, mesh in enumerate(levels[1:], 1):
        if subsystem.set_lod_from_static_mesh(native, lod, mesh, 0, True) != lod:
            raise RuntimeError('Native LOD copy failed: ' + str(lod))
    if not subsystem.set_lod_screen_sizes(native, sizes) or subsystem.get_lod_count(native) != len(sizes):
        raise RuntimeError('Native LOD levels or screen thresholds rejected')
    save(native)
    separate = import_fbx(0, False, BASE+'/PhysicsParts')
    mapping = match_parts(config['node_metadata'], separate, materials)
    error, perm, signs = fit(mapping)
    content = ROOT/'EngineTests/MeshRecipeUnreal/Content'
    if not (content/'BenchmarkMap.umap').exists():
        world = unreal.EditorLoadingAndSavingUtils.new_blank_map(False)
        if not unreal.EditorLoadingAndSavingUtils.save_map(world, '/Game/BenchmarkMap'):
            raise RuntimeError('Map save failed')
    runtime = dict(config, ue_permutation=perm, ue_signs=signs, ue_parts=mapping,
                   ue_slots={m.get_path_name(): [s.material_interface.get_path_name() for s in m.static_materials]
                             for m in [*levels, native, *separate]},
                   ue_levels=[m.get_path_name() for m in levels], ue_native_lod=native.get_path_name(),
                   ue_floor_material=floor.get_path_name(), ue_mask_material=mask.get_path_name(),
                   ue_materials=[m.get_path_name() for m in materials.values()],
                   ue_screen_sizes=sizes, ue_import_id=RUN_ID, results_root='Runs/Unreal')
    expected = runtime['ue_levels'] + [runtime['ue_native_lod']] + [row['asset'] for row in mapping]
    if len(set(expected)) != len(expected) or set(runtime['ue_slots']) != set(expected):
        raise RuntimeError('Material slot inventory incomplete before editor restart')
    save_json('candidate.json', runtime)
    report.update(passed=True, part_count=len(mapping), coordinate_mean_square_error_cm2=error,
                  ue_permutation=perm, ue_signs=signs, native_lods=len(sizes),
                  materials=len(materials), source_manifest_sha256=config['source_manifest_sha256'],
                  pivots=len(config['parts']['groups']), colliders=len(config['parts']['colliders']),
                  screen_sizes=sizes, import_path=BASE, collision_queries='pending player run')
    report['adjustments'] = [
        'Render with combined meshes, use separate parts and explicit runtime colliders for physics.',
        'Metallic B, roughness G, normal green flipped. Instanced static mesh usage enabled.',
        'Nanite off. LOD screen thresholds derived from the manifest at 1080p.',
    ]


def main():
    global unreal
    import unreal
    OUTPUT.mkdir(parents=True, exist_ok=True)
    report = {'engine': unreal.SystemLibrary.get_engine_version(), 'run_id': RUN_ID,
              'passed': False, 'raw_import': [], 'errors': []}
    try:
        run(read(CONFIG_PATH), report)
    except Exception:
        report['passed'] = False
        report['errors'].append(traceback.format_exc())
        unreal.log_error(report['errors'][-1])
    finally:
        save_json('import.json', report)
        unreal.SystemLibrary.quit_editor()


if __name__ == '__main__':
    main()
