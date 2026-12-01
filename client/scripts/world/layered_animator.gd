@tool
class_name LayeredAnimator
extends RefCounted
## Evaluates OneLife CompactAnimationDef (23-float64 tracks) over LayeredObjectView rest poses.
## Matches OneLife/gameSource/animationBank.cpp (rotCenterOffset, rigid-body parent orbit, hardened fade).

const LayeredObjectViewScript = preload("res://scripts/world/layered_object_view.gd")

const ANIM_GROUND: int = 0
const ANIM_HELD: int = 1
const ANIM_MOVING: int = 2
const ANIM_EATING: int = 4
const ANIM_DOING: int = 5
const ANIM_EXTRA: int = 7

const LAYER_SCALE: float = 48.0 / 128.0
const MAX_PARENT_DEPTH: int = 8

# Canonical 23-float64 indices matching onelife_schema.bundles.ANIM_TRACK_FIELD_ORDER
const IDX_OFFSET_X: int = 0
const IDX_OFFSET_Y: int = 1
const IDX_START_PAUSE: int = 2
const IDX_X_OSC: int = 3
const IDX_X_AMP: int = 4
const IDX_X_PHASE: int = 5
const IDX_Y_OSC: int = 6
const IDX_Y_AMP: int = 7
const IDX_Y_PHASE: int = 8
const IDX_ROT_CENTER_X: int = 9
const IDX_ROT_CENTER_Y: int = 10
const IDX_ROT_PER_SEC: int = 11
const IDX_ROT_PHASE: int = 12
const IDX_ROCK_OSC: int = 13
const IDX_ROCK_AMP: int = 14
const IDX_ROCK_PHASE: int = 15
const IDX_DURATION: int = 16
const IDX_PAUSE: int = 17
const IDX_FADE_OSC: int = 18
const IDX_FADE_HARD: int = 19
const IDX_FADE_MIN: int = 20
const IDX_FADE_MAX: int = 21
const IDX_FADE_PHASE: int = 22


static func process_frame_time(frame_time: float, start_pause: float, dur: float, pause: float) -> float:
	if frame_time < start_pause:
		return 0.0
	var t: float = frame_time - start_pause
	if pause > 0.0 and dur > 0.0:
		var block_time: float = dur + pause
		var num_blocks: float = floor(t / block_time)
		var in_block: float = fmod(t, block_time)
		if in_block > dur:
			in_block = dur
		return num_blocks * dur + in_block
	return t


static func get_osc_offset(frame_time: float, offset: float, osc_per_sec: float, amp: float, phase: float) -> float:
	return offset + amp * sin((frame_time * osc_per_sec + phase) * TAU)


static func eval_track(track: Array, elapsed_sec: float) -> Dictionary:
	if track.size() < 23:
		return {"dx": 0.0, "dy": 0.0, "drot": 0.0, "fade": 1.0}
	var ft: float = process_frame_time(
		elapsed_sec,
		float(track[IDX_START_PAUSE]),
		float(track[IDX_DURATION]),
		float(track[IDX_PAUSE]),
	)
	var dx_px: float = get_osc_offset(
		ft, float(track[IDX_OFFSET_X]), float(track[IDX_X_OSC]), float(track[IDX_X_AMP]), float(track[IDX_X_PHASE])
	)
	var dy_px: float = get_osc_offset(
		ft, float(track[IDX_OFFSET_Y]), float(track[IDX_Y_OSC]), float(track[IDX_Y_AMP]), float(track[IDX_Y_PHASE])
	)
	var rock: float = get_osc_offset(
		ft, 0.0, float(track[IDX_ROCK_OSC]), float(track[IDX_ROCK_AMP]), float(track[IDX_ROCK_PHASE])
	)
	var drot: float = (ft * float(track[IDX_ROT_PER_SEC]) + float(track[IDX_ROT_PHASE]) + rock) * TAU

	var rc: Vector2 = Vector2(float(track[IDX_ROT_CENTER_X]), -float(track[IDX_ROT_CENTER_Y])) * LAYER_SCALE
	var pivot_shift: Vector2 = rc - rc.rotated(drot) if rc != Vector2.ZERO else Vector2.ZERO

	var f_osc: float = float(track[IDX_FADE_OSC])
	var f_hard: float = float(track[IDX_FADE_HARD])
	var f_min: float = float(track[IDX_FADE_MIN])
	var f_max: float = float(track[IDX_FADE_MAX])
	var sin_val: float = get_osc_offset(ft, 0.0, f_osc, 1.0, float(track[IDX_FADE_PHASE]) + 0.25)
	var hard_val: float = 0.0
	if f_hard == 1.0:
		hard_val = 1.0 if sin_val > 0.0 else -1.0
	else:
		var abs_sin: float = absf(sin_val)
		if abs_sin != 0.0:
			hard_val = (sin_val / abs_sin) * pow(abs_sin, 1.0 / (f_hard * 10.0 + 1.0))
	var fade: float = clampf((f_max - f_min) * (0.5 * hard_val + 0.5) + f_min, 0.0, 1.0)

	return {
		"dx": dx_px * LAYER_SCALE + pivot_shift.x,
		"dy": -dy_px * LAYER_SCALE + pivot_shift.y,
		"drot": drot,
		"fade": fade,
	}


