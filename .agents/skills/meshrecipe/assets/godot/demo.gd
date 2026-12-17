extends Node

const Fleet = preload("res://meshrecipe.gd")
const DIMS = Vector2i(1920, 1080)
const MODES = ["base", "lod", "instanced", "combined"]
var canvas: SubViewport
var camera: Camera3D
var fleet: Fleet
var hud: Label
var manifest: String
var config: Dictionary
var center: Vector3
var radius: float
var focus: Vector3
var mode := 3
var automatic := true
var distance := 2.85
var benchmark := false
var output: String
var floor_mesh: MeshInstance3D
var rig := {}
var pose_enabled := false

func studio():
    canvas=SubViewport.new()
    canvas.size=DIMS
    canvas.own_world_3d=true
    canvas.render_target_update_mode=SubViewport.UPDATE_ALWAYS
    canvas.msaa_3d=Viewport.MSAA_DISABLED
    canvas.screen_space_aa=Viewport.SCREEN_SPACE_AA_FXAA
    add_child(canvas)
    RenderingServer.viewport_set_measure_render_time(canvas.get_viewport_rid(),true)
    var env=Environment.new()
    env.background_mode=Environment.BG_SKY
    env.sky=Sky.new()
    var mat=ProceduralSkyMaterial.new()
    mat.sky_top_color=Color(0.56,0.63,0.72)
    mat.sun_angle_max=0.0
    mat.sky_horizon_color=Color(0.86,0.89,0.93)
    mat.ground_horizon_color=mat.sky_horizon_color
    mat.ground_bottom_color=Color(0.19,0.21,0.25)
    env.sky.sky_material=mat
    env.ambient_light_source=Environment.AMBIENT_SOURCE_SKY
    env.ambient_light_energy=0.8
    env.tonemap_mode=Environment.TONE_MAPPER_ACES
    env.tonemap_exposure=0.55
    env.tonemap_white=5.6
    var w=WorldEnvironment.new()
    w.environment=env
    canvas.add_child(w)
    floor_mesh=MeshInstance3D.new()
    var plane=PlaneMesh.new()
    plane.size=Vector2(300,300)*radius
    var p=StandardMaterial3D.new()
    p.albedo_color=Color("#3e4552")
    p.roughness=0.9
    plane.material=p
    floor_mesh.mesh=plane
    floor_mesh.position.y=-0.002*radius
    floor_mesh.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    canvas.add_child(floor_mesh)
    var ridge=DirectionalLight3D.new()
    ridge.shadow_enabled=true
    ridge.directional_shadow_mode=DirectionalLight3D.SHADOW_ORTHOGONAL
    ridge.directional_shadow_max_distance=90*radius
    ridge.light_angular_distance=0
    ridge.light_energy=1.65
    ridge.light_color=Color(1,0.95,0.88)
    canvas.add_child(ridge)
    ridge.look_at(Vector3(0.55,-1,-0.42),Vector3.UP)
    var fill=DirectionalLight3D.new()
    fill.light_energy=0.78
    fill.light_color=Color(0.73,0.87,1)
    canvas.add_child(fill)
    fill.look_at(Vector3(-0.8,-0.45,0.3),Vector3.UP)
    camera=Camera3D.new()

    canvas.add_child(camera)
    camera.current=true

    fleet = Fleet.new()
    canvas.add_child(fleet)
    if not benchmark:
        hud = Label.new()
        var preview := TextureRect.new()
        preview.texture = canvas.get_texture()
        preview.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
        preview.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
        preview.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
        add_child(preview)
        add_child(hud)
        hud.position = Vector2(20, 18)
        hud.add_theme_color_override("font_outline_color", Color("#171b25"))
        hud.add_theme_constant_override("outline_size", 6)

func arrange(n: int, choice: int) -> bool:
    if automatic and not benchmark:
        choice = MODES.find(Fleet.choose_mode(config, n))
    var cols: int = {1:1, 10:5, 50:10, 100:10}[n]
    var rows := int(n / cols)
    var tilt := 0.34 if n == 1 else 0.57
    var transforms := []
    var basis := Basis(Vector3.UP, -0.59)
    for i in n:
        var x := (i % cols - (cols-1)*0.5)*2.12
        var z := (int(i/cols) - (rows-1)*0.5)*3.3
        var pos := Vector3(x, 0, z)*radius + focus - basis*center
        transforms.append(Transform3D(basis, pos))
    if not fleet.configure(manifest, transforms, MODES[choice]):
        return false
    rig.clear()
    pose_enabled = false
    mode = choice
    if n == 1:
        dolly()
    else:
        var h := maxf((rows-1)*3.3*sin(tilt)+2.05, cols*2.12*9/16.0)*1.07
        camera.set_orthogonal(h*radius, 0.02*radius, 100*radius)
        camera.position = focus + Vector3(0,sin(tilt),cos(tilt))*27.0*radius
        camera.look_at(focus, Vector3.UP)
        fleet.update_camera(camera)
    return true

