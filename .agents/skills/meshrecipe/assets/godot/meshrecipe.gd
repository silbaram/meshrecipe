extends Node3D
## MeshRecipe static fleets (Godot 4.7). Give configure() local Transform3Ds
## and an external manifest. For "lod" and "combined", call update_camera()
## before drawing and whenever the active camera, viewport or fleet moves.
## Use make_independent(i) before animating a vehicle or changing its pose.

@export_range(0.0, 0.45) var hysteresis := 0.10

var _scenes: Array[PackedScene] = []
var _parts: Array[Dictionary] = []  # Mesh -> per-part transforms, by level
var _sorted: Array[Array] = []       # alpha blended parts need individual sorting
var _thresholds: Array[float] = []
var _center: Vector3
var _radius: float
var _adaptive: bool
var _batched: bool
var _placements: Array[Transform3D] = []
var _cells: Array[Vector3i] = []
var _levels: Array[int] = []
var _counts: Array[int] = []
var _single: Dictionary[int, Node3D] = {}
var _pinned: Dictionary = {}
# Each key is (cell x, y, z, level). Only rewrite buffers in changed groups.
var _members: Dictionary = {}
var _dirty: Dictionary = {}
var _groups: Dictionary[Vector4i, Node3D] = {}
var _multimeshes := 0
var _last_view: Array = []
var _preview := -1


static func choose_mode(data: Dictionary, count: int) -> String:
	var policy: Dictionary = data.get("placement", {})
	var option: String = policy.get("instancing", "auto")
	var batch: bool = option == "on" or (option == "auto" and count >= policy.get("instance_at", 50))
	if data.levels.size() == 1:
		return "instanced" if batch else "base"
	return "combined" if batch else "lod"


func configure(manifest_path: String, transforms: Array, mode: String = "auto") -> bool:
	if mode not in ["auto", "base", "lod", "instanced", "combined"]:
		return _fail("Unknown mode " + mode)
	if not FileAccess.file_exists(manifest_path):
		return _fail("Manifest not found " + manifest_path)
	var data = JSON.parse_string(FileAccess.get_file_as_string(manifest_path))
	if not data is Dictionary or not data.get("levels") is Array or data.levels.is_empty():
		return _fail("Missing LOD levels")
	if mode == "auto":
		mode = choose_mode(data, transforms.size())
	if not data.get("center") is Array or data.center.size() != 3:
		return _fail("Expected a three-component center")
	for value in data.center:
		if not _number(value):
			return _fail("Invalid center")
	for field in ["radius", "cell_size"]:
		if not _number(data.get(field)) or data[field] <= 0:
			return _fail("Invalid " + field)
	for placement in transforms:
		if not placement is Transform3D or not placement.is_finite():
			return _fail("Invalid placement")
	var thresholds: Array[float] = []
	var paths: Array[String] = []
	for level in data.levels:
		if not level is Dictionary or not level.get("glb") is String or not _number(level.get("min_pixels")):
			return _fail("Each level requires glb and min_pixels")
		var path: String = level.glb.replace("\\", "/")
		if path.is_absolute_path() or ".." in path.split("/") or path.get_extension().to_lower() != "glb":
			return _fail("Use a relative GLB path inside the package")
		if level.min_pixels < 0 or (not thresholds.is_empty() and level.min_pixels >= thresholds.back()):
			return _fail("min_pixels must be strictly decreasing")
		thresholds.append(level.min_pixels)
		paths.append(manifest_path.get_base_dir().path_join(path))
	if thresholds.back() != 0.0:
		return _fail("The last level must start at zero pixels")

	# Stage all imports before replacing an existing fleet. Fixed modes only
	# need LOD0. The PackedScenes own the shared mesh and material resources.
	var adaptive := mode in ["lod", "combined"]
	var scenes: Array[PackedScene] = []
	var parts: Array[Dictionary] = []
	var sorted: Array[Array] = []
	if not data.get("shared_materials", false) is bool:
		return _fail("shared_materials must be a boolean")
	var share: bool = data.get("shared_materials", false) or data.get("reuse_material_sets", false) == true
	var sets := {}
	for i in (paths.size() if adaptive else 1):
		var packed := PackedScene.new()
		var meshes := {}
		var alpha := []
		var key = data.levels[i].get("material_set", 0 if data.get("shared_materials", false) else i)
		if not _number(key):
			return _fail("Invalid material set")
		if not sets.has(key):
			sets[key] = {}
		if not _load_level(paths[i], packed, meshes, alpha, sets[key], share):
			return _fail("Could not load flat static model " + paths[i])
		scenes.append(packed)
		parts.append(meshes)
		sorted.append(alpha)

	for node in _groups.values() + _single.values():
		node.free()
	_groups.clear()
	_single.clear()
	_pinned.clear()
	_members.clear()
	_dirty.clear()
	_last_view.clear()
	_multimeshes = 0
	_scenes = scenes
	_parts = parts
	_sorted = sorted
	_thresholds = thresholds
	_center = Vector3(data.center[0], data.center[1], data.center[2])
	_radius = data.radius
	_adaptive = adaptive
	_batched = mode in ["instanced", "combined"]
	_placements.assign(transforms)
	_levels.resize(transforms.size())
	_levels.fill(-1)
	_preview = -1
	_counts.resize(thresholds.size())
	_counts.fill(0)
	# Place the center of a cell at the local origin so small symmetric
	# formations use a single batch even if coordinates change sign.
	_cells.clear()
	for i in transforms.size():
		_cells.append(Vector3i(((_placements[i] * _center) / data.cell_size).round()))
		if not _adaptive:
			_assign(i, 0)
	_flush()
	return true