static func apply(view: LayeredObjectViewScript, anim_def: Dictionary, elapsed_sec: float) -> void:
	if view == null or anim_def.is_empty():
		return
	var tracks_v: Variant = anim_def.get("sprite_tracks", [])
	var tracks: Array = tracks_v if tracks_v is Array else []
	var local_deltas: Dictionary = {}
	for i: int in range(tracks.size()):
		var t_v: Variant = tracks[i]
		if t_v is Array:
			var tr: Array = t_v
			local_deltas[i] = eval_track(tr, elapsed_sec)

	var source_count: int = view.get_source_layer_count()
	var cache: Dictionary = {}
	for i: int in range(source_count):
		var sp: Sprite2D = view.get_layer_sprite_by_source_index(i)
		if sp == null:
			continue
		var rest: Dictionary = view.get_layer_rest_pose(i)
		if rest.is_empty():
			continue
		var wd: Dictionary = _resolve_world_transform(view, i, local_deltas, cache, {})
		var r_mod: Color = rest.get("modulate", Color.WHITE)
		sp.position = wd.get("pos", rest.get("position", Vector2.ZERO))
		sp.rotation = float(wd.get("rot", rest.get("rotation", 0.0)))
		sp.modulate = Color(r_mod.r, r_mod.g, r_mod.b, r_mod.a * float(wd.get("fade", 1.0)))


static func _resolve_world_transform(
	view: LayeredObjectViewScript,
	idx: int,
	local_deltas: Dictionary,
	cache: Dictionary,
	visited: Dictionary,
) -> Dictionary:
	if cache.has(idx):
		return cache[idx]
	var rest: Dictionary = view.get_layer_rest_pose(idx)
	if rest.is_empty() or visited.has(idx) or visited.size() >= MAX_PARENT_DEPTH:
		return {"pos": Vector2.ZERO, "rot": 0.0, "acc_dpos": Vector2.ZERO, "acc_drot": 0.0, "fade": 1.0}

	var next_vis: Dictionary = visited.duplicate()
	next_vis[idx] = true

	var rest_pos: Vector2 = rest.get("position", Vector2.ZERO)
	var rest_rot: float = float(rest.get("rotation", 0.0))
	var ld: Dictionary = local_deltas.get(idx, {"dx": 0.0, "dy": 0.0, "drot": 0.0, "fade": 1.0})
	var local_dpos: Vector2 = Vector2(float(ld.get("dx", 0.0)), float(ld.get("dy", 0.0)))
	var local_drot: float = float(ld.get("drot", 0.0))
	var local_fade: float = float(ld.get("fade", 1.0))

	var parent_idx: int = int(rest.get("parent", -1))
	var world_pos: Vector2 = rest_pos + local_dpos
	var acc_dpos: Vector2 = local_dpos
	var acc_drot: float = local_drot
	var world_fade: float = local_fade

	if parent_idx >= 0 and not next_vis.has(parent_idx):
		var p_rest: Dictionary = view.get_layer_rest_pose(parent_idx)
		if not p_rest.is_empty():
			var pw: Dictionary = _resolve_world_transform(view, parent_idx, local_deltas, cache, next_vis)
			var p_rest_pos: Vector2 = p_rest.get("position", Vector2.ZERO)
			var p_acc_drot: float = float(pw.get("acc_drot", 0.0))
			var p_acc_dpos: Vector2 = pw.get("acc_dpos", Vector2.ZERO)
			var child_offset: Vector2 = (rest_pos + local_dpos) - p_rest_pos
			world_pos = p_rest_pos + child_offset.rotated(p_acc_drot) + p_acc_dpos
			acc_dpos = world_pos - rest_pos
			acc_drot = p_acc_drot + local_drot
			world_fade = float(pw.get("fade", 1.0)) * local_fade

	var res: Dictionary = {
		"pos": world_pos,
		"rot": rest_rot + acc_drot,
		"acc_dpos": acc_dpos,
		"acc_drot": acc_drot,
		"fade": world_fade,
	}
	cache[idx] = res
	return res


static func stop_and_reset(view: LayeredObjectViewScript) -> void:
	if view == null:
		return
	view.reset_to_rest_poses()
