extends SceneTree
## Headless regression tests for:
## 1) Admin & slash command normalization (auto-slash, fullwidth slash/space, control chars)
## 2) Hotkey _input interception & Chinese IME physical_keycode fallback
## 3) Hideable ChatPanel bound to top-right shortcut bar, Enter / / / ESC & unread counter
## 4) Multiline /help rendering in ChatPanel

var _failed: bool = false
var _done: bool = false


class SpyWSClient:
	extends WSClient
	var sent_admin: Array[String] = []
	var sent_chat: Array[String] = []

	func send_admin_cmd(raw_command: String) -> bool:
		sent_admin.append(raw_command)
		return true

	func send_say_chat(text: String) -> bool:
		sent_chat.append(text)
		return true


func _init() -> void:
	OS.set_environment("ONELIFE_ASSETS_DIR", "none")


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_admin_and_slash_normalization()
	_test_hotkeys_focus_and_ime_fallback()
	_test_chat_toggle_shortcut_and_help_display()
	if _failed:
		quit(1)
		return true
	print("COMMANDS_HOTKEYS_CHAT_TOGGLE_OK")
	quit(0)
	return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _make_main(role: String) -> Dictionary:
	var m: OneLifeMain = OneLifeMain.new()
	root.add_child(m)
	var old_ws: WSClient = m.ws_client
	var spy: SpyWSClient = SpyWSClient.new()
	m.ws_client = spy
	m.add_child(spy)
	if is_instance_valid(old_ws):
		if m.hud.admin_panel.admin_cmd_requested.is_connected(old_ws.send_admin_cmd):
			m.hud.admin_panel.admin_cmd_requested.disconnect(old_ws.send_admin_cmd)
		old_ws.free()
	var _ce: int = m.hud.admin_panel.admin_cmd_requested.connect(spy.send_admin_cmd)
	m._force_input_ready = true
	MainNetHandlers.on_welcome_received(m, {"player_entity_id": 42, "role": role, "lineage_eve_id": 1})
	return {"main": m, "spy": spy}


func _test_admin_and_slash_normalization() -> void:
	var ctx: Dictionary = _make_main("ADMIN")
	var m: OneLifeMain = ctx["main"]
	var spy: SpyWSClient = ctx["spy"]

	_assert(m._is_admin and m.hud._admin_btn.visible, "Case-insensitive ADMIN role must enable admin mode")

	# Admin console auto-prepends '/' and normalizes fullwidth space
	m.hud.admin_panel._on_submit("who")
	_assert(spy.sent_admin.size() == 1 and spy.sent_admin[0] == "/who", "Admin console must auto-prepend /")
	m.hud.admin_panel._on_submit("／tp\u300010\u300020")
	_assert(spy.sent_admin.size() == 2 and spy.sent_admin[1] == "/tp 10 20", "Admin console must normalize fullwidth slash & space")

	# Chat slash command normalizes fullwidth slash/space and strips \r/\n before send_admin_cmd
	MainSlashCommands.on_chat_submitted(m, "／tp\u30005\r\n9")
	_assert(spy.sent_admin.size() == 3 and spy.sent_admin[2] == "/tp 5  9", "Chat admin command must send normalized string without CR/LF")

	# Client slash command with fullwidth space
	MainSlashCommands.on_chat_submitted(m, "／blacklist\u3000Troll")
	_assert(m.hud.chat_panel.is_message_blocked({"speaker_name": "troll", "is_system": false}), "Client slash command must support fullwidth slash & space")

	m.free()


func _test_hotkeys_focus_and_ime_fallback() -> void:
	var ctx: Dictionary = _make_main("admin")
	var m: OneLifeMain = ctx["main"]

	# Tab in _input cycles hint even without falling through to _unhandled_input
	var tab_ev: InputEventKey = InputEventKey.new()
	tab_ev.pressed = true
	tab_ev.keycode = KEY_TAB
	m._input(tab_ev)
	_assert(m.hud._hint_panel.visible, "KEY_TAB in _input must open hint panel")

	# Fullwidth slash (unicode 0xFF0F) in _input pops up chat panel and prefills '/'
	_assert(not m.hud.chat_panel.visible, "ChatPanel must start hidden")
	var fw_slash: InputEventKey = InputEventKey.new()
	fw_slash.pressed = true
	fw_slash.keycode = KEY_NONE
	fw_slash.physical_keycode = KEY_SLASH
	fw_slash.unicode = 0xFF0F
	m._input(fw_slash)
	_assert(m.hud.chat_panel.visible and m.hud.chat_panel._input.text == "/", "Fullwidth slash in _input must pop up chat with '/'")

	# ESC closes focused chat panel instead of opening Settings
	var esc_ev: InputEventKey = InputEventKey.new()
	esc_ev.pressed = true
	esc_ev.keycode = KEY_ESCAPE
	m._input(esc_ev)
	_assert(not m.hud.chat_panel.visible and not m.hud.settings_page.visible, "ESC while chat focused must hide chat without opening settings")

	# F1 in _input toggles AdminPanel
	var f1_ev: InputEventKey = InputEventKey.new()
	f1_ev.pressed = true
	f1_ev.keycode = KEY_F1
	m._input(f1_ev)
	_assert(m.hud.admin_panel.visible, "F1 in _input must open AdminPanel for admin")
	m._input(f1_ev)
	_assert(not m.hud.admin_panel.visible, "Second F1 in _input must close AdminPanel")

	# Chinese IME fallback: keycode=KEY_NONE, physical_keycode=KEY_T opens RecipePanel
	var ime_t: InputEventKey = InputEventKey.new()
	ime_t.pressed = true
	ime_t.keycode = KEY_NONE
	ime_t.physical_keycode = KEY_T
	m._unhandled_input(ime_t)
	_assert(m.hud.recipe_panel.visible, "physical_keycode=KEY_T fallback must open RecipePanel under IME")
	m.hud.recipe_panel.set_panel_visible(false)

	m.free()


func _test_chat_toggle_shortcut_and_help_display() -> void:
	var ctx: Dictionary = _make_main("player")
	var m: OneLifeMain = ctx["main"]

	# Toggle via shortcut bar button and internal hide button
	_assert(not m.hud.chat_panel.visible, "ChatPanel must start hidden")
	m.hud._chat_btn.pressed.emit()
	_assert(m.hud.chat_panel.visible and m.hud._chat_btn.text == "收起聊天", "Shortcut button must open ChatPanel")
	m.hud.chat_panel._hide_btn.pressed.emit()
	_assert(not m.hud.chat_panel.visible and m.hud._chat_btn.text == "聊天 [Enter]", "Hide button must collapse ChatPanel and restore label")

	# Multiline /help message preserves all lines cleanly and increments unread when hidden
	m.hud.chat_panel.append_chat({
		"is_system": true,
		"text": "可用指令列表:\n  基础与生存: /help /die /home\n  角色表情: /happy /sad",
	})
	_assert(m.hud.chat_panel.get_unread_count() == 1 and m.hud._chat_btn.text == "聊天 (1)", "Hidden system help must increment unread badge")
	m.hud._chat_btn.pressed.emit()
	var log_txt: String = m.hud.chat_panel.get_log_text()
	_assert(log_txt.contains("[系统] 可用指令列表:") and log_txt.contains("基础与生存: /help /die /home"), "Multiline /help must render cleanly line-by-line")
	_assert(m.hud.chat_panel._log.focus_mode == Control.FOCUS_NONE, "ChatPanel _log must not steal keyboard focus")

	m.free()
