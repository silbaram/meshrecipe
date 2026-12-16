extends RefCounted
## Compare the same rendered pose at every level. Do not time screenshot readback
## as part of a moving camera frame. External models use the same thresholds.
const SIDE := 512
const MAX_SWITCH_SIDE := 4096
const PADDING := 8
const VIEWS := [Vector3(0, 0.33, 1), Vector3(1, 0.22, -0.65), Vector3(-1, 0.7, -1)]
const MIN_IOU := [1.0, 0.98, 0.96, 0.93]
const MAX_MAE := [0.0, 0.04, 0.065, 0.09]
const MAX_HOLE := [0.0, 0.001, 0.003, 0.006]
const MAX_CHANGED := [0.0, 0.05, 0.08, 0.10]

func compare(a: PackedByteArray, b: PackedByteArray, side: int = SIDE) -> Dictionary:
    var union := 0
    var overlap := 0
    var holes := 0
    var total := 0
    var jump := 0
    var stride := side * 4
    for p in range(0, a.size(), 4):
        var fg := a[p+3] >= 128
        var bg := b[p+3] >= 128
        if not fg and not bg:
            continue
        union += 1
        if fg and bg:
            overlap += 1
            var delta := absi(a[p]-b[p]) + absi(a[p+1]-b[p+1]) + absi(a[p+2]-b[p+2])
            total += delta
            if delta > 3*50:
                jump += 1
        elif fg and p >= stride*2 and p < a.size()-stride*2 and p%stride >= 8 and p%stride < stride-8:
            # Erode the reference mask to exclude the normal silhouette edge.
            if a[p-5] >= 128 and a[p+11] >= 128 and a[p+3-2*stride] >= 128 and a[p+3+2*stride] >= 128:
                holes += 1
    return {"iou": float(overlap)/maxi(1,union), "mae": float(total)/maxi(1,765*overlap),
        "inner_loss": float(holes)/maxi(1,union), "changed_fraction": float(jump)/maxi(1,overlap),
        "overlap": overlap, "valid": overlap >= 16 and union < side*side}

func capture(d, level: int, file: String, side: int = SIDE) -> PackedByteArray:
    d.fleet.preview_level(level)
    d.fleet.update_camera(d.camera)
    await d.settle(0.045, 4)
    if d.fleet.stats().counts[level] != 1:
        return PackedByteArray()
    var im: Image = d.canvas.get_texture().get_image()
    if im == null or im.get_size() != Vector2i(side, side):
        push_error("Cannot capture the requested %d x %d frame" % [side, side])
        return PackedByteArray()
    im.convert(Image.FORMAT_RGBA8)
    if not file.is_empty() and im.save_png(d.output.path_join(file)) != OK:
        return PackedByteArray()
    return im.get_data()

func motion(d) -> Dictionary:
    var levels: Array = d.config.levels
    d.fleet.preview_level(-1)
    var start := maxf(850, levels[0].min_pixels * 1.35)
    var stop := minf(42, levels[-2].min_pixels * 0.65) if levels.size() > 1 else 42.0
    var margin: float = d.fleet.hysteresis
    var boundaries_passed := true
    var transitions := []
    var times := []
    d.distance = sqrt(1.0 + pow(d.DIMS.y / tan(deg_to_rad(21.0)) / start, 2))
    d.dolly()
    await d.settle(.25, 8)
    var order := [d.fleet.stats().counts.find(1)]
    var previous_px := start
    var prev := Time.get_ticks_usec()
    for f in 241:
        var t := 1.0 - absf(f-120)/120.0
        var px := exp(lerpf(log(start), log(stop), t))
        d.distance = sqrt(1.0 + pow(d.DIMS.y / tan(deg_to_rad(21.0)) / px, 2))
        var begin := Time.get_ticks_usec()
        d.dolly()
        var cpu := (Time.get_ticks_usec()-begin)/1000.0
        await RenderingServer.frame_post_draw
        var now := Time.get_ticks_usec()
        var ms := (now-prev)/1000.0
        prev = now
        var current: int = d.fleet.stats().counts.find(1)
        if current != order.back():
            var old: int = order.back()
            var threshold := 0.0
            var crossed := false
            if old >= 0 and current >= 0 and absi(current-old) == 1:
                var coarser := current > old
                threshold = levels[mini(old,current)].min_pixels * (1.0-margin if coarser else 1.0+margin)
                # Projection and camera position use single precision. Allow only rounding error.
                var eps := threshold * 1e-5
                if coarser:
                    crossed = previous_px > px and previous_px >= threshold-eps and px <= threshold+eps
                else:
                    crossed = previous_px < px and previous_px <= threshold+eps and px >= threshold-eps
            boundaries_passed = boundaries_passed and crossed
            transitions.append({"from": old, "to": current, "frame": f, "pixels": px,
                "previous_pixels": previous_px, "threshold_pixels": threshold, "passed": crossed,
                "update_ms": cpu, "frame_ms": ms})
            order.append(current)
        previous_px = px
        times.append(ms)
    # A delayed frame can surface after the CPU changes LOD. Report both.
    for event in transitions:
        event["window_peak_ms"] = times.slice(event.frame, event.frame + 4).max()
    times.sort()
    return {"passed": boundaries_passed and order == range(levels.size()) + range(levels.size()-2,-1,-1),
        "hysteresis": margin, "boundaries_passed": boundaries_passed,
        "order": order, "samples": times.size(), "p95_ms": times[ceili(times.size()*.95)-1],
        "max_ms": times.back(), "transitions": transitions}

