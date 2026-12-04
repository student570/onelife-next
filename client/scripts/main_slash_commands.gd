class_name MainSlashCommands
extends RefCounted
## Chat submission routing and client-side slash command handling for OneLifeMain.


static func _normalize_admin_cmd_key(raw: String) -> String:
	var parts: PackedStringArray = raw.split(" ", false)
	if parts.is_empty():
		return ""
	parts[0] = parts[0].to_lower()
	return " ".join(parts)


static func on_chat_submitted(main: OneLifeMain, text: String) -> void:
	var trimmed: String = text.replace("\u3000", " ").strip_edges()
	if trimmed.begins_with("／"):
		trimmed = "/" + trimmed.substr(1)
	var normalized: String = trimmed.replace("\t", " ").replace("\n", " ").replace("\r", " ")
	var handled_locally: bool = false
	if normalized.begins_with("/"):
		var space_idx: int = normalized.find(" ")
		var cmd: String = (normalized.substr(0, space_idx) if space_idx >= 0 else normalized).to_lower()
		var full_arg: String = normalized.substr(space_idx + 1).strip_edges() if space_idx >= 0 else ""
		if main._handle_client_slash_cmd(cmd, full_arg):
			main._pending_chat_admin_cmd = ""
			handled_locally = true
		elif main._is_admin and OneLifeMain.ADMIN_SLASH_CMDS.has(cmd):
			handled_locally = true
			var confirm_key: String = _normalize_admin_cmd_key(normalized)
			if AdminPanel.DANGEROUS_CMDS.has(cmd):
				if main._pending_chat_admin_cmd != confirm_key:
					main._pending_chat_admin_cmd = confirm_key
					main._sys_chat("高危管理命令确认: 请再次输入相同命令以执行 -> " + confirm_key)
					if is_instance_valid(main.hud) and ClientSettings.get_int("hideGameUI", 0) == 1:
						main.hud.set_chat_panel_visible(false)
					return
			main._pending_chat_admin_cmd = ""
			if is_instance_valid(main.ws_client):
				var sent_adm: bool = main.ws_client.send_admin_cmd(normalized)
				if not sent_adm:
					main._sys_chat("管理员指令发送失败，请检查网络连接或指令格式")
	if not handled_locally:
		main._pending_chat_admin_cmd = ""
		if is_instance_valid(main.ws_client):
			var _sent: bool = main.ws_client.send_say_chat(normalized if normalized.begins_with("/") else text)
	if is_instance_valid(main.hud) and ClientSettings.get_int("hideGameUI", 0) == 1:
		main.hud.set_chat_panel_visible(false)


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
				main._sys_chat("用法: /leader <玩家名称|ID>")
			elif is_instance_valid(main.ws_client):
				var _ok: bool = main.ws_client.send_say_chat("/lead " + arg)
			return true
		"/follow":
			if arg == "":
				main._sys_chat("用法: /follow <玩家名称|ID>")
			elif is_instance_valid(main.ws_client):
				var _ok: bool = main.ws_client.send_say_chat("/lead " + arg)
			return true
	return false
