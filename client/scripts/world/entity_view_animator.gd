class_name EntityViewAnimator
extends RefCounted
## Per-frame animation stepping and audio trigger playback for EntityView.


static func step_animation(
	ev: EntityView,
	delta: float,
	asset_loader: AssetBundleLoader,
	anim_loader: AnimationBundleLoader,
	at_target: bool = true,
	audio_manager: AudioManager = null,
	listener_tile: Vector2i = Vector2i.ZERO,
) -> void:
	if ev._predicted_facing_lock_sec > 0.0:
		ev._predicted_facing_lock_sec = maxf(0.0, ev._predicted_facing_lock_sec - delta)
	if ev._bubble_timer > 0.0:
		ev._bubble_timer -= delta
		if ev._bubble_timer <= 0.0:
			if ev._speech_bubble != null:
				ev._speech_bubble.hide_bubble()
			elif ev._bubble_label != null:
				ev._bubble_label.visible = false
			ev._update_label_offsets(ev._render_age, ev._cached_mounted_id > 0)
		elif ev._bubble_timer < 0.5 and ev._speech_bubble != null:
			ev._speech_bubble.set_fade_alpha(ev._bubble_timer / 0.5)
	if ev._emote_timer > 0.0:
		ev._emote_timer -= delta
		if ev._emote_timer <= 0.0:
			ev.clear_emote()
	if ev._emote_badge != null and ev._emote_badge.visible:
		ev._emote_anim_elapsed += delta
		ev._update_emote_animation(ev._emote_anim_elapsed)
	if ev._action_anim_timer > 0.0:
		ev._action_anim_timer -= delta
		if ev._action_anim_timer <= 0.0:
			ev._action_anim_type = -1
	if ev.carried_by_id > 0:
		ev._is_moving = false
		ev._move_hold_sec = 0.0
	elif ev._is_moving:
		if at_target:
			ev._move_hold_sec -= delta
			if ev._move_hold_sec <= 0.0:
				ev._is_moving = false
				ev._move_hold_sec = 0.0
		else:
			ev._move_hold_sec = maxf(ev._move_hold_sec, 0.1)

	var target_type: int = LayeredAnimator.ANIM_GROUND
	if ev._override_anim_type >= 0:
		target_type = ev._override_anim_type
	elif ev._action_anim_type >= 0:
		target_type = ev._action_anim_type
	elif ev.carried_by_id > 0:
		if anim_loader != null and anim_loader.loaded and anim_loader.has_animation(ev.body_view.object_id, LayeredAnimator.ANIM_HELD, asset_loader):
			target_type = LayeredAnimator.ANIM_HELD
		else:
			target_type = LayeredAnimator.ANIM_GROUND
	elif ev._is_moving:
		target_type = LayeredAnimator.ANIM_MOVING

	var anim_delta: float = delta
	if target_type == LayeredAnimator.ANIM_MOVING:
		anim_delta = delta * clampf(ev._cached_speed_mult, 0.6, 2.2)
	var prev_time: float = ev._anim_time
	ev._anim_time += anim_delta

	if anim_loader == null or not anim_loader.loaded:
		return

	if ev.body_view.object_id != ev._cached_body_oid or target_type != ev._cached_body_type or target_type != ev._last_anim_type:
		ev._cached_body_oid = ev.body_view.object_id
		ev._cached_body_type = target_type
		ev._last_anim_type = target_type
		ev._cached_body_anim = anim_loader.get_animation(ev.body_view.object_id, target_type, asset_loader)
		LayeredAnimator.stop_and_reset(ev.body_view)
		ev._sync_clothing_positions(ev._last_flipped)
		ev._sync_held_position(ev._last_flipped)
		if bool(ev._cached_body_anim.get("force_zero_start", false)):
			prev_time = 0.0
			ev._anim_time = anim_delta

	var entity_tile: Vector2i = Vector2i(roundi(ev._target_tile.x), roundi(ev._target_tile.y))
	if not ev._cached_body_anim.is_empty():
		LayeredAnimator.apply(ev.body_view, ev._cached_body_anim, ev._anim_time)
		ev._sync_clothing_positions(ev._last_flipped)
		ev._sync_held_position(ev._last_flipped)
		if audio_manager != null and is_instance_valid(audio_manager):
			var body_snds: Array[String] = LayeredAnimator.collect_triggered_sounds(
				ev._cached_body_anim, prev_time, ev._anim_time, ev._render_age
			)
			for spec: String in body_snds:
				var _pb: bool = audio_manager.play_sound_spec_at(spec, entity_tile, listener_tile)

	if ev.mount_view != null and ev.mount_view.visible and ev.mount_view.object_id > 0:
		var mount_type: int = LayeredAnimator.ANIM_MOVING if ev._is_moving else LayeredAnimator.ANIM_GROUND
		if ev.mount_view.object_id != ev._cached_mount_oid or mount_type != ev._cached_mount_type:
			ev._cached_mount_oid = ev.mount_view.object_id
			ev._cached_mount_type = mount_type
			ev._cached_mount_anim = anim_loader.get_animation(ev.mount_view.object_id, mount_type, asset_loader)
			LayeredAnimator.stop_and_reset(ev.mount_view)
		if not ev._cached_mount_anim.is_empty():
			LayeredAnimator.apply(ev.mount_view, ev._cached_mount_anim, ev._anim_time)
			if audio_manager != null and is_instance_valid(audio_manager):
				var mount_snds: Array[String] = LayeredAnimator.collect_triggered_sounds(
					ev._cached_mount_anim, prev_time, ev._anim_time, -1.0
				)
				for mspec: String in mount_snds:
					var _pm: bool = audio_manager.play_sound_spec_at(mspec, entity_tile, listener_tile)

	if ev.held_view.visible and ev.held_view.object_id > 0:
		if ev.held_view.object_id != ev._cached_held_oid:
			ev._cached_held_oid = ev.held_view.object_id
			ev._cached_held_anim = anim_loader.get_animation(ev.held_view.object_id, LayeredAnimator.ANIM_HELD, asset_loader)
			LayeredAnimator.stop_and_reset(ev.held_view)
		if not ev._cached_held_anim.is_empty():
			LayeredAnimator.apply(ev.held_view, ev._cached_held_anim, ev._anim_time)
			if audio_manager != null and is_instance_valid(audio_manager):
				var held_snds: Array[String] = LayeredAnimator.collect_triggered_sounds(
					ev._cached_held_anim, prev_time, ev._anim_time, -1.0
				)
				for hspec: String in held_snds:
					var _ph: bool = audio_manager.play_sound_spec_at(hspec, entity_tile, listener_tile)
