extends SceneTree
## Run with --headless --path Godot --script res://physics_check.gd -- ABS_NEW.json
## Tests the exported manifest and real physics space, including overlapping shapes.

const Fleet = preload("res://meshrecipe.gd")
const Parts = preload("res://parts.gd")
const ANGLE := 0.43

var fleet := Fleet.new()
var model: Node3D
var rig: Dictionary
var groups := {}
var colliders: Array
var meshes: Array
var originals: Array[Transform3D] = []
var membership := {}
var tolerance: float
var reason := ""
var report := {"passed": false, "physics_hits": {}, "pivots": [], "max_position_error": 0.0}


func _initialize() -> void:
	call_deferred("_run")


func _fail(message: String) -> bool:
	reason = message
	push_error("Physics check: " + message)
	return false


func _vec(row: Array) -> Vector3:
	return Vector3(row[0], row[1], row[2])


# Independently compose the expected model-space rotations from the manifest.
func _expected(key: String, angle: float) -> Transform3D:
	var transform := Transform3D.IDENTITY
	while key != "":
		var group: Dictionary = groups[key]
		var center := _vec(group.center)
		var rotation := Basis(_vec(group.axis).normalized(), angle)
		transform = Transform3D(rotation, center - rotation * center) * transform
		key = group.get("parent", "")
	return model.global_transform * transform


func _hit(node: CollisionShape3D, point: Vector3) -> bool:
	var query := PhysicsPointQueryParameters3D.new()
	query.position = point
	var space := model.get_world_3d().direct_space_state
	for hit in space.intersect_point(query, colliders.size() + 1):
		var body := hit.collider as StaticBody3D
		if body == node.get_parent() and body.shape_owner_get_owner(body.shape_find_owner(hit.shape)) == node:
			return true
	return false


func _check_shapes(label: String, angle: float) -> bool:
	var count := 0
	for i in colliders.size():
		var row: Dictionary = colliders[i]
		var node: CollisionShape3D = rig.shapes[i]
		var key: String = row.get("group", "") if not groups.is_empty() else ""
		var frame := _expected(key, angle)
		var center := frame * _vec(row.center)
		if node.global_position.distance_to(center) > tolerance or node.get_parent() != rig.bodies.get(key):
			return _fail("%s: misplaced collision shape %d" % [label, i])
		if row.shape == "box":
			var box := node.shape as BoxShape3D
			if not box or not box.size.is_equal_approx(_vec(row.size)) or not node.global_basis.is_equal_approx(frame.basis):
				return _fail("Wrong box size or rotation at %d" % i)
		else:
			var cylinder := node.shape as CylinderShape3D
			var axis := frame.basis * _vec(row.axis).normalized()
			if not cylinder or not is_equal_approx(cylinder.radius, row.radius) or not is_equal_approx(cylinder.height, row.height) or not node.global_basis.y.is_equal_approx(axis):
				return _fail("Wrong cylinder size or axis at %d" % i)
		if not _hit(node, center):
			return _fail("%s: physics query missed shape %d" % [label, i])
		count += 1
	report.physics_hits[label] = count
	return true


func _check_pose(label: String, angle: float) -> bool:
	for key in groups:
		var pivot: Node3D = rig.pivots[key]
		var group: Dictionary = groups[key]
		var expected := _expected(key, angle)
		if pivot.global_position.distance_to(expected * _vec(group.center)) > tolerance:
			return _fail("Wrong pivot center for " + key)
		if not pivot.global_basis.is_equal_approx(expected.basis) or not rig.axes[key].is_equal_approx(_vec(group.axis).normalized()):
			return _fail("Wrong pivot orientation for " + key)
	for i in meshes.size():
		var mesh: MeshInstance3D = meshes[i]
		var key: String = membership.get(i, "")
		var expected := _expected(key, angle) * originals[i]
		var distance := mesh.global_position.distance_to(expected.origin)
		report.max_position_error = maxf(report.max_position_error, distance)
		if distance > tolerance or not mesh.global_basis.is_equal_approx(expected.basis):
			return _fail(label + ": incorrect mesh transform " + String(mesh.name))
	return _check_shapes(label, angle)


