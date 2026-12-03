class_name MainSlashCommands
extends RefCounted
## Chat submission routing and client-side slash command handling for OneLifeMain.


static func on_chat_submitted(main: OneLifeMain, text: String) -> void:
	var trimmed: String = text.strip_edges()
	if trimmed.begins_with("／"):
		trimmed = "/" + trimmed.substr(1)
	var handled_locally: bool = false
	if trimmed.begins_with("/"):
		var normalized: String = trimmed.replace("\t", " ").replace("\n", " ")
		var space_idx: int = normalized.find(" ")
		var cmd: String = (normalized.substr(0, space_idx) if space_idx >= 0 else normalized).to_lower()
		var full_arg: String = normalized.substr(space_idx + 1).strip_edges() if space_idx >= 0 else ""
		if main._handle_client_slash_cmd(cmd, full_arg):
			main._pending_chat_admin_cmd = ""
			handled_locally = true
		elif main._is_admin and OneLifeMain.ADMIN_SLASH_CMDS.has(cmd):
			var route_heal_to_chat: bool = false
			if cmd == "/heal" and full_arg != "" and is_instance_valid(main.world_view):
				var ed_h: Dictionary = main.world_view.get_local_entity_data()
				var h_oid: int = int(ed_h.get("held_object_id", 0))
				var h_def: Dictionary = main.asset_loader.resolve_object(h_oid) if (h_oid > 0 and main.asset_loader != null) else {}
				if main._is_healing_item(h_def):
					route_heal_to_chat = true
			if route_heal_to_chat:
				main._pending_chat_admin_cmd = ""
				handled_locally = false
			else:
				handled_locally = true
				if AdminPanel.DANGEROUS_CMDS.has(cmd):
					if main._pending_chat_admin_cmd != trimmed:
						main._pending_chat_admin_cmd = trimmed
						main._sys_chat("高危管理命令确认: 请再次输入相同命令以执行 -> " + trimmed)
						if is_instance_valid(main.hud) and ClientSettings.get_int("hideGameUI", 0) == 1:
							main.hud.apply_settings_visibility()
						return
				main._pending_chat_admin_cmd = ""
				if is_instance_valid(main.ws_client):
					var _ok: bool = main.ws_client.send_admin_cmd(trimmed)
	if not handled_locally:
		main._pending_chat_admin_cmd = ""
		if is_instance_valid(main.ws_client):
			var _sent: bool = main.ws_client.send_say_chat(trimmed if trimmed.begins_with("/") else text)
	if is_instance_valid(main.hud) and ClientSettings.get_int("hideGameUI", 0) == 1:
		main.hud.apply_settings_visibility()


static func handle_client_slash_cmd(main: OneLifeMain, cmd: String, arg: String) -> bool:
	match cmd:
		"/fps":
			if is_instance_valid(main.hud):
				main.hud.toggle_fps()
			main._sys_chat("FPS 显示已开启" if ClientSettings.get_int("showFps", 0) == 1 else "FPS 显示已关闭")
			return true
		"/ping":
			if is_instance_valid(main.hud):
				main.hud.toggle_ping()
			main._sys_chat("Ping 显示已开启" if ClientSettings.get_int("showPing", 0) == 1 else "Ping 显示已关闭")
			return true
		"/net":
			if is_instance_valid(main.hud):
				main.hud.toggle_net()
			main._sys_chat("网络状态显示已开启" if ClientSettings.get_int("showNet", 0) == 1 else "网络状态显示已关闭")
			return true
		"/nochat":
			ClientSettings.set_value("noChat", 1)
			if is_instance_valid(main.hud):
				main.hud.apply_settings_visibility()
			main._sys_chat("已屏蔽普通玩家聊天 (/yeschat 恢复)")
			return true
		"/yeschat":
			ClientSettings.set_value("noChat", 0)
			if is_instance_valid(main.hud):
				main.hud.apply_settings_visibility()
			main._sys_chat("已恢复显示玩家聊天")
			return true
		"/hideui":
			var cur_h: int = ClientSettings.get_int("hideGameUI", 0)
			ClientSettings.set_value("hideGameUI", 0 if cur_h == 1 else 1)
			if is_instance_valid(main.hud):
				main.hud.apply_settings_visibility()
			return true
		"/blacklist":
			if arg == "":
				main._sys_chat("用法: /blacklist <玩家名称>")
			elif is_instance_valid(main.hud) and is_instance_valid(main.hud.chat_panel):
				var added: bool = main.hud.chat_panel.toggle_blacklist(arg)
				main._sys_chat(("已拉黑: " if added else "已移出黑名单: ") + arg)
			return true
		"/disconnect":
			main._on_disconnect_requested()
			return true
		"/fam":
			var eve_id: int = main.hud.get_lineage_eve_id() if is_instance_valid(main.hud) else 0
			main._sys_chat("家族始祖 #%d | 谱系见左上角，家标与坐标见右下角" % eve_id)
			return true
		"/unfollow":
			if is_instance_valid(main.ws_client):
				var _ok: bool = main.ws_client.send_say_chat("/unfol")
			return true
		"/leader":
			if arg == "":
				main._sys_chat("用法: /leader <玩家名称>")
			elif is_instance_valid(main.ws_client):
				var _ok: bool = main.ws_client.send_say_chat("/lead " + arg)
			return true
		"/follow":
			if arg == "":
				main._sys_chat("用法: /follow <玩家名称>")
			elif is_instance_valid(main.ws_client):
				var _ok: bool = main.ws_client.send_say_chat("/lead " + arg)
			return true
	return false