func _number(value: Variant) -> bool:
	return (value is float or value is int) and is_finite(value)


func _fail(message: String) -> bool:
	push_error("MeshRecipe: " + message)
	return false


# Enable shared_materials only for exporter-verified, identical material
# definitions and images. Match by unique name even if indices change.
func _reuse_materials(state: GLTFState, common: Dictionary) -> bool:
	var current := {}
	for material in state.get_materials():
		if not material or material.resource_name.is_empty() or current.has(material.resource_name):
			return false
		current[material.resource_name] = material
	if common.is_empty():
		common.merge(current)
	return common.keys().all(func(key): return current.has(key)) and common.size() == current.size()


func _load_level(path: String, packed: PackedScene, meshes: Dictionary, alpha: Array,
		common: Dictionary, share: bool) -> bool:
	var document := GLTFDocument.new()
	var state := GLTFState.new()
	if document.append_from_file(path, state) != OK:
		return false
	var scene := document.generate_scene(state)
	if not scene:
		return false
	if share and not _reuse_materials(state, common):
		scene.free()
		return _fail("shared_materials requires matching unique names in every level")
	# The exporter writes flat named nodes. A translation on a shared mesh
	# is part of the model and must be applied inside each vehicle's basis.
	var valid := scene is Node3D and scene.get_child_count() > 0
	for part in scene.get_children():
		if not part is MeshInstance3D or not part.mesh or part.get_child_count() or part.skin or part.get_blend_shape_count():
			valid = false
			break
		var mesh: Mesh = part.mesh
		var offset: Transform3D = scene.transform * part.transform
		var blended := false
		for s in mesh.get_surface_count():
			var material := mesh.surface_get_material(s) as BaseMaterial3D
			if share and material and common.has(material.resource_name):
				mesh.surface_set_material(s, common[material.resource_name])
			if material and material.transparency in [BaseMaterial3D.TRANSPARENCY_ALPHA, BaseMaterial3D.TRANSPARENCY_ALPHA_DEPTH_PRE_PASS]:
				blended = true
		if blended:
			alpha.append([mesh, offset])
		else:
			if not meshes.has(mesh):
				meshes[mesh] = []
			meshes[mesh].append(offset)
	valid = valid and packed.pack(scene) == OK
	scene.free()
	return valid


## Compare levels with a fixed camera. Use -1 to restore adaptive selection.
func preview_level(level: int) -> bool:
	if not _adaptive or level < -1 or level >= _scenes.size():
		return false
	_preview = level
	_last_view.clear()
	return true


func update_camera(camera: Camera3D) -> void:
	if not _adaptive or not camera or not camera.is_inside_tree() or not is_inside_tree():
		return
	var view := camera.get_camera_transform()
	var projection := camera.get_camera_projection()
	var height := camera.get_viewport().get_visible_rect().size.y
	var world := global_transform
	var key := [view, projection, height, world, hysteresis]
	if _last_view == key:
		return
	_last_view = key
	var to_eye := view.affine_inverse() * world
	# Vertical projection automatically handles KEEP_WIDTH, KEEP_HEIGHT and
	# asymmetric frusta. The longest diameter of the projected sphere grows
	# off-axis and approaches infinity as the sphere meets the camera plane.
	var pixels := absf(projection.y.y) * height
	for i in _placements.size():
		if _pinned.has(i):
			continue
		var pose := to_eye * _placements[i]
		var scale := pose.basis.get_scale().abs()
		var radius := _radius * scale[scale.max_axis_index()]
		var diameter := pixels * radius
		if camera.projection != Camera3D.PROJECTION_ORTHOGONAL:
			var point := pose * _center
			var depth := -point.z
			if depth <= -radius:
				diameter = 0.0
			elif depth <= radius:
				diameter = INF
			else:
				var gap := depth * depth - radius * radius
				diameter *= sqrt(gap + point.x * point.x + point.y * point.y) / gap
		var level := _preview if _preview >= 0 else _choose(diameter, _levels[i])
		if level != _levels[i]:
			_assign(i, level)
	_flush()


