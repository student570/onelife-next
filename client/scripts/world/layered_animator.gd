@tool
class_name LayeredAnimator
extends RefCounted
## Evaluates OneLife CompactAnimationDef (23-float64 tracks) over LayeredObjectView rest poses.
## Matches OneLife/gameSource/animationBank.cpp (rotCenterOffset, rigid-body parent orbit, hardened fade,
## slot_tracks following, and frame-triggered animation sounds).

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

# Reusable per-frame evaluation buffers to avoid temporary Dictionary churn.
static var _buf_cap: int = 0
static var _local_dx: PackedFloat64Array = PackedFloat64Array()
static var _local_dy: PackedFloat64Array = PackedFloat64Array()
static var _local_drot: PackedFloat64Array = PackedFloat64Array()
static var _local_fade: PackedFloat64Array = PackedFloat64Array()
static var _resolved_flag: PackedByteArray = PackedByteArray()
static var _world_pos: PackedVector2Array = PackedVector2Array()
static var _world_rot: PackedFloat64Array = PackedFloat64Array()
static var _acc_dpos: PackedVector2Array = PackedVector2Array()
static var _acc_drot: PackedFloat64Array = PackedFloat64Array()
static var _world_fade: PackedFloat64Array = PackedFloat64Array()


static func _ensure_buffers(count: int) -> void:
	if count > _buf_cap:
		_buf_cap = maxi(count, 32)
		var _r0: int = _local_dx.resize(_buf_cap)
		var _r1: int = _local_dy.resize(_buf_cap)
		var _r2: int = _local_drot.resize(_buf_cap)
		var _r3: int = _local_fade.resize(_buf_cap)
		var _r4: int = _resolved_flag.resize(_buf_cap)
		var _r5: int = _world_pos.resize(_buf_cap)
		var _r6: int = _world_rot.resize(_buf_cap)
		var _r7: int = _acc_dpos.resize(_buf_cap)
		var _r8: int = _acc_drot.resize(_buf_cap)
		var _r9: int = _world_fade.resize(_buf_cap)
	for i: int in range(count):
		_local_dx[i] = 0.0
		_local_dy[i] = 0.0
		_local_drot[i] = 0.0
		_local_fade[i] = 1.0
		_resolved_flag[i] = 0


static func process_frame_time(frame_time: float, start_pause: float, dur: float, pause: float) -> float:
	if is_nan(frame_time) or is_inf(frame_time):
		return 0.0
	var sp: float = maxf(0.0, start_pause)
	if frame_time < sp:
		return 0.0
	var t: float = frame_time - sp
	if pause > 0.0 and dur > 0.0:
		var block_time: float = dur + pause
		if block_time > 0.000001:
			var num_blocks: float = floor(t / block_time)
			var in_block: float = fposmod(t, block_time)
			if in_block > dur:
				in_block = dur
			return num_blocks * dur + in_block
	return t


static func get_osc_offset(frame_time: float, offset: float, osc_per_sec: float, amp: float, phase: float) -> float:
	if amp == 0.0:
		return offset
	var cyc: float = fposmod(frame_time * osc_per_sec + phase, 1.0)
	return offset + amp * sin(cyc * TAU)


