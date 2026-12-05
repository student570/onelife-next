class_name EntityView
extends Node2D
## Encapsulates an entity's Mount, Body, Held item, 6 clothing slot overlays, and cached LayeredAnimator state.

const SLOT_DRAW_ORDER: Array[String] = ["s2", "p", "b", "t", "s", "h"]
const CLOTHING_SLOT_CODES: Array[String] = ["h", "t", "b", "s", "s2", "p"]
const LAYER_SCALE: float = 48.0 / 128.0
const BASE_STEP_INTERVAL_SEC: float = 0.25
const DEFAULT_HELD_OFFSET: Vector2 = Vector2(10.0, -26.0)
const DEFAULT_MOUNT_OFFSET_Y: float = -20.0
const EMOTE_ALIASES: Dictionary = EntityViewBadges.EMOTE_ALIASES
const EMOTE_VISUALS: Dictionary = EntityViewBadges.EMOTE_VISUALS

var entity_id: int = 0
var carried_by_id: int = 0
var leader_entity_id: int = 0
var mount_view: LayeredObjectView = null
var body_view: LayeredObjectView = null
var held_view: LayeredObjectView = null
var clothing_views: Dictionary = {}

var _target_tile: Vector2 = Vector2.ZERO
var _has_target: bool = false
var _is_moving: bool = false
var _move_hold_sec: float = 0.0
var _predicted_facing_lock_sec: float = 0.0
var _cached_speed_mult: float = 1.0
var _anim_time: float = 0.0
var _override_anim_type: int = -1
var _action_anim_type: int = -1
var _action_anim_timer: float = 0.0
var _last_anim_type: int = -1
var _last_flipped: bool = false
var _last_emote: String = ""
var _emote_anim_elapsed: float = 0.0
var _emote_base_pos: Vector2 = Vector2(0.0, -154.0)
var _is_leader: bool = false
var _has_cached_leader: bool = false
var _render_age: float = 20.0
var _age_scale: float = 1.0
var _mount_offset_y: float = 0.0
var _held_offset: Vector2 = Vector2.ZERO
var _has_held_offset: bool = false
var _held_in_hand: bool = false

var _has_cached_name: bool = false
var _cached_name: String = ""
var _cached_cursed: bool = false
var _has_cached_bleeding: bool = false
var _cached_bleeding: bool = false
var _has_cached_fever: bool = false
var _cached_fever: bool = false
var _cached_mounted_id: int = -1
var _cached_mounted_flipped: bool = false
var _cached_held_id: int = -1
var _cached_held_flipped: bool = false
var _cached_clothing_ids: Array[int] = []
var _cached_clothing_flipped: bool = false
var _has_cached_clothing: bool = false
var _clothing_contained_cache: Dictionary = {}

var _anchor_oid: int = -1
var _anchor_gen: int = -1
var _anchor_indices: Dictionary = {}
var _slot_offsets: Dictionary = {}

var _cached_body_oid: int = -1
var _cached_body_type: int = -1
var _cached_body_anim: Dictionary = {}
var _cached_held_oid: int = -1
var _cached_held_anim: Dictionary = {}
var _held_contained_oid: int = 0
var _held_contained_cache: Array[int] = []
var _held_contained_sub_cache: Array = []
var _mount_contained_oid: int = 0
var _mount_contained_cache: Array[int] = []
var _mount_contained_sub_cache: Array = []
var _cached_mount_oid: int = -1
var _cached_mount_type: int = -1
var _cached_mount_anim: Dictionary = {}

var _name_label: Label = null
var _speech_bubble: SpeechBubbleView = null
var _bubble_label: Label = null
var _bubble_timer: float = 0.0
var _emote_badge: EntityViewBadges.EmoteBadgeView = null
var _emote_label: Label = null
var _emote_timer: float = 0.0
var _leader_badge: EntityViewBadges.LeaderBadgeView = null


func _init() -> void:
	EntityViewSync.setup_nodes(self)


func _make_slot_view(node_name: String) -> LayeredObjectView:
	var v: LayeredObjectView = LayeredObjectView.new()
	v.name = node_name
	v.visible = false
	v.set_inherit_parent_flip(true)
	if body_view != null:
		body_view.add_child(v)
	else:
		add_child(v)
	return v


func notify_predicted_move(dx: int, step_interval: float) -> void:
	EntityViewSync.notify_predicted_move(self, dx, step_interval)


func update_from_delta(ed: Dictionary, asset_loader: AssetBundleLoader) -> void:
	EntityViewSync.update_from_delta(self, ed, asset_loader)


