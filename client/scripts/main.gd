extends Node2D
## Main scene controller wiring WSClient, AssetBundleLoader, WorldView, AudioManager, and Phase 3B-3 UI panels.

const HEARTBEAT_INTERVAL_SEC: float = 15.0
const AnimationBundleLoaderScript = preload("res://scripts/assets/animation_bundle_loader.gd")
const AudioManagerScript = preload("res://scripts/audio/audio_manager.gd")

var ws_client: WSClient = null
var asset_loader: AssetBundleLoader = null
var anim_loader: AnimationBundleLoaderScript = null
var audio_manager: AudioManagerScript = null
var world_view: WorldView = null
var hud: HudPanel = null
var _ping_acc: float = 0.0
var _last_death_summary: String = ""
var _is_admin: bool = false
var _force_input_ready: bool = false


func _ready() -> void:
	asset_loader = AssetBundleLoader.new()
	var cat_path: String = "res://assets/client_catalog.msgpack"
	if FileAccess.file_exists(cat_path):
		asset_loader.load_catalog(cat_path, "res://assets")

	anim_loader = AnimationBundleLoaderScript.new()
	var anim_path: String = "res://assets/client_animations.msgpack"
	asset_loader.register_animations_hook(anim_path)
	if FileAccess.file_exists(anim_path):
		anim_loader.load_animations(anim_path)

	audio_manager = AudioManagerScript.new()
	add_child(audio_manager)
	audio_manager.configure("res://assets", asset_loader.sounds)

	ws_client = WSClient.new()
	add_child(ws_client)

	world_view = WorldView.new()
	world_view.asset_loader = asset_loader
	world_view.anim_loader = anim_loader
	world_view.audio_manager = audio_manager
	add_child(world_view)

	hud = HudPanel.new()
	hud.asset_loader = asset_loader
	add_child(hud)

	hud.login_requested.connect(_on_login_requested)
	hud.mute_toggled.connect(audio_manager.set_muted)
	hud.chat_panel.chat_submitted.connect(_on_chat_submitted)
	hud.social_panel.social_cmd_requested.connect(ws_client.send_social_cmd)
	hud.admin_panel.admin_cmd_requested.connect(ws_client.send_admin_cmd)
	hud.death_modal.return_to_login_requested.connect(_on_death_return_to_login)

	ws_client.auth_received.connect(_on_auth_received)
	ws_client.welcome_received.connect(_on_welcome_received)
	ws_client.chunk_delta_received.connect(world_view.apply_chunk_delta)
	ws_client.entity_delta_received.connect(_on_entity_delta)
	ws_client.stats_received.connect(hud.update_stats)
	ws_client.death_received.connect(_on_death_received)
	ws_client.soul_awaken_received.connect(hud.set_soul_awaken)
	ws_client.social_invite_received.connect(hud.social_panel.show_invite)
	ws_client.social_update_received.connect(hud.social_panel.update_social)
	ws_client.chat_event_received.connect(_on_chat_event)
	ws_client.admin_resp_received.connect(_on_admin_resp)
	ws_client.vog_state_received.connect(_on_vog_state)
	ws_client.disconnected.connect(_on_disconnected)
	ws_client.protocol_error.connect(_on_protocol_error)


func _process(delta: float) -> void:
	if ws_client == null:
		return
	ws_client.poll_network()
	if ws_client.is_connected_ready():
		_ping_acc += delta
		if _ping_acc >= HEARTBEAT_INTERVAL_SEC:
			_ping_acc = 0.0
			ws_client.send_ping()


func _input(event: InputEvent) -> void:
	if event is InputEventKey:
		var kev: InputEventKey = event as InputEventKey
		if kev.pressed and kev.keycode == KEY_ESCAPE:
			var vp: Viewport = get_viewport()
			var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
			if focus_owner is LineEdit or focus_owner is TextEdit:
				focus_owner.release_focus()
				if vp != null:
					vp.set_input_as_handled()


func _is_input_connected() -> bool:
	return _force_input_ready or (ws_client != null and ws_client.is_connected_ready())


