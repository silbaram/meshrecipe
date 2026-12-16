extends RefCounted
## Attach model-space pivots and simple static collision to one independent
## LOD0 scene. Set a pivot's basis to Basis(rig.axes[name], angle) to pose it.
## The fleet frees this subtree on return_to_crowd() or reconfiguration.


static func _fail(reason: String) -> Dictionary:
	push_error("MeshRecipe parts: " + reason)
	return {}


static func _number(v: Variant) -> bool:
	return (v is float or v is int) and is_finite(v)


static func _vector(v: Variant) -> Vector3:
	if v is Array and v.size() == 3 and _number(v[0]) and _number(v[1]) and _number(v[2]):
		return Vector3(v[0], v[1], v[2])
	return Vector3.INF


static func _axis(v: Variant) -> Vector3:
	var value := _vector(v)
	return value.normalized() if value.is_finite() and value.length_squared() > 1e-12 else Vector3.ZERO


# Unmodified LOD0 children have the same order as the exported scene roots.
# Godot replaces '/', '.', etc. and may append a number to resolve collisions.
static func _resolve(group: Dictionary, children: Array, claimed: Dictionary) -> Array:
	var names = group.get("nodes")
	var indices = group.get("node_indices", [])
	if not names is Array or not indices is Array or (indices.size() and indices.size() != names.size()):
		return []
	var result := []
	for i in names.size():
		if not names[i] is String or names[i].is_empty():
			return []
		var expected: String = names[i].validate_node_name()
		var node: MeshInstance3D
		if indices.is_empty():
			for child in children:
				if child.name == expected:
					node = child as MeshInstance3D
					break
		else:
			var index = indices[i]
			if not _number(index) or index < 0 or index >= children.size() or index != int(index):
				return []
			node = children[int(index)] as MeshInstance3D
			if node and node.name != expected:
				var actual := String(node.name)
				if not actual.begins_with(expected) or not actual.trim_prefix(expected).is_valid_int():
					return []
		if not node or claimed.has(node):
			return []
		claimed[node] = true
		result.append(node)
	return result


static func _shape(row: Dictionary) -> Shape3D:
	match row.get("shape"):
		"box":
			var size := _vector(row.get("size"))
			if size.is_finite() and size[size.min_axis_index()] > 0:
				var box := BoxShape3D.new()
				box.size = size
				return box
		"cylinder":
			if not _number(row.get("radius")) or not _number(row.get("height")):
				return null
			if row.radius > 0 and row.height > 0 and _axis(row.get("axis")) != Vector3.ZERO:
				var cylinder := CylinderShape3D.new()
				cylinder.radius = row.radius
				cylinder.height = row.height
				return cylinder
	return null


static func attach(model: Node3D, parts: Dictionary) -> Dictionary:
	if not is_instance_valid(model) or model.has_meta(&"_meshrecipe_parts"):
		return _fail("Expected a fresh independent model")
	for key in ["pivots_enabled", "colliders_enabled"]:
		if not parts.get(key, true) is bool:
			return _fail("Invalid " + key)
	var groups = parts.get("groups", []) if parts.get("pivots_enabled", true) else []
	var colliders = parts.get("colliders", []) if parts.get("colliders_enabled", true) else []
	if not groups is Array or not colliders is Array:
		return _fail("Expected groups and colliders arrays")

	# Resolve everything before touching the model. Reparenting changes child indices.
	var children := model.get_children()
	var claimed := {}
	var members := {}
	var axes := {}
	var centers := {"": Vector3.ZERO}
	var parents := {}
	for group in groups:
		if not group is Dictionary or not group.get("name") is String or not group.get("parent", "") is String:
			return _fail("Invalid pivot group")
		var key: String = group.name
		if centers.has(key) or key.strip_edges().is_empty():
			return _fail("Duplicate or empty pivot " + key)
		centers[key] = _vector(group.get("center"))
		axes[key] = _axis(group.get("axis"))
		parents[key] = group.get("parent", "")
		members[key] = _resolve(group, children, claimed)
		if not centers[key].is_finite() or axes[key] == Vector3.ZERO or members[key].is_empty():
			return _fail("Invalid pivot or unresolved LOD0 mesh in " + key)

	var order := []
	while order.size() < groups.size():
		var previous := order.size()
		for key in parents:
			if key not in order and (parents[key] == "" or parents[key] in order):
				order.append(key)
		if order.size() == previous:
			return _fail("Unknown or circular pivot parent")

	var resources := []
	for row in colliders:
		if not row is Dictionary or not row.get("group", "") is String or not _vector(row.get("center")).is_finite():
			return _fail("Invalid collider")
		if parts.get("pivots_enabled", true) and not centers.has(row.get("group", "")):
			return _fail("Unknown collider group")
		var resource := _shape(row)
		if not resource:
			return _fail("Invalid collider shape or dimensions")
		resources.append(resource)

	var pivots := {}
	for key in order:
		var pivot := Node3D.new()
		pivot.name = "Pivot_" + String(key).validate_node_name()
		pivot.position = centers[key] - centers[parents[key]]
		pivots.get(parents[key], model).add_child(pivot, true)
		pivots[key] = pivot
		for mesh in members[key]:
			# Imported offsets (including deduplicated mesh translations) are
			# in model space. All pivots have identity basis in the rest pose.
			mesh.reparent(pivot, false)
			mesh.position -= centers[key]

	# A CollisionShape3D must be a direct child of its physics body. Use a
	# separate static body per moving group so its shapes follow the pivot.
	var bodies := {}
	var shapes: Array[CollisionShape3D] = []
	for i in colliders.size():
		var row: Dictionary = colliders[i]
		var key: String = row.get("group", "") if parts.get("pivots_enabled", true) else ""
		if not bodies.has(key):
			var body := StaticBody3D.new()
			body.name = "Collision"
			pivots.get(key, model).add_child(body, true)
			bodies[key] = body
		var node := CollisionShape3D.new()
		node.shape = resources[i]
		node.position = _vector(row.center) - centers[key]
		if node.shape is CylinderShape3D:
			var y := _axis(row.axis)
			var ref := Vector3.BACK if absf(y.z) < 0.99 else Vector3.RIGHT
			var x := y.cross(ref).normalized()
			node.basis = Basis(x, y, x.cross(y))
		bodies[key].add_child(node)
		shapes.append(node)
	model.set_meta(&"_meshrecipe_parts", true)
	return {"pivots": pivots, "axes": axes, "body": bodies.get(""), "bodies": bodies, "shapes": shapes}