func _compute_mount_offset_y(mount_oid: int, asset_loader: AssetBundleLoader) -> float:
	return EntityViewEquipment.compute_mount_offset_y(mount_oid, asset_loader)


static func compute_age_scale(render_age: float) -> float:
	if render_age < 0.0 or render_age >= 14.0:
		return 1.0
	return lerpf(0.55, 1.0, clampf(render_age / 14.0, 0.0, 1.0))


func _apply_body_status_modulate() -> void:
	if _cached_bleeding and _cached_fever:
		body_view.modulate = Color(1.0, 0.48, 0.42, 1.0)
	elif _cached_bleeding:
		body_view.modulate = Color(1.0, 0.55, 0.55, 1.0)
	elif _cached_fever:
		body_view.modulate = Color(1.0, 0.72, 0.62, 1.0)
	else:
		body_view.modulate = Color(1.0, 1.0, 1.0, 1.0)


func is_fever_active() -> bool:
	return _cached_fever


func get_carry_anchor_local() -> Vector2:
	var hand_key: String = "hand_front" if _anchor_indices.has("hand_front") else ("hand_back" if _anchor_indices.has("hand_back") else "")
	if hand_key != "":
		var pose: Dictionary = _get_anchor_pose(int(_anchor_indices[hand_key]))
		var apos: Vector2 = pose.get("position", Vector2.ZERO)
		return body_view.position + Vector2(-apos.x if _last_flipped else apos.x, apos.y) * _age_scale
	return body_view.position + Vector2(-10.0 if _last_flipped else 10.0, -14.0) * _age_scale


func sync_carried_pose(carrier: EntityView) -> void:
	EntityViewSync.sync_carried_pose(self, carrier)


func _get_anchor_pose(a_idx: int) -> Dictionary:
	return EntityViewEquipment.get_anchor_pose(body_view, a_idx)


func _sync_held_position(flipped: bool) -> void:
	EntityViewEquipment.sync_held_position(self, flipped)


func _apply_clothing_diff(raw_ids: Variant, asset_loader: AssetBundleLoader, flipped: bool) -> void:
	EntityViewSync.apply_clothing_diff(self, raw_ids, asset_loader, flipped)


func _update_held_contained(held_id: int, raw_cont: Variant, asset_loader: AssetBundleLoader, raw_sub: Variant = []) -> void:
	var res: Dictionary = EntityViewEquipment.normalize_contained(held_id, raw_cont, raw_sub, asset_loader)
	var norm: Array[int] = res["norm"]
	var norm_sub: Array = res["norm_sub"]
	if EntityViewEquipment.contained_equals(held_id, _held_contained_oid, norm, _held_contained_cache, norm_sub, _held_contained_sub_cache):
		return
	_held_contained_oid = held_id
	_held_contained_cache = norm
	_held_contained_sub_cache = norm_sub
	held_view.set_contained_items(norm, asset_loader, "HeldContained", norm_sub)


func _update_mount_contained(mount_id: int, raw_cont: Variant, asset_loader: AssetBundleLoader, raw_sub: Variant = []) -> void:
	var res: Dictionary = EntityViewEquipment.normalize_contained(mount_id, raw_cont, raw_sub, asset_loader)
	var norm: Array[int] = res["norm"]
	var norm_sub: Array = res["norm_sub"]
	if EntityViewEquipment.contained_equals(mount_id, _mount_contained_oid, norm, _mount_contained_cache, norm_sub, _mount_contained_sub_cache):
		return
	_mount_contained_oid = mount_id
	_mount_contained_cache = norm
	_mount_contained_sub_cache = norm_sub
	mount_view.set_contained_items(norm, asset_loader, "MountContained", norm_sub)


func _update_label_offsets(render_age: float = -1.0, is_mounted: bool = false) -> void:
	EntityViewBadges.update_label_offsets(self, render_age, is_mounted)
	if _speech_bubble != null:
		_speech_bubble.sync_card_layout()


func _rebuild_body_anchors(oid: int, asset_loader: AssetBundleLoader) -> void:
	_anchor_oid = oid
	_anchor_gen = body_view.rebuild_generation
	EntityViewEquipment.rebuild_body_anchors(body_view, oid, asset_loader, _anchor_indices)
	EntityViewEquipment.sync_overlay_order(self)


func _apply_clothing(ids: Array[int], asset_loader: AssetBundleLoader, flipped: bool) -> void:
	EntityViewEquipment.apply_clothing(ids, asset_loader, flipped, clothing_views, _slot_offsets)


func _sync_clothing_positions(flipped: bool) -> void:
	EntityViewEquipment.sync_clothing_positions(self, flipped)