static func eval_track(track: Array, elapsed_sec: float, h_flip: bool = false) -> Dictionary:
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
	var rot_turns: float = fposmod(ft * float(track[IDX_ROT_PER_SEC]) + float(track[IDX_ROT_PHASE]), 1.0) + rock
	var drot: float = rot_turns * TAU

	var rcx: float = float(track[IDX_ROT_CENTER_X])
	if h_flip:
		rcx = -rcx
	var rc: Vector2 = Vector2(rcx, -float(track[IDX_ROT_CENTER_Y])) * LAYER_SCALE
	var pivot_shift: Vector2 = rc - rc.rotated(drot) if rc != Vector2.ZERO else Vector2.ZERO

	var f_osc: float = float(track[IDX_FADE_OSC])
	var f_hard: float = clampf(float(track[IDX_FADE_HARD]), 0.0, 1.0)
	var f_min: float = float(track[IDX_FADE_MIN])
	var f_max: float = float(track[IDX_FADE_MAX])
	var sin_val: float = get_osc_offset(ft, 0.0, f_osc, 1.0, float(track[IDX_FADE_PHASE]) + 0.25)
	var hard_val: float = 0.0
	if f_hard >= 1.0:
		hard_val = 1.0 if sin_val > 0.0 else -1.0
	else:
		var abs_sin: float = absf(sin_val)
		if abs_sin > 0.0:
			hard_val = (sin_val / abs_sin) * pow(abs_sin, 1.0 / (f_hard * 10.0 + 1.0))
	var fade: float = clampf((f_max - f_min) * (0.5 * hard_val + 0.5) + f_min, 0.0, 1.0)

	return {
		"dx": dx_px * LAYER_SCALE + pivot_shift.x,
		"dy": -dy_px * LAYER_SCALE + pivot_shift.y,
		"drot": drot,
		"fade": fade,
	}


static func _eval_track_into(idx: int, track: Array, elapsed_sec: float, h_flip: bool) -> void:
	if track.size() < 23:
		return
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
	var rot_turns: float = fposmod(ft * float(track[IDX_ROT_PER_SEC]) + float(track[IDX_ROT_PHASE]), 1.0) + rock
	var drot: float = rot_turns * TAU

	var rcx: float = float(track[IDX_ROT_CENTER_X])
	if h_flip:
		rcx = -rcx
	var rc: Vector2 = Vector2(rcx, -float(track[IDX_ROT_CENTER_Y])) * LAYER_SCALE
	var pivot_shift: Vector2 = rc - rc.rotated(drot) if rc != Vector2.ZERO else Vector2.ZERO

	var f_osc: float = float(track[IDX_FADE_OSC])
	var f_hard: float = clampf(float(track[IDX_FADE_HARD]), 0.0, 1.0)
	var f_min: float = float(track[IDX_FADE_MIN])
	var f_max: float = float(track[IDX_FADE_MAX])
	var sin_val: float = get_osc_offset(ft, 0.0, f_osc, 1.0, float(track[IDX_FADE_PHASE]) + 0.25)
	var hard_val: float = 0.0
	if f_hard >= 1.0:
		hard_val = 1.0 if sin_val > 0.0 else -1.0
	else:
		var abs_sin: float = absf(sin_val)
		if abs_sin > 0.0:
			hard_val = (sin_val / abs_sin) * pow(abs_sin, 1.0 / (f_hard * 10.0 + 1.0))
	var fade: float = clampf((f_max - f_min) * (0.5 * hard_val + 0.5) + f_min, 0.0, 1.0)

	_local_dx[idx] = dx_px * LAYER_SCALE + pivot_shift.x
	_local_dy[idx] = -dy_px * LAYER_SCALE + pivot_shift.y
	_local_drot[idx] = drot
	_local_fade[idx] = fade