func _exercise(manifest: String, data: Dictionary) -> bool:
	var parts: Dictionary = data.parts
	var placement := Transform3D(Basis(Vector3.UP, -0.59), Vector3(2, 1, -3) * data.radius)
	var other := placement.translated(Vector3.RIGHT * data.radius * 8)
	if not fleet.configure(manifest, [placement, other], "instanced"):
		return _fail("Could not instantiate LOD0")
	var source := manifest.get_base_dir().path_join(data.levels[0].glb)
	report.lod0_sha256 = FileAccess.get_sha256(source)
	if report.lod0_sha256.is_empty() or data.levels[0].get("glb_sha256", "") != report.lod0_sha256:
		return _fail("LOD0 GLB checksum mismatch")
	model = fleet.make_independent(0)
	if not model or fleet.stats().independent != 1:
		return _fail("Expected exactly one independent scene")
	meshes = model.get_children()
	for mesh in meshes:
		originals.append(mesh.transform)
	tolerance = maxf(1e-6, data.radius * 1e-5)
	rig = Parts.attach(model, parts)
	if rig.is_empty():
		return _fail("Part attachment failed")
	var enabled: Array = parts.get("groups", []) if parts.get("pivots_enabled", true) else []
	colliders = parts.get("colliders", []) if parts.get("colliders_enabled", true) else []
	if enabled.is_empty() and colliders.is_empty():
		return _fail("No enabled pivots or collision shapes")
	if rig.pivots.size() != enabled.size() or rig.shapes.size() != colliders.size():
		return _fail("Pivot or collision count mismatch")
	if fleet.find_children("*", "CollisionShape3D", true, false).size() != colliders.size():
		return _fail("Unexpected collision shapes in the crowd")
	for group in enabled:
		var key: String = group.name
		groups[key] = group
		var pivot: Node3D = rig.pivots[key]
		if pivot.get_parent() != rig.pivots.get(group.get("parent", ""), model):
			return _fail("Wrong pivot parent for " + key)
		var indices: Array = group.get("node_indices", [])
		if indices.size() != group.nodes.size():
			return _fail("Expected exported LOD0 node_indices for " + key)
		for index in indices:
			if meshes[int(index)].get_parent() != pivot:
				return _fail("Incorrect mesh parent for " + key)
			membership[int(index)] = key
		report.pivots.append({"name": key, "meshes": indices.size(), "axis": group.axis})
	report.merge({"mesh_count": meshes.size(), "pivot_count": groups.size(),
		"collider_count": colliders.size(), "body_count": rig.bodies.size(), "test_radians": 0.0 if groups.is_empty() else ANGLE})
	var stages := ["rest"] if groups.is_empty() else ["rest", "rotated", "restored"]
	for label in stages:
		var angle := ANGLE if label == "rotated" else 0.0
		if label != "rest":
			for key in groups:
				rig.pivots[key].basis = Basis(rig.axes[key], angle)
		await physics_frame
		await physics_frame
		if not _check_pose(label, angle):
			return false

	fleet.return_to_crowd(0)
	await physics_frame
	await physics_frame
	if fleet.stats().independent != 0 or not fleet.find_children("*", "CollisionObject3D", true, false).is_empty():
		return _fail("Collision body remained in the crowd")
	for row in colliders:
		var query := PhysicsPointQueryParameters3D.new()
		query.position = placement * _vec(row.center)
		if not fleet.get_world_3d().direct_space_state.intersect_point(query).is_empty():
			return _fail("Residual collision after return to crowd")
	report.crowd_cleanup = true
	return true


func _run() -> void:
	root.add_child(fleet)
	# A script/runtime error must never leave a CI process waiting forever.
	create_timer(60.0).timeout.connect(func():
		_fail("Timeout")
		quit(2))
	var args := OS.get_cmdline_user_args()
	if args.size() != 1 or not args[0].is_absolute_path() or args[0].get_extension().to_lower() != "json" or FileAccess.file_exists(args[0]):
		_fail("Pass a new absolute JSON output path after --")
		quit(2)
		return
	var output := args[0]
	var manifest := ProjectSettings.globalize_path("res://").path_join("../manifest.json").simplify_path()
	var data = JSON.parse_string(FileAccess.get_file_as_string(manifest))
	if not data is Dictionary or not data.get("parts") is Dictionary or not data.get("levels") is Array or data.levels.is_empty():
		_fail("Expected ../manifest.json with parts and levels")
		quit(2)
		return
	report.godot = Engine.get_version_info().string
	report.source_sha256 = data.get("source_sha256", "")
	report.manifest_sha256 = FileAccess.get_sha256(manifest)
	report.passed = await _exercise(manifest, data)
	if not report.passed:
		report.error = reason
	if FileAccess.file_exists(output) or DirAccess.make_dir_recursive_absolute(output.get_base_dir()) != OK:
		_fail("Cannot create output " + output)
		quit(2)
		return
	var file := FileAccess.open(output, FileAccess.WRITE)
	if not file or not file.store_string(JSON.stringify(report, "  ") + "\n"):
		_fail("Could not write " + output)
		quit(2)
		return
	file.close()
	print("PHYSICS ", "OK " if report.passed else "FAILED ", JSON.stringify(report))
	quit(0 if report.passed else 1)