func set_anim_override(anim_type: int) -> void:
	_override_anim_type = anim_type


func trigger_action_anim(anim_type: int, duration_sec: float = 0.45) -> void:
	_action_anim_type = anim_type
	_action_anim_timer = maxf(0.1, duration_sec)


func show_chat_bubble(text: String, is_curse: bool = false, duration_sec: float = -1.0) -> void:
	if _bubble_label == null:
		return
	var eff_dur: float = duration_sec if duration_sec > 0.0 else SpeechBubbleView.compute_duration(text)
	if _speech_bubble != null:
		_speech_bubble.set_content(text, is_curse)
	else:
		_bubble_label.text = text.substr(0, 48) + "..." if text.length() > 48 else text
		_bubble_label.add_theme_color_override("font_color", Color(0.92, 0.32, 0.28, 1.0) if is_curse else Color(1.0, 0.94, 0.72, 1.0))
		_bubble_label.visible = true
	_bubble_timer = eff_dur
	_update_label_offsets(_render_age, _cached_mounted_id > 0)


static func _normalize_emote_key(raw_emote: String) -> String:
	return EntityViewBadges.normalize_emote_key(raw_emote)


func show_emote(emote_text: String, duration_sec: float = 0.0) -> void:
	var norm_key: String = _normalize_emote_key(emote_text)
	if norm_key == "" or _emote_badge == null:
		clear_emote()
		return
	var meta: Dictionary = EMOTE_VISUALS.get(norm_key, {
		"label": norm_key, "bg": Color(0.95, 0.80, 0.30, 0.95), "border": Color(1.0, 0.94, 0.68, 1.0),
		"text": Color(0.20, 0.12, 0.02, 1.0), "accent": Color(0.24, 0.14, 0.02, 1.0), "motion": "float",
	})
	_last_emote = norm_key
	_emote_anim_elapsed = 0.0
	_emote_timer = maxf(0.0, duration_sec)
	_emote_badge.apply_emote(norm_key, meta)
	_emote_badge.visible = true
	_update_label_offsets(_render_age, _cached_mounted_id > 0)
	_update_emote_animation(0.0)


func clear_emote() -> void:
	_last_emote = ""
	_emote_timer = 0.0
	_emote_anim_elapsed = 0.0
	if _emote_badge != null:
		_emote_badge.visible = false
		_emote_badge.scale = Vector2.ONE
		_emote_badge.position = _emote_base_pos


func _update_emote_animation(elapsed: float) -> void:
	EntityViewBadges.update_emote_animation(_emote_badge, _last_emote, _emote_base_pos, elapsed)


func _refresh_leader_badge() -> void:
	if _leader_badge == null:
		return
	if _is_leader or (leader_entity_id > 0 and entity_id > 0 and leader_entity_id == entity_id):
		_leader_badge.apply_state("leader", entity_id)
	elif leader_entity_id > 0:
		_leader_badge.apply_state("follower", leader_entity_id)
	else:
		_leader_badge.apply_state("", 0)


func set_is_leader(active: bool) -> void:
	_has_cached_leader = true
	_is_leader = active
	_refresh_leader_badge()
	_update_label_offsets(_render_age, _cached_mounted_id > 0)


func get_leader_entity_id() -> int:
	return leader_entity_id


func is_following_leader() -> bool:
	return leader_entity_id > 0 and (entity_id <= 0 or leader_entity_id != entity_id)


func is_leader_badge_visible() -> bool:
	return _leader_badge != null and _leader_badge.visible


func get_leader_badge_mode() -> String:
	return _leader_badge.mode if (_leader_badge != null and _leader_badge.visible) else ""


func get_active_emote() -> String:
	return _last_emote


func get_emote_display_label() -> String:
	return _emote_label.text if (_emote_label != null and is_emote_visible()) else ""


func get_emote_badge() -> Node2D:
	return _emote_badge


func is_chat_bubble_visible() -> bool:
	return _bubble_label != null and _bubble_label.visible


func is_emote_visible() -> bool:
	return _emote_badge != null and _emote_badge.visible


func is_bubble_visible() -> bool:
	return is_chat_bubble_visible() or is_emote_visible()


func step_animation(
	delta: float,
	asset_loader: AssetBundleLoader,
	anim_loader: AnimationBundleLoader,
	at_target: bool = true,
	audio_manager: AudioManager = null,
	listener_tile: Vector2i = Vector2i.ZERO,
) -> void:
	EntityViewAnimator.step_animation(self, delta, asset_loader, anim_loader, at_target, audio_manager, listener_tile)
