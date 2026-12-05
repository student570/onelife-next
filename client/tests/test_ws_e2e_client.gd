extends SceneTree
## Headless GDScript E2E test: connects WSClient to live onelife-server.
## Supports normal play loop AND --expect-auth-fail drain verification.

var _ws: WSClient = null
var _expect_auth_fail: bool = false
var _live_probe: bool = false
var _saw_auth_rejected: bool = false
var _welcome_received: bool = false
var _entity_id: int = 0
var _step_stage: int = 0
var _saw_dropped_at_2_0: bool = false
var _saw_live_probe_ok: bool = false
var _failed: String = ""
var _start_ms: int = 0


func _init() -> void:
	var args: PackedStringArray = OS.get_cmdline_user_args()
	var port: int = 8005
	var identifier: String = "godot_e2e_bot@test.local"
	var key: String = "k_e2e"
	var has_custom_dv: bool = false
	var custom_dv: int = 441
	for i: int in range(args.size()):
		if args[i] == "--port" and i + 1 < args.size():
			port = int(args[i + 1])
		elif args[i] == "--data-version" and i + 1 < args.size():
			custom_dv = int(args[i + 1])
			has_custom_dv = true
		elif args[i] == "--identifier" and i + 1 < args.size():
			identifier = args[i + 1]
		elif args[i] == "--key" and i + 1 < args.size():
			key = args[i + 1]
		elif args[i] == "--expect-auth-fail":
			_expect_auth_fail = true
		elif args[i] == "--live-probe":
			_live_probe = true

	_ws = WSClient.new()
	root.add_child(_ws)
	var _ce: int = _ws.auth_received.connect(_on_auth)
	_ce = _ws.welcome_received.connect(_on_welcome)
	_ce = _ws.chunk_delta_received.connect(_on_chunk_delta)
	_ce = _ws.entity_delta_received.connect(_on_entity_delta)
	_ce = _ws.pong_received.connect(_on_pong)
	_ce = _ws.protocol_error.connect(func(e: String) -> void: _failed = "protocol_error:" + e)
	_ce = _ws.disconnected.connect(_on_disconnected)

	_start_ms = Time.get_ticks_msec()
	var dv: int = custom_dv if has_custom_dv else (9999 if _expect_auth_fail else 441)
	var _conn_err: int = _ws.connect_to_server("ws://127.0.0.1:%d" % port, identifier, key, dv)


func _finish(code: int) -> void:
	if _ws != null and is_instance_valid(_ws):
		_ws.disconnect_from_server()
		_ws.free()
		_ws = null
	quit(code)


func _process(_delta: float) -> bool:
	_ws.poll_network()
	if _failed != "":
		push_error(_failed)
		_finish(1)
		return true
	if _expect_auth_fail and _saw_auth_rejected:
		if _ws.is_connected_ready():
			push_error("is_connected_ready must stay false after auth reject")
			_finish(1)
			return true
		print("GODOT_WS_AUTH_FAIL_DRAIN_OK")
		_finish(0)
		return true
	if _live_probe and _saw_live_probe_ok:
		print("GODOT_WS_LIVE_PROBE_OK entity_id=%d" % _entity_id)
		_finish(0)
		return true
	if _saw_dropped_at_2_0:
		print("GODOT_WS_E2E_OK entity_id=%d" % _entity_id)
		_finish(0)
		return true
	if Time.get_ticks_msec() - _start_ms > 10000:
		push_error("timeout stage=%d" % _step_stage)
		_finish(1)
		return true
	return false


func _on_auth(msg: Dictionary) -> void:
	var ok: bool = bool(msg.get("ok", false))
	if _expect_auth_fail:
		if not ok:
			_saw_auth_rejected = true
		else:
			_failed = "expected auth failure, got ok=true"
	elif not ok:
		_failed = "auth_rejected:" + str(msg)


func _on_welcome(msg: Dictionary) -> void:
	_welcome_received = true
	_entity_id = int(msg.get("player_entity_id", 0))
	_step_stage = 1
	if _live_probe:
		var bx: int = int(msg.get("birth_x", 0))
		var by: int = int(msg.get("birth_y", 0))
		var _mp: bool = _ws.send_move(bx + 1, by)
		var _pg: bool = _ws.send_ping()
		return
	var _m1: bool = _ws.send_move(1, 0)
	var _a1: bool = _ws.send_tile_action("pickup", 1, 0)
	var _m2: bool = _ws.send_move(2, 0)
	var _a2: bool = _ws.send_tile_action("drop", 2, 0)


func _on_chunk_delta(msg: Dictionary) -> void:
	if not _welcome_received or _step_stage < 1:
		return
	var tiles_v: Variant = msg.get("tiles", [])
	if not (tiles_v is Array):
		return
	var tiles: Array = tiles_v
	for tv: Variant in tiles:
		if not (tv is Dictionary):
			continue
		var td: Dictionary = tv
		if int(td.get("x", 0)) == 2 and int(td.get("y", 0)) == 0 and int(td.get("object_id", 0)) == 33:
			_saw_dropped_at_2_0 = true


func _on_entity_delta(_msg: Dictionary) -> void:
	if _live_probe and _welcome_received and _ws.is_connected_ready():
		_saw_live_probe_ok = true


func _on_pong(_msg: Dictionary) -> void:
	if _live_probe and _welcome_received and _ws.is_connected_ready():
		_saw_live_probe_ok = true


func _on_disconnected(reason: String) -> void:
	if _expect_auth_fail:
		if not _saw_auth_rejected:
			_failed = "closed_without_auth_result:" + reason
	elif _live_probe:
		if not _saw_live_probe_ok:
			_failed = "disconnected_early:" + reason
	elif not _saw_dropped_at_2_0:
		_failed = "disconnected_early:" + reason