static func apply(view: LayeredObjectView, anim_def: Dictionary, elapsed_sec: float) -> void:
	if view == null or anim_def.is_empty():
		return
	var source_count: int = view.get_source_layer_count()
	if source_count > 0:
		_ensure_buffers(source_count)

		var tracks_v: Variant = anim_def.get("sprite_tracks", [])
		var tracks: Array = tracks_v if tracks_v is Array else []
		var track_limit: int = mini(tracks.size(), source_count)
		for i: int in range(track_limit):
			var t_v: Variant = tracks[i]
			if t_v is Array:
				var tr: Array = t_v
				var rest_i: Dictionary = view.get_layer_rest_pose(i)
				var h_flip_i: bool = bool(rest_i.get("h_flip", false))
				_eval_track_into(i, tr, elapsed_sec, h_flip_i)

		# Compute and cache live poses for ALL source layers (including hidden bones) so clothing/hand/slot anchors can read them.
		for i: int in range(source_count):
			var rest: Dictionary = view.get_layer_rest_pose(i)
			if rest.is_empty():
				continue
			_resolve_world_transform(view, i, source_count, 0)
			var wpos: Vector2 = _world_pos[i]
			var wrot: float = _world_rot[i]
			var wfade: float = _world_fade[i]
			view.set_layer_live_pose(i, wpos, wrot, wfade)

			var sp: Sprite2D = view.get_layer_sprite_by_source_index(i)
			if sp == null or not is_instance_valid(sp):
				continue
			var r_mod: Color = rest.get("modulate", Color.WHITE)
			sp.position = wpos
			sp.rotation = wrot
			sp.modulate = Color(r_mod.r, r_mod.g, r_mod.b, r_mod.a * wfade)

	# Apply slot_tracks and parent-layer rigid-body orbit to contained slot views.
	var slot_count: int = view.get_slot_count()
	if slot_count > 0:
		var slot_tracks_v: Variant = anim_def.get("slot_tracks", [])
		var slot_tracks: Array = slot_tracks_v if slot_tracks_v is Array else []
		for si: int in range(slot_count):
			var sv: Node2D = view.get_slot_view(si)
			if sv == null or not is_instance_valid(sv):
				continue
			var srest: Dictionary = view.get_slot_rest_pose(si)
			if srest.is_empty():
				continue
			var rest_pos: Vector2 = srest.get("position", Vector2.ZERO)
			var rest_rot: float = float(srest.get("rotation", 0.0))
			var local_dpos: Vector2 = Vector2.ZERO
			var local_drot: float = 0.0
			var local_fade: float = 1.0
			var track_idx: int = int(srest.get("slot_index", si))
			if track_idx >= 0 and track_idx < slot_tracks.size() and slot_tracks[track_idx] is Array:
				var strack: Array = slot_tracks[track_idx]
				var seval: Dictionary = eval_track(strack, elapsed_sec, false)
				local_dpos = Vector2(float(seval["dx"]), float(seval["dy"]))
				local_drot = float(seval["drot"])
				local_fade = float(seval["fade"])
			var world_pos: Vector2 = rest_pos + local_dpos
			var world_rot: float = rest_rot + local_drot
			var world_fade: float = local_fade
			var parent_layer: int = int(srest.get("parent_layer", -1))
			if parent_layer >= 0 and parent_layer < source_count and _resolved_flag[parent_layer] == 1:
				var p_rest: Dictionary = view.get_layer_rest_pose(parent_layer)
				if not p_rest.is_empty():
					var p_rest_pos: Vector2 = p_rest.get("position", Vector2.ZERO)
					var p_acc_drot: float = _acc_drot[parent_layer]
					var p_acc_dpos: Vector2 = _acc_dpos[parent_layer]
					var child_offset: Vector2 = (rest_pos + local_dpos) - p_rest_pos
					world_pos = p_rest_pos + child_offset.rotated(p_acc_drot) + p_acc_dpos
					world_rot = rest_rot + p_acc_drot + local_drot
					world_fade = _world_fade[parent_layer] * local_fade
			sv.position = world_pos
			sv.rotation = world_rot
			sv.modulate = Color(1.0, 1.0, 1.0, clampf(world_fade, 0.0, 1.0))


