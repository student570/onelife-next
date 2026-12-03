extends SceneTree
## Headless tests for EntityView visual emote badge lifecycle, Chinese labels, animations,
## leader_entity_id visual feedback, and KeybindsModal updated command help.

var _failed: bool = false
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_emote_visual_lifecycle_and_animation()
	_test_emote_alias_and_mad_shake()
	_test_leader_and_follower_badges()
	_test_keybinds_modal_updated_commands()
	_test_predicted_move_and_facing_lock()
	_test_speed_mult_animation_clock()
	_test_overhead_ui_non_overlapping_layout()
	if _failed:
		quit(1)
		return true
	print("EMOTE_AND_LEADER_VISUALS_OK")
	quit(0)
	return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _make_loader() -> AssetBundleLoader:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		19: {
			"id": 19,
			"base_name": "Person",
			"layers": [],
			"tags": {},
		},
	}
	return loader


func _test_emote_visual_lifecycle_and_animation() -> void:
	var loader: AssetBundleLoader = _make_loader()
	var ev: EntityView = EntityView.new()
	ev.entity_id = 10
	root.add_child(ev)

	ev.update_from_delta({"entity_id": 10, "object_id": 19, "age": 20.0, "emote": "happy"}, loader)
	_assert(ev.is_emote_visible(), "emote badge must become visible when emote='happy'")
	_assert(ev.get_active_emote() == "happy", "active emote must be 'happy'")
	_assert(ev.get_emote_display_label() == "开心", "happy emote must show Chinese label '开心'")
	var badge: Node2D = ev.get_emote_badge()
	_assert(badge != null and badge.visible, "visual EmoteBadge node must exist and be visible")

	# Must remain continuously visible well past old 1.5s/1.6s flicker window
	var y_before: float = badge.position.y
	ev.step_animation(0.15, loader, null, true)
	var scale_pop: float = badge.scale.x
	_assert(scale_pop > 1.0, "new emote trigger should play elastic pop-in scale (> 1.0)")
	ev.step_animation(2.0, loader, null, true)
	_assert(ev.is_emote_visible(), "emote must stay visible after 2.15s while server keeps emote active")
	ev.step_animation(4.0, loader, null, true)
	_assert(ev.is_emote_visible(), "emote must stay visible after 6.15s while server keeps emote active")
	var y_after: float = badge.position.y
	_assert(absf(y_after - y_before) > 0.01 or absf(badge.scale.x - 1.0) < 0.05, "happy emote should animate smoothly")

	# Server clearing emote ("") hides badge immediately and restores default state
	ev.update_from_delta({"entity_id": 10, "object_id": 19, "age": 20.0, "emote": ""}, loader)
	_assert(not ev.is_emote_visible(), "emote badge must hide immediately when emote=''")
	_assert(ev.get_active_emote() == "", "active emote must reset to ''")
	_assert(ev.get_emote_display_label() == "", "display label must be empty when hidden")
	_assert(badge.scale == Vector2.ONE, "badge scale must reset to Vector2.ONE on hide")

	ev.queue_free()


func _test_emote_alias_and_mad_shake() -> void:
	var loader: AssetBundleLoader = _make_loader()
	var ev: EntityView = EntityView.new()
	ev.entity_id = 11
	root.add_child(ev)

	ev.update_from_delta({"entity_id": 11, "object_id": 19, "age": 20.0, "emote": "angry"}, loader)
	_assert(ev.is_emote_visible(), "alias 'angry' must display emote badge")
	_assert(ev.get_active_emote() == "mad", "alias 'angry' must normalize to 'mad'")
	_assert(ev.get_emote_display_label() == "生气", "mad emote must display Chinese label '生气'")
	var badge: Node2D = ev.get_emote_badge()
	ev.step_animation(0.05, loader, null, true)
	_assert(absf(badge.position.x) > 0.1, "mad emote should apply horizontal shake offset")

	ev.update_from_delta({"entity_id": 11, "object_id": 19, "age": 20.0, "emote": "love"}, loader)
	_assert(ev.get_active_emote() == "love", "switching emote must update active emote to 'love'")
	_assert(ev.get_emote_display_label() == "喜爱", "love emote must display Chinese label '喜爱'")

	ev.queue_free()