func _choose(pixels: float, previous: int) -> int:
	var level := maxi(previous, 0)
	var margin := hysteresis if previous >= 0 else 0.0
	while level > 0 and pixels >= _thresholds[level - 1] * (1.0 + margin):
		level -= 1
	while level + 1 < _thresholds.size() and pixels < _thresholds[level] * (1.0 - margin):
		level += 1
	return level


## Pin this vehicle to LOD0 as an editable scene. Part transforms may be
## animated independently. Materials and meshes are still shared resources.
func make_independent(index: int) -> Node3D:
	if index < 0 or index >= _levels.size():
		return null
	_pinned[index] = true
	if not _single.has(index) or _levels[index] != 0:
		_assign(index, 0)
		_flush()
	return _single[index]


## Discard local edits and restore the original placement. Adaptive fleets
## wait for the next update_camera() so an old LOD cannot bias selection.
func return_to_crowd(index: int) -> void:
	if not _pinned.erase(index):
		return
	_assign(index, -1 if _adaptive else 0)
	_last_view.clear()
	_flush()


func _assign(index: int, level: int) -> void:
	var cell := _cells[index]
	var previous := _levels[index]
	if previous >= 0:
		_counts[previous] -= 1
		if _single.has(index):
			_single[index].free()
			_single.erase(index)
		else:
			var old := Vector4i(cell.x, cell.y, cell.z, previous)
			_members[old].erase(index)
			_dirty[old] = true
	_levels[index] = level
	if level < 0:
		return
	_counts[level] += 1
	if not _batched or _pinned.has(index):
		var instance := _scenes[level].instantiate() as Node3D
		instance.transform = _placements[index] * instance.transform
		_single[index] = instance
		add_child(instance)
	else:
		var key := Vector4i(cell.x, cell.y, cell.z, level)
		if not _members.has(key):
			_members[key] = {}
		_members[key][index] = true
		_dirty[key] = true


func _flush() -> void:
	for key: Vector4i in _dirty:
		var members: Dictionary = _members[key]
		var meshes := _parts[key.w]
		var group := _groups.get(key) as Node3D
		if members.is_empty():
			_members.erase(key)
			if group:
				group.free()
				_groups.erase(key)
				_multimeshes -= meshes.size()
			continue
		if not group:
			group = Node3D.new()
			_groups[key] = group
			add_child(group)
			for mesh in meshes:
				var batch := MultiMesh.new()
				batch.transform_format = MultiMesh.TRANSFORM_3D
				batch.mesh = mesh
				var node := MultiMeshInstance3D.new()
				node.multimesh = batch
				group.add_child(node)
				_multimeshes += 1
		# Keep buffers while the cell is occupied. Shrinking a group only
		# changes the visible prefix, avoiding allocation churn on switches.
		for n in meshes.size():
			var batch: MultiMesh = group.get_child(n).multimesh
			var offsets: Array = meshes[batch.mesh]
			var count := members.size() * offsets.size()
			if count > batch.instance_count:
				batch.instance_count = count
			var slot := 0
			for i in members:
				for offset in offsets:
					batch.set_instance_transform(slot, _placements[i] * offset)
					slot += 1
			batch.visible_instance_count = count
		var slot := meshes.size()
		if not _sorted[key.w].is_empty():
			for i in members:
				for part in _sorted[key.w]:
					if slot == group.get_child_count():
						group.add_child(MeshInstance3D.new())
					var node := group.get_child(slot) as MeshInstance3D
					node.mesh = part[0]
					node.transform = _placements[i] * part[1]
					slot += 1
		while group.get_child_count() > slot:
			group.get_child(-1).free()
	_dirty.clear()


## Counts include offscreen vehicles. A MultiMesh can have several surfaces,
## so "multimeshes" is a group count, not a rendering draw-call count.
func stats() -> Dictionary:
	return {"counts": _counts.duplicate(), "multimeshes": _multimeshes,
		"cell_levels": _groups.size(), "independent": _pinned.size()}