static func collect_triggered_sounds(
	anim_def: Dictionary,
	prev_sec: float,
	curr_sec: float,
	render_age: float = -1.0,
) -> Array[String]:
	var triggered: Array[String] = []
	if anim_def.is_empty() or curr_sec <= prev_sec:
		return triggered
	var sounds_v: Variant = anim_def.get("sounds", [])
	if not (sounds_v is Array):
		return triggered
	var sounds: Array = sounds_v
	for s_v: Variant in sounds:
		if not (s_v is Dictionary):
			continue
		var snd: Dictionary = s_v
		var spec: String = str(snd.get("sound_spec", "")).strip_edges()
		if spec == "":
			continue
		if render_age >= 0.0:
			var a_start: float = float(snd.get("age_start", -1.0))
			var a_end: float = float(snd.get("age_end", -1.0))
			if a_start >= 0.0 and render_age < a_start:
				continue
			if a_end >= 0.0 and a_end < 60.0 and render_age >= a_end:
				continue
		var rps: float = float(snd.get("repeat_per_sec", 0.0))
		var phase: float = float(snd.get("repeat_phase", 0.0))
		if rps <= 0.0:
			var fire_at: float = maxf(0.0, phase)
			if prev_sec <= fire_at and curr_sec > fire_at:
				triggered.append(spec)
		else:
			var prev_cycle: int = int(floor(prev_sec * rps + phase))
			var curr_cycle: int = int(floor(curr_sec * rps + phase))
			if curr_cycle > prev_cycle:
				triggered.append(spec)
	return triggered


static func _resolve_world_transform(
	view: LayeredObjectView,
	idx: int,
	source_count: int,
	depth: int,
) -> void:
	if idx < 0 or idx >= source_count:
		return
	if _resolved_flag[idx] != 0:
		return
	var rest: Dictionary = view.get_layer_rest_pose(idx)
	if rest.is_empty():
		_world_pos[idx] = Vector2.ZERO
		_world_rot[idx] = 0.0
		_acc_dpos[idx] = Vector2.ZERO
		_acc_drot[idx] = 0.0
		_world_fade[idx] = 1.0
		_resolved_flag[idx] = 1
		return

	# 3-state DFS coloring (0=unvisited, 2=visiting, 1=resolved) handles cycles for any idx (including >= 63).
	_resolved_flag[idx] = 2
	var rest_pos: Vector2 = rest.get("position", Vector2.ZERO)
	var rest_rot: float = float(rest.get("rotation", 0.0))
	var local_dpos: Vector2 = Vector2(_local_dx[idx], _local_dy[idx])
	var local_drot: float = _local_drot[idx]
	var local_fade: float = _local_fade[idx]

	var world_pos: Vector2 = rest_pos + local_dpos
	var acc_dpos: Vector2 = local_dpos
	var acc_drot: float = local_drot
	var world_fade: float = local_fade

	var parent_idx: int = int(rest.get("parent", -1))
	if parent_idx >= 0 and parent_idx < source_count and _resolved_flag[parent_idx] != 2 and depth < MAX_PARENT_DEPTH:
		var p_rest: Dictionary = view.get_layer_rest_pose(parent_idx)
		if not p_rest.is_empty():
			_resolve_world_transform(view, parent_idx, source_count, depth + 1)
			if _resolved_flag[parent_idx] == 1:
				var p_rest_pos: Vector2 = p_rest.get("position", Vector2.ZERO)
				var p_acc_drot: float = _acc_drot[parent_idx]
				var p_acc_dpos: Vector2 = _acc_dpos[parent_idx]
				var child_offset: Vector2 = (rest_pos + local_dpos) - p_rest_pos
				world_pos = p_rest_pos + child_offset.rotated(p_acc_drot) + p_acc_dpos
				acc_dpos = world_pos - rest_pos
				acc_drot = p_acc_drot + local_drot
				world_fade = _world_fade[parent_idx] * local_fade

	_world_pos[idx] = world_pos
	_world_rot[idx] = rest_rot + acc_drot
	_acc_dpos[idx] = acc_dpos
	_acc_drot[idx] = acc_drot
	_world_fade[idx] = world_fade
	_resolved_flag[idx] = 1


static func stop_and_reset(view: LayeredObjectView) -> void:
	if view == null:
		return
	view.reset_to_rest_poses()