func dolly():
    camera.set_perspective(42, 0.015*radius, maxf(100.0, distance+3)*radius)
    camera.position = focus + Vector3(0,0.31,1).normalized()*distance*radius
    camera.look_at(focus, Vector3.UP)
    fleet.update_camera(camera)

func toggle_parts():
    if not config.has("parts") or fleet.stats().counts.max() != 1:
        return
    if rig.is_empty():
        var model := fleet.make_independent(0)
        rig = preload("res://parts.gd").attach(model, config.parts)
        if rig.is_empty():
            fleet.return_to_crowd(0)
            return
        pose_enabled = true
    else:
        rig.clear()
        pose_enabled = false
        fleet.return_to_crowd(0)
    fleet.update_camera(camera)

func _input(event):
    if benchmark or not camera:
        return
    if event is InputEventKey and event.pressed and not event.echo:
        if event.keycode >= KEY_1 and event.keycode <= KEY_4:
            automatic = false
            if not arrange(1, event.keycode-KEY_1):
                get_tree().quit(1)
        elif event.keycode >= KEY_F1 and event.keycode <= KEY_F4:
            fleet.preview_level(event.keycode - KEY_F1)
        elif event.keycode == KEY_A:
            fleet.preview_level(-1)
        elif event.keycode == KEY_0:
            automatic = true
            if not arrange(1 if fleet.stats().counts.max() == 1 else 100, mode):
                get_tree().quit(1)
        elif event.keycode == KEY_P:
            toggle_parts()
        elif event.keycode == KEY_SPACE:
            if not arrange(100 if fleet.stats().counts.max() == 1 else 1, mode):
                get_tree().quit(1)
    if event is InputEventMouseButton and event.pressed and camera.projection == Camera3D.PROJECTION_PERSPECTIVE:
        if event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
            distance = clampf(distance * (0.88 if event.button_index == MOUSE_BUTTON_WHEEL_UP else 1/0.88), 1.6, 90.0)
            dolly()

func _process(_delta):
    if camera:
        if pose_enabled:
            var t := Time.get_ticks_msec() / 1000.0
            for group in config.parts.groups:
                if rig.pivots.has(group.name):
                    var angle := t * 1.8 if group.kind == "wheel" else sin(t) * (0.48 if group.kind == "pan" else 0.16)
                    rig.pivots[group.name].basis = Basis(rig.axes[group.name], angle)
        fleet.update_camera(camera)
        if not benchmark:
            hud.text = "MESHRECIPE    /    %s    /    %s FPS\nLOD counts   %s\n1 LOD0   2 LOD   3 MultiMesh   4 Both      Wheel Zoom    Space 1 / 100\nAdaptive modes    F1-F4 Inspect LOD    A Auto" % [
                MODES[mode].to_upper(), Engine.get_frames_per_second(), str(fleet.stats().counts)]
            hud.text += "\n0   Placement policy   " + ("ON" if automatic else "OFF")
            if config.has("parts"):
                hud.text += "\nP   " + ("Release LOD0" if pose_enabled else "Inspect parts on one model")

func settle(seconds: float, frames: int):
    var start := Time.get_ticks_usec()
    var count := 0
    while Time.get_ticks_usec() - start < seconds*1000000 or count < frames:
        await RenderingServer.frame_post_draw
        count += 1

func capture(label: String) -> bool:
    return canvas.get_texture().get_image().save_png(output.path_join(label+".png")) == OK

func sweep() -> bool:
    if not arrange(1, 3):
        return false
    # Use the interior of each pixel band and test actual hysteresis in both directions.
    var levels: Array = config.levels
    for i in range(levels.size()) + range(levels.size()-2, -1, -1):
        var pixels: float = maxf(720.0, levels[0].min_pixels * 1.3)
        if i > 0:
            pixels = (levels[i-1].min_pixels + levels[i].min_pixels) * 0.5
        distance = sqrt(1.0 + pow(DIMS.y / tan(deg_to_rad(21.0)) / pixels, 2))
        dolly()
        await settle(0.16, 6)
        if fleet.stats().counts[i] != 1:
            push_error("LOD sweep failed at level "+str(i))
            return false
        var file := "switch_"+str(i)
        if not FileAccess.file_exists(output.path_join(file+".png")) and not capture(file):
            return false
        print("SWITCH ", i, "  ", fleet.stats().counts)
    distance = 2.85
    dolly()
    for i in levels.size():
        if not fleet.preview_level(i):
            return false
        fleet.update_camera(camera)
        await settle(0.16, 6)
        if fleet.stats().counts[i] != 1 or not capture("detail_"+str(i)):
            return false
    fleet.preview_level(-1)
    return true