func _test_leader_and_follower_badges() -> void:
	var loader: AssetBundleLoader = _make_loader()
	var ev: EntityView = EntityView.new()
	ev.entity_id = 20
	root.add_child(ev)

	ev.update_from_delta({"entity_id": 20, "object_id": 19, "age": 20.0, "leader_entity_id": 0}, loader)
	_assert(ev.get_leader_entity_id() == 0, "initial leader_entity_id must be 0")
	_assert(not ev.is_leader_badge_visible(), "leader badge must be hidden when no leader")

	# Following another entity
	ev.update_from_delta({"entity_id": 20, "object_id": 19, "age": 20.0, "leader_entity_id": 42}, loader)
	_assert(ev.get_leader_entity_id() == 42, "leader_entity_id must update to 42")
	_assert(ev.is_following_leader(), "is_following_leader() must be true")
	_assert(ev.is_leader_badge_visible(), "follower badge must be visible")
	_assert(ev.get_leader_badge_mode() == "follower", "badge mode must be 'follower'")

	# Unfollow clears badge
	ev.update_from_delta({"entity_id": 20, "object_id": 19, "age": 20.0, "leader_entity_id": 0}, loader)
	_assert(ev.get_leader_entity_id() == 0, "leader_entity_id must clear to 0")
	_assert(not ev.is_leader_badge_visible(), "follower badge must hide after unfollow")

	# Acting as leader displays crown badge
	ev.set_is_leader(true)
	_assert(ev.is_leader_badge_visible(), "leader crown badge must be visible when is_leader=true")
	_assert(ev.get_leader_badge_mode() == "leader", "badge mode must be 'leader'")
	ev.set_is_leader(false)
	_assert(not ev.is_leader_badge_visible(), "leader crown badge must hide when is_leader=false")

	ev.queue_free()


func _test_keybinds_modal_updated_commands() -> void:
	var joined: String = ""
	for group: Dictionary in KeybindsModal.SHORTCUT_GROUPS:
		var items_v: Variant = group.get("items", [])
		if items_v is Array:
			var items: Array = items_v
			for pair_v: Variant in items:
				if pair_v is Array:
					var pair: Array = pair_v
					for part_v: Variant in pair:
						joined += " " + str(part_v)
	for cmd: String in ["/angry", "/home", "/order", "/curse", "/forgive"]:
		_assert(joined.contains(cmd), "KeybindsModal must document command " + cmd)


func _test_predicted_move_and_facing_lock() -> void:
	var loader: AssetBundleLoader = _make_loader()
	var ev: EntityView = EntityView.new()
	ev.entity_id = 30
	root.add_child(ev)

	ev.update_from_delta({"entity_id": 30, "object_id": 19, "age": 20.0, "x": 5, "y": 5, "facing": 1}, loader)
	_assert(not ev._last_flipped, "initial facing=1 must not be flipped")

	# Predicted move left immediately starts moving, flips facing, and locks against stale facing=1
	ev.notify_predicted_move(-1, 0.25)
	_assert(ev._is_moving, "notify_predicted_move must immediately set _is_moving=true")
	_assert(ev._last_flipped, "notify_predicted_move(dx=-1) must immediately flip facing")
	_assert(ev._predicted_facing_lock_sec > 0.0, "notify_predicted_move(dx!=0) must arm facing lock")

	# Stale authoritative delta with old facing=1 must not overwrite predicted facing
	ev.update_from_delta({"entity_id": 30, "object_id": 19, "age": 20.0, "x": 5, "y": 5, "facing": 1}, loader)
	_assert(ev._last_flipped, "stale authoritative delta must not overwrite locked predicted facing")

	# Confirming authoritative delta with matching facing=-1 releases lock without extending hold
	var hold_before: float = ev._move_hold_sec
	ev.update_from_delta({"entity_id": 30, "object_id": 19, "age": 20.0, "x": 4, "y": 5, "facing": -1}, loader)
	_assert(ev._predicted_facing_lock_sec == 0.0, "matching authoritative facing must release facing lock")
	_assert(ev._move_hold_sec <= hold_before + 0.001, "confirming predicted step must not artificially extend _move_hold_sec")

	# Stepping at authoritative target drains _move_hold_sec cleanly to stop moving
	ev.step_animation(0.5, loader, null, true)
	_assert(not ev._is_moving, "entity must stop moving once _move_hold_sec expires at target")

	ev.queue_free()