func run(d) -> bool:
    if DisplayServer.get_name() == "headless" or not d.output.is_absolute_path() or DirAccess.dir_exists_absolute(d.output):
        push_error("Use a graphics device and a new absolute output path")
        return false
    var manifest_hash := FileAccess.get_sha256(d.manifest)
    var hashes: Array[String] = d.verified_level_hashes()
    if manifest_hash.is_empty() or hashes.is_empty():
        return false
    if DirAccess.make_dir_recursive_absolute(d.output) != OK or not d.arrange(1, 3):
        return false
    var levels: Array = d.config.levels
    if levels[0].min_pixels > MAX_SWITCH_SIDE-PADDING:
        push_error("Quality requires min_pixels <= %d for a padded comparison frame" % (MAX_SWITCH_SIDE-PADDING))
        return false
    var movement: Dictionary = await motion(d)
    var result := {"passed": movement.passed, "camera": movement, "views": [], "switch_pairs": [],
        "gpu": RenderingServer.get_video_adapter_name(), "source_sha256": d.config.source_sha256,
        "manifest_sha256": manifest_hash, "level_sha256": hashes, "frame_size": SIDE,
        "texture_bytes_device": RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_TEXTURE_MEM_USED),
        "min_iou": MIN_IOU, "max_rgb_mae": MAX_MAE, "max_inner_loss": MAX_HOLE, "max_changed": MAX_CHANGED}
    d.canvas.transparent_bg = true
    d.floor_mesh.visible = false
    for view in VIEWS.size():
        d.canvas.size = Vector2i(SIDE, SIDE)
        d.camera.position = d.focus + VIEWS[view].normalized() * d.radius*5
        d.camera.look_at(d.focus, Vector3.UP)
        d.camera.set_orthogonal(d.radius*2.12, d.radius*.01, d.radius*30)
        var ref: PackedByteArray = await capture(d, 0, "view_%s_LOD0.png" % view)
        if ref.is_empty() or not compare(ref,ref).valid:
            push_error("Empty or invalid mask")
            return false
        for i in range(1, levels.size()):
            var sample: PackedByteArray = await capture(d, i, "view_%s_LOD%s.png" % [view,i])
            if sample.size() != ref.size():
                return false
            var metrics := compare(ref, sample)
            var ok: bool = (metrics.valid and metrics.iou >= MIN_IOU[i] and metrics.mae <= MAX_MAE[i]
                and metrics.inner_loss <= MAX_HOLE[i] and metrics.changed_fraction <= MAX_CHANGED[i])
            metrics.merge({"view": view, "lod": i, "passed": ok})
            result.views.append(metrics)
            result.passed = result.passed and ok
        # At each boundary render both levels without moving the camera between frames.
        for i in range(1, levels.size()):
            var size: float = levels[i-1].min_pixels
            var side := maxi(SIDE, ceili(size)+PADDING)
            d.canvas.size = Vector2i(side, side)
            d.camera.set_orthogonal(2*d.radius*side/size, d.radius*.01, d.radius*30)
            var before: PackedByteArray = await capture(d, i-1, "", side)
            var after: PackedByteArray = await capture(d, i, "", side)
            if before.is_empty() or before.size() != after.size():
                return false
            var diff := compare(before, after, side)
            var ok: bool = diff.valid and diff.iou >= .91 and diff.mae <= .09 and diff.changed_fraction <= .12
            diff.merge({"view": view, "from": i-1, "to": i, "diameter": size, "frame_size": side, "passed": ok})
            result.switch_pairs.append(diff)
            result.passed = result.passed and ok
    var file := FileAccess.open(d.output.path_join("quality.json"), FileAccess.WRITE)
    if not file:
        return false
    var written := file.store_string(JSON.stringify(result, "  "))
    file.close()
    print("QUALITY CHECK ", movement.order, "  ", result.passed)
    return written and result.passed