func measure(n: int) -> Dictionary:
    var start := Time.get_ticks_usec()
    var previous := start
    var frames := []
    var gpu := 0.0
    while previous-start < 1800000 or frames.size() < 24:
        await RenderingServer.frame_post_draw
        var now := Time.get_ticks_usec()
        frames.append((now-previous)/1000.0)
        previous = now
        gpu += RenderingServer.viewport_get_measured_render_time_gpu(canvas.get_viewport_rid())
    var samples := frames.duplicate()
    frames.sort()
    var row := fleet.stats()
    row.merge({"mode": MODES[mode], "copies": n, "frames": frames.size(), "frame_ms": samples,
        "fps": 1000000.0*frames.size()/(previous-start), "p95_ms": frames[ceili(frames.size()*.95)-1],
        "gpu_ms": gpu/frames.size(),
        # End-of-sample device totals include the engine and all resident LODs.
        "texture_bytes_device": RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_TEXTURE_MEM_USED),
        "buffer_bytes_device": RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_BUFFER_MEM_USED),
        "video_bytes_device": RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_VIDEO_MEM_USED),
        "draws": canvas.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME),
        "shadows": canvas.get_render_info(Viewport.RENDER_INFO_TYPE_SHADOW, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME),
        "primitives": canvas.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME)})
    return row

func verified_level_hashes() -> Array[String]:
    var hashes: Array[String] = []
    for level in config.levels:
        var path: String = manifest.get_base_dir().path_join(level.glb)
        var digest := FileAccess.get_sha256(path)
        if digest.is_empty() or level.get("glb_sha256", "") != digest:
            push_error("Missing or mismatched GLB hash: " + path)
            return []
        hashes.append(digest)
    return hashes

func run_suite() -> bool:
    if DisplayServer.get_name() == "headless" or not output.is_absolute_path() or DirAccess.dir_exists_absolute(output):
        push_error("Benchmark needs a renderer and a new absolute output directory")
        return false
    var manifest_hash := FileAccess.get_sha256(manifest)
    var hashes := verified_level_hashes()
    if manifest_hash.is_empty() or hashes.is_empty():
        return false
    if DirAccess.make_dir_recursive_absolute(output) != OK or not await sweep():
        return false
    var report := {"godot": Engine.get_version_info().string, "gpu": RenderingServer.get_video_adapter_name(),
        "driver": RenderingServer.get_current_rendering_driver_name(), "renderer": RenderingServer.get_current_rendering_method(),
        "resolution": [DIMS.x,DIMS.y], "vsync": DisplayServer.window_get_vsync_mode(),
        "source_sha256": config.source_sha256, "manifest_sha256": manifest_hash,
        "level_sha256": hashes, "results": []}
    for n in [1, 10, 50, 100]:
        for choice in MODES.size():
            if not arrange(n, choice):
                return false
            await settle(1.0, 14)
            var row: Dictionary = await measure(n)
            if row.counts.max() != n or row.draws <= 1 or row.primitives <= 2:
                push_error("Empty draw or invalid count")
                return false
            if n in [1, 100] and not capture(MODES[choice]+"_"+str(n)):
                return false
            report.results.append(row)
            var summary := row.duplicate()
            summary.erase("frame_ms")
            print("MEASURE ", JSON.stringify(summary))
    var file := FileAccess.open(output.path_join("results.json"), FileAccess.WRITE)
    if not file:
        return false
    var written := file.store_string(JSON.stringify(report, "  "))
    file.close()
    return written

func _ready():
    var args := OS.get_cmdline_user_args()
    benchmark = args.size() == 2 and args[0] in ["benchmark", "quality"]
    manifest = ProjectSettings.globalize_path("res://").path_join("../manifest.json").simplify_path()
    var data = JSON.parse_string(FileAccess.get_file_as_string(manifest))
    if not data is Dictionary or not data.has("levels") or data.levels.is_empty():
        push_error("Expected ../manifest.json")
        get_tree().quit(1)
        return
    config = data
    center = Vector3(data.center[0], data.center[1], data.center[2])
    radius = data.radius
    focus = Vector3(0, center.y - data.get("floor_y", 0.0), 0)
    studio()
    if benchmark:
        output = args[1]
        if args[0] == "quality":
            var result: bool = await preload("res://quality.gd").new().run(self)
            print("QUALITY ", "OK" if result else "FAILED")
            get_tree().quit(0 if result else 1)
            return
        var success: bool = await run_suite()
        print("BENCHMARK ", "OK" if success else "FAILED")
        get_tree().quit(0 if success else 1)
    elif not arrange(1, mode):
        get_tree().quit(1)