func _unhandled_input(event: InputEvent) -> void:
	if not _is_input_connected():
		return
	if hud != null and hud.death_modal != null and hud.death_modal.is_modal_open():
		return
	var vp: Viewport = get_viewport()
	var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
	if focus_owner is LineEdit or focus_owner is TextEdit:
		if event is InputEventMouseButton:
			var fmev: InputEventMouseButton = event as InputEventMouseButton
			if fmev.pressed:
				focus_owner.release_focus()
		return

	if event is InputEventKey:
		var kev: InputEventKey = event as InputEventKey
		if not kev.pressed or kev.echo:
			return
		var cur: Vector2i = world_view.get_local_tile_pos()
		match kev.keycode:
			KEY_W, KEY_UP:
				ws_client.send_move(cur.x, cur.y + 1)
			KEY_S, KEY_DOWN:
				ws_client.send_move(cur.x, cur.y - 1)
			KEY_A, KEY_LEFT:
				ws_client.send_move(cur.x - 1, cur.y)
			KEY_D, KEY_RIGHT:
				ws_client.send_move(cur.x + 1, cur.y)
			KEY_E:
				ws_client.send_tile_action("pickup", cur.x, cur.y)
			KEY_Q:
				ws_client.send_tile_action("drop", cur.x, cur.y)
			KEY_ENTER, KEY_KP_ENTER:
				hud.chat_panel.focus_input()
			KEY_R:
				hud.social_panel.toggle_panel()
			KEY_F1:
				hud.admin_panel.toggle_panel()
	elif event is InputEventMouseButton:
		var mev: InputEventMouseButton = event as InputEventMouseButton
		if mev.pressed and mev.button_index == MOUSE_BUTTON_LEFT:
			var tile: Vector2i = world_view.screen_to_tile(mev.position)
			ws_client.send_move(tile.x, tile.y)


func _on_login_requested(url: String, identifier: String, key: String) -> void:
	_ping_acc = 0.0
	_last_death_summary = ""
	_is_admin = false
	hud.set_status("正在连接 " + url + " ...")
	var dv: int = asset_loader.data_version if (asset_loader.loaded and asset_loader.data_version > 0) else 441
	ws_client.connect_to_server(url, identifier, key, dv)


func _on_auth_received(msg: Dictionary) -> void:
	if bool(msg.get("ok", false)):
		hud.set_auth_soul_id(msg.get("soul_id", null))
	else:
		hud.set_status("鉴权失败: " + str(msg.get("error_code", "unknown")))


func _on_welcome_received(msg: Dictionary) -> void:
	var eid: int = int(msg.get("player_entity_id", 0))
	_is_admin = str(msg.get("role", "player")) == "admin"
	world_view.local_entity_id = eid
	hud.set_welcome(msg)


func _on_entity_delta(msg: Dictionary) -> void:
	world_view.apply_entity_delta(msg)
	hud.set_player_tile(world_view.get_local_tile_pos())


const SOCIAL_SLASH_CMDS: PackedStringArray = ["/invite", "/accept", "/decline", "/unrel", "/find", "/rel", "/soul"]


func _on_chat_submitted(text: String) -> void:
	if text.begins_with("/"):
		var cmd: String = text.strip_edges().split(" ")[0].to_lower()
		if not SOCIAL_SLASH_CMDS.has(cmd) and _is_admin:
			ws_client.send_admin_cmd(text)
			return
	ws_client.send_say_chat(text)


func _on_chat_event(msg: Dictionary) -> void:
	hud.chat_panel.append_chat(msg)
	world_view.show_entity_chat_bubble(msg)


func _on_admin_resp(msg: Dictionary) -> void:
	hud.admin_panel.append_response(msg)
	if not hud.admin_panel.visible:
		hud.chat_panel.append_chat({
			"speaker_name": "",
			"text": str(msg.get("text", "")),
			"is_system": true,
			"is_curse": not bool(msg.get("ok", false)),
		})


func _on_vog_state(msg: Dictionary) -> void:
	hud.set_vog_state(msg)
	world_view.set_vog_state(msg)


func _on_death_received(msg: Dictionary) -> void:
	var age_yrs: int = int(msg.get("age_years", 0))
	var reason: String = str(msg.get("death_reason", "unknown"))
	_last_death_summary = "角色死亡 (享年 %d 岁, 死因: %s)" % [age_yrs, reason]
	hud.set_status(_last_death_summary)
	hud.show_death_modal(msg)


func _on_death_return_to_login() -> void:
	if ws_client != null and ws_client.is_connected_ready():
		ws_client.disconnect_from_server()
	world_view.clear_world()


func _on_disconnected(reason: String) -> void:
	_ping_acc = 0.0
	_is_admin = false
	world_view.clear_world()
	if hud.death_modal != null and hud.death_modal.is_modal_open():
		_last_death_summary = ""
		return
	var display_reason: String = "已断开: " + reason
	if _last_death_summary != "":
		if reason == "1000:session_ended":
			display_reason = _last_death_summary
		else:
			display_reason = _last_death_summary + " (" + reason + ")"
		_last_death_summary = ""
	hud.show_login_panel(display_reason)


func _on_protocol_error(err: String) -> void:
	hud.set_status("协议错误: " + err)
