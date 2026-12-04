class_name MainEquipmentActions
extends RefCounted
## Equipment bar click handlers and mounted-container helpers for OneLifeMain.


static func can_put_held_into_mount(
	main: OneLifeMain, ed: Dictionary, held_id: int, hdef: Dictionary
) -> bool:
	if held_id <= 0 or hdef.is_empty() or main.asset_loader == null:
		return false
	var mounted_id: int = HudStatsBinder.safe_int(ed, "mounted_object_id", 0)
	if mounted_id <= 0:
		return false
	var mdef: Dictionary = main.asset_loader.resolve_object(mounted_id)
	var m_slots: int = HudStatsBinder.safe_int(mdef, "num_slots", 0)
	if m_slots <= 0:
		return false
	var raw_mcont: Variant = ed.get("mounted_contained_ids", [])
	var m_cont_cnt: int = MainItemHelpers.count_non_empty_slots(raw_mcont) if raw_mcont is Array else 0
	if m_cont_cnt >= m_slots:
		return false
	return MainItemHelpers.can_put_into(hdef, mdef)


static func on_equipment_clothing_slot_clicked(
	main: OneLifeMain, slot_index: int, worn_oid: int, button_index: int
) -> void:
	if main._vog_active or not main._can_accept_gameplay_input() or not is_instance_valid(main.world_view) or not is_instance_valid(main.ws_client):
		return
	var cur: Vector2i = main._predicted_tile if main._has_predicted_tile else main.world_view.get_local_tile_pos()
	var ed: Dictionary = main.world_view.get_local_entity_data()
	var held_id: int = HudStatsBinder.safe_int(ed, "held_object_id", 0)
	var hdef: Dictionary = main.asset_loader.resolve_object(held_id) if (held_id > 0 and main.asset_loader != null) else {}
	var wdef: Dictionary = main.asset_loader.resolve_object(worn_oid) if (worn_oid > 0 and main.asset_loader != null) else {}
	var is_wearable_container: bool = worn_oid > 0 and HudStatsBinder.safe_int(wdef, "num_slots", 0) > 0
	var has_worn_tx: bool = worn_oid > 0 and MainItemHelpers.has_worn_transition(main.asset_loader, held_id, worn_oid)
	var act: String = ""
	if held_id > 0:
		if has_worn_tx:
			act = "put_worn"
		elif is_wearable_container and button_index == MOUSE_BUTTON_RIGHT:
			act = "put_worn"
		elif is_wearable_container and button_index == MOUSE_BUTTON_LEFT and str(hdef.get("clothing", "n")) == "n":
			act = "put_worn"
		elif str(hdef.get("clothing", "n")) != "n":
			act = "wear"
	elif worn_oid > 0:
		if is_wearable_container:
			act = "take_worn" if button_index == MOUSE_BUTTON_RIGHT else "unwear"
		elif has_worn_tx:
			act = "take_worn" if button_index == MOUSE_BUTTON_LEFT else "unwear"
		else:
			act = "unwear"
	if act != "":
		main._clear_click_path()
		var _ok: bool = main.ws_client.send_tile_action(act, cur.x, cur.y, slot_index)


static func on_equipment_contained_slot_clicked(
	main: OneLifeMain, slot_index: int, _item_oid: int, _button_index: int
) -> void:
	if main._vog_active or not main._can_accept_gameplay_input() or not is_instance_valid(main.world_view) or not is_instance_valid(main.ws_client):
		return
	var cur: Vector2i = main._predicted_tile if main._has_predicted_tile else main.world_view.get_local_tile_pos()
	var ed: Dictionary = main.world_view.get_local_entity_data()
	if HudStatsBinder.safe_int(ed, "held_object_id", 0) <= 0:
		return
	var cands: Array[Vector2i] = [
		cur,
		cur + Vector2i(1, 0),
		cur + Vector2i(-1, 0),
		cur + Vector2i(0, 1),
		cur + Vector2i(0, -1),
		cur + Vector2i(1, 1),
		cur + Vector2i(1, -1),
		cur + Vector2i(-1, 1),
		cur + Vector2i(-1, -1),
	]
	for cand: Vector2i in cands:
		if cand != cur and WorldViewQueries.has_wall_between(main.world_view, cur, cand):
			continue
		var td: Dictionary = main.world_view.get_tile_data(cand)
		if HudStatsBinder.safe_int(td, "object_id", 0) == 0 and main.world_view.is_tile_walkable(cand):
			main._clear_click_path()
			var _ok: bool = main.ws_client.send_tile_action("take", cand.x, cand.y, slot_index)
			return
	main._sys_chat("周围没有空地，无法从容器中取出物品")


static func on_equipment_mount_badge_clicked(
	main: OneLifeMain, _mounted_oid: int, _button_index: int
) -> void:
	if main._vog_active or not main._can_accept_gameplay_input() or not is_instance_valid(main.world_view) or not is_instance_valid(main.ws_client):
		return
	var cur: Vector2i = main._predicted_tile if main._has_predicted_tile else main.world_view.get_local_tile_pos()
	var ed: Dictionary = main.world_view.get_local_entity_data()
	var held_id: int = HudStatsBinder.safe_int(ed, "held_object_id", 0)
	var held_player_id: int = HudStatsBinder.safe_int(ed, "held_player_id", 0)
	if held_id > 0:
		var hdef: Dictionary = main.asset_loader.resolve_object(held_id) if main.asset_loader != null else {}
		if can_put_held_into_mount(main, ed, held_id, hdef):
			main._clear_click_path()
			var _ok_put: bool = main.ws_client.send_tile_action("put", cur.x, cur.y)
			return
		main._sys_chat("载具已满或该物品无法装入载具")
		return
	if held_player_id > 0:
		main._sys_chat("请先放下手中婴儿再下马")
		return
	var dismount_tile: Vector2i = MainItemHelpers.find_dismount_target_tile(main, cur)
	main._clear_click_path()
	var _ok: bool = main.ws_client.send_tile_action("dismount", dismount_tile.x, dismount_tile.y)


static func on_equipment_mount_contained_slot_clicked(
	main: OneLifeMain, slot_index: int, _item_oid: int, _button_index: int
) -> void:
	if main._vog_active or not main._can_accept_gameplay_input() or not is_instance_valid(main.world_view) or not is_instance_valid(main.ws_client):
		return
	var ed: Dictionary = main.world_view.get_local_entity_data()
	if HudStatsBinder.safe_int(ed, "mounted_object_id", 0) <= 0:
		return
	if HudStatsBinder.safe_int(ed, "held_object_id", 0) > 0 or HudStatsBinder.safe_int(ed, "held_player_id", 0) > 0:
		main._sys_chat("请先空出双手再从坐骑中取出物品")
		return
	var cur: Vector2i = main._predicted_tile if main._has_predicted_tile else main.world_view.get_local_tile_pos()
	main._clear_click_path()
	var _ok: bool = main.ws_client.send_tile_action("take_mounted", cur.x, cur.y, slot_index)