func _test_speed_mult_animation_clock() -> void:
	var loader: AssetBundleLoader = _make_loader()
	var ev: EntityView = EntityView.new()
	ev.entity_id = 31
	root.add_child(ev)

	# Mounted/fast speed_mult=2.0 advances moving animation clock at 2.0x
	ev.update_from_delta({"entity_id": 31, "object_id": 19, "age": 20.0, "x": 0, "y": 0, "speed_mult": 2.0}, loader)
	ev.notify_predicted_move(1, 0.25)
	var t0: float = ev._anim_time
	ev.step_animation(0.1, loader, null, false)
	_assert(absf((ev._anim_time - t0) - 0.2) < 0.001, "ANIM_MOVING with speed_mult=2.0 must advance _anim_time at 2.0x")

	# Slow speed_mult=0.4 clamps to 0.6x
	ev.update_from_delta({"entity_id": 31, "object_id": 19, "age": 20.0, "x": 1, "y": 0, "speed_mult": 0.4}, loader)
	ev.notify_predicted_move(1, 0.25)
	var t1: float = ev._anim_time
	ev.step_animation(0.1, loader, null, false)
	_assert(absf((ev._anim_time - t1) - 0.06) < 0.001, "ANIM_MOVING with speed_mult=0.4 must clamp to 0.6x")

	# DOING / EATING action animations remain at 1.0x even when speed_mult=2.0
	ev.update_from_delta({"entity_id": 31, "object_id": 19, "age": 20.0, "x": 2, "y": 0, "speed_mult": 2.0}, loader)
	ev.trigger_action_anim(LayeredAnimator.ANIM_DOING, 0.5)
	var t2: float = ev._anim_time
	ev.step_animation(0.1, loader, null, false)
	_assert(absf((ev._anim_time - t2) - 0.1) < 0.001, "ANIM_DOING must keep 1.0x animation clock")

	ev.queue_free()


func _test_overhead_ui_non_overlapping_layout() -> void:
	var loader: AssetBundleLoader = _make_loader()
	var ev: EntityView = EntityView.new()
	ev.entity_id = 32
	root.add_child(ev)

	ev.update_from_delta({"entity_id": 32, "object_id": 19, "age": 20.0, "name": "ALICE"}, loader)
	ev.set_is_leader(true)
	ev.show_chat_bubble("全员集合烤派", false, 2.0)
	ev.show_emote("happy", 0.0)

	var name_y: float = ev._name_label.position.y
	var leader_y: float = ev._leader_badge.position.y
	var bubble_top_y: float = ev._bubble_label.position.y
	var bubble_h: float = maxf(ev._bubble_label.size.y, maxf(ev._bubble_label.get_combined_minimum_size().y, 22.0))
	var bubble_bottom_y: float = bubble_top_y + bubble_h
	var emote_y_all: float = ev._emote_base_pos.y

	_assert(leader_y < name_y, "leader badge must sit above name label")
	_assert(bubble_bottom_y <= leader_y - 20.0, "chat bubble must sit above leader badge without overlap")
	_assert(emote_y_all < bubble_top_y, "emote badge must sit above chat bubble without overlap")

	# After chat bubble expires, emote badge automatically drops down cleanly
	ev.step_animation(2.5, loader, null, true)
	_assert(not ev.is_chat_bubble_visible(), "chat bubble must hide after duration")
	var emote_y_no_bubble: float = ev._emote_base_pos.y
	_assert(emote_y_no_bubble > emote_y_all + 20.0, "emote badge must reflow downward after chat bubble hides")

	# After leader badge hides, emote badge drops down further
	ev.set_is_leader(false)
	var emote_y_bare: float = ev._emote_base_pos.y
	_assert(emote_y_bare > emote_y_no_bubble + 20.0, "emote badge must reflow downward after leader badge hides")

	ev.queue_free()
