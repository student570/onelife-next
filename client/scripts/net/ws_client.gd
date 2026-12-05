class_name WSClient
extends Node
## Native WebSocketPeer client enforcing 64 KiB frame cap and AuthLogin -> WelcomeSnapshot state machine.

const MAX_WS_FRAME_BYTES: int = 65536
const WS_BUFFER_BYTES: int = 2 * 1024 * 1024
const MAX_PACKETS_PER_POLL: int = 64
const DRAIN_BUDGET_USEC: int = 3000
const SMALL_CHUNK_DELTA_BYTES: int = 2048
const MAX_DEFERRED_CHUNK_PACKETS: int = 256
const HANDSHAKE_TIMEOUT_MS: int = 10000
const AUTH_TIMEOUT_MS: int = 10000
const HEARTBEAT_SILENCE_TIMEOUT_MS: int = 45000
const PONG_TIMEOUT_MS: int = 30000
const CLOSE_TIMEOUT_MS: int = 5000
const CHUNK_TAG_BYTES: PackedByteArray = [99, 104, 117, 110, 107, 95, 100, 101, 108, 116, 97]
const CHUNK_KV_FIX_FIX: PackedByteArray = [0xa1, 0x74, 0xab, 99, 104, 117, 110, 107, 95, 100, 101, 108, 116, 97]

enum State {
	DISCONNECTED,
	CONNECTING,
	AUTHENTICATING,
	AUTHED,
	READY,
	CLOSING,
}

signal auth_received(msg: Dictionary)
signal welcome_received(msg: Dictionary)
signal chunk_delta_received(msg: Dictionary)
signal entity_delta_received(msg: Dictionary)
signal stats_received(msg: Dictionary)
signal death_received(msg: Dictionary)
signal soul_awaken_received(msg: Dictionary)
signal social_invite_received(msg: Dictionary)
signal social_update_received(msg: Dictionary)
signal chat_event_received(msg: Dictionary)
signal admin_resp_received(msg: Dictionary)
signal vog_state_received(msg: Dictionary)
signal tutorial_state_received(msg: Dictionary)
signal pong_received(msg: Dictionary)
signal disconnected(reason: String)
signal protocol_error(err: String)

var _peer: WebSocketPeer = WebSocketPeer.new()
var _state: State = State.DISCONNECTED
var _state_entered_ms: int = 0
var _last_rx_ms: int = 0
var _pending_pong: bool = false
var _ping_sent_ms: int = 0
var _pending_identifier: String = ""
var _pending_key: String = ""
var _pending_data_version: int = GeneratedProtocol.DEFAULT_DATA_VERSION
var _tutorial_mode: int = 0
var _next_tutorial_mode: int = 0
var last_tutorial_done: bool = false
var _seq: int = 1
var _in_close_drain: bool = false
var _local_close_reason: String = ""
var _deferred_chunk_packets: Array[PackedByteArray] = []
var _deferred_chunk_head: int = 0
var _dropped_deferred_chunk_count: int = 0

func _exit_tree() -> void:
	_clear_credentials()
	_clear_deferred_chunks()
	if _peer != null and _peer.get_ready_state() != WebSocketPeer.STATE_CLOSED:
		_peer.close(1000, "client_exit")
	_state = State.DISCONNECTED

func _clear_credentials() -> void:
	_pending_identifier = ""
	_pending_key = ""

func _clear_deferred_chunks() -> void:
	_deferred_chunk_packets.clear()
	_deferred_chunk_head = 0

func get_deferred_chunk_count() -> int:
	return maxi(0, _deferred_chunk_packets.size() - _deferred_chunk_head)

func get_state() -> State:
	return _state

func set_next_tutorial_mode(mode: int) -> void:
	_next_tutorial_mode = clampi(mode, 0, 2)

func connect_and_auth(url: String, identifier: String, key: String, data_version: int = GeneratedProtocol.DEFAULT_DATA_VERSION, tutorial_mode: int = 0) -> int:
	set_next_tutorial_mode(tutorial_mode)
	return connect_to_server(url, identifier, key, data_version)

func connect_to_server(url: String, identifier: String, key: String, data_version: int = GeneratedProtocol.DEFAULT_DATA_VERSION) -> int:
	if _peer.get_ready_state() != WebSocketPeer.STATE_CLOSED:
		_peer.close(1000, "reconnect")
	_clear_deferred_chunks()
	_peer = WebSocketPeer.new()
	_peer.inbound_buffer_size = WS_BUFFER_BYTES
	_peer.outbound_buffer_size = WS_BUFFER_BYTES
	_pending_identifier = identifier
	_pending_key = key
	_pending_data_version = data_version
	_tutorial_mode = clampi(_next_tutorial_mode, 0, 2)
	_next_tutorial_mode = 0
	_state = State.CONNECTING
	var now_ms: int = Time.get_ticks_msec()
	_state_entered_ms = now_ms
	_last_rx_ms = now_ms
	_pending_pong = false
	_ping_sent_ms = 0
	_seq = 1
	_local_close_reason = ""
	var err: int = _peer.connect_to_url(url)
	if err != OK:
		_clear_credentials()
		_state = State.DISCONNECTED
		protocol_error.emit("connect_failed:%d" % err)
		disconnected.emit("connect_failed:%d" % err)
	return err

func disconnect_from_server(reason: String = "client_exit") -> void:
	_clear_credentials()
	_clear_deferred_chunks()
	_next_tutorial_mode = 0
	_pending_pong = false
	_local_close_reason = reason
	if _state == State.CLOSING:
		return
	if _peer.get_ready_state() != WebSocketPeer.STATE_CLOSED:
		_state = State.CLOSING
		_state_entered_ms = Time.get_ticks_msec()
		_peer.close(1000, reason)
	else:
		var was_active: bool = _state != State.DISCONNECTED
		_state = State.DISCONNECTED
		if was_active and not _in_close_drain:
			disconnected.emit("1000:%s" % reason)

func is_connected_ready() -> bool:
	return _state == State.READY and _peer.get_ready_state() == WebSocketPeer.STATE_OPEN

func _abort_with_timeout(timeout_tag: String) -> void:
	protocol_error.emit(timeout_tag)
	disconnect_from_server(timeout_tag)

func poll_network() -> void:
	if _state == State.DISCONNECTED:
		return
	_peer.poll()
	var now_ms: int = Time.get_ticks_msec()
	var st: WebSocketPeer.State = _peer.get_ready_state()
	if st == WebSocketPeer.STATE_CONNECTING:
		if _state == State.CONNECTING and now_ms - _state_entered_ms > HANDSHAKE_TIMEOUT_MS:
			_abort_with_timeout("handshake_timeout")
		elif _state == State.CLOSING and now_ms - _state_entered_ms > CLOSE_TIMEOUT_MS:
			var fallback_reason: String = _local_close_reason if _local_close_reason != "" else "close_timeout"
			_local_close_reason = ""
			_clear_credentials()
			_state = State.DISCONNECTED
			disconnected.emit("1006:%s" % fallback_reason)
		return
	if st == WebSocketPeer.STATE_OPEN:
		if _state == State.CONNECTING:
			_state = State.AUTHENTICATING
			_state_entered_ms = now_ms
			_last_rx_ms = now_ms
			var enc: MsgPack.EncodeResult = WSPacketCodec.encode_auth_login(_pending_identifier, _pending_key, _pending_data_version, _tutorial_mode)
			_clear_credentials()
			if not enc.ok:
				protocol_error.emit(enc.error)
				disconnect_from_server("auth_encode_failed")
				return
			if not _send_frame(enc.bytes):
				disconnect_from_server("auth_send_failed")
				return
		elif (_state == State.AUTHENTICATING or _state == State.AUTHED) and now_ms - _state_entered_ms > AUTH_TIMEOUT_MS:
			_abort_with_timeout("auth_timeout")
			return
		elif _state == State.READY and (_pending_pong and now_ms - _ping_sent_ms > PONG_TIMEOUT_MS):
			_abort_with_timeout("pong_timeout")
			return
		elif _state == State.READY and now_ms - _last_rx_ms > HEARTBEAT_SILENCE_TIMEOUT_MS:
			_abort_with_timeout("heartbeat_timeout")
			return
		_drain_inbound_packets(false)
	elif st == WebSocketPeer.STATE_CLOSING:
		var active_peer: WebSocketPeer = _peer
		_drain_inbound_packets(true)
		if _peer != active_peer:
			return
		if _state != State.CLOSING:
			_state = State.CLOSING
			_state_entered_ms = now_ms
		elif now_ms - _state_entered_ms > CLOSE_TIMEOUT_MS:
			var fallback_reason: String = _local_close_reason if _local_close_reason != "" else "close_timeout"
			_local_close_reason = ""
			_clear_credentials()
			_clear_deferred_chunks()
			_state = State.DISCONNECTED
			disconnected.emit("1006:%s" % fallback_reason)
	elif st == WebSocketPeer.STATE_CLOSED:
		var active_peer: WebSocketPeer = _peer
		_in_close_drain = true
		_drain_inbound_packets(true)
		_in_close_drain = false
		if _peer != active_peer:
			return
		var code: int = _peer.get_close_code()
		var reason: String = _peer.get_close_reason()
		if reason == "" and _local_close_reason != "":
			reason = _local_close_reason
		_local_close_reason = ""
		_clear_credentials()
		_clear_deferred_chunks()
		_state = State.DISCONNECTED
		disconnected.emit("%d:%s" % [code, reason])

static func _is_raw_chunk_delta(raw: PackedByteArray) -> bool:
	return WSPacketCodec.is_raw_chunk_delta(raw)

static func _should_defer_chunk_packet(raw: PackedByteArray, has_deferred: bool = false) -> bool:
	return WSPacketCodec.should_defer_chunk_packet(raw, SMALL_CHUNK_DELTA_BYTES, has_deferred)

func _enqueue_deferred_chunk(pkt: PackedByteArray) -> void:
	if _deferred_chunk_head > 0 and _deferred_chunk_packets.size() >= MAX_DEFERRED_CHUNK_PACKETS:
		_deferred_chunk_packets = _deferred_chunk_packets.slice(_deferred_chunk_head)
		_deferred_chunk_head = 0
	while (_deferred_chunk_packets.size() - _deferred_chunk_head) >= MAX_DEFERRED_CHUNK_PACKETS:
		_deferred_chunk_head += 1
		_dropped_deferred_chunk_count += 1
	if _deferred_chunk_head > 0 and _deferred_chunk_packets.size() >= MAX_DEFERRED_CHUNK_PACKETS:
		_deferred_chunk_packets = _deferred_chunk_packets.slice(_deferred_chunk_head)
		_deferred_chunk_head = 0
	_deferred_chunk_packets.append(pkt)

func _route_inbound_packet(pkt: PackedByteArray, force_all: bool, priority_pkts: Array[PackedByteArray]) -> void:
	var has_deferred: bool = _deferred_chunk_head < _deferred_chunk_packets.size()
	var is_chunk: bool = _is_raw_chunk_delta(pkt)
	if is_chunk and (has_deferred or (not force_all and pkt.size() > SMALL_CHUNK_DELTA_BYTES)):
		_enqueue_deferred_chunk(pkt)
	else:
		priority_pkts.append(pkt)

func _drain_inbound_packets(force_all: bool = false) -> void:
	var active_peer: WebSocketPeer = _peer
	var start_usec: int = Time.get_ticks_usec()
	var priority_pkts: Array[PackedByteArray] = []
	var pulled: int = 0
	while _peer == active_peer and _peer.get_available_packet_count() > 0 and pulled < MAX_PACKETS_PER_POLL:
		var pkt: PackedByteArray = _peer.get_packet()
		var vres: Dictionary = WSPacketCodec.validate_inbound_frame(
			_peer.get_packet_error(), _peer.was_string_packet(), pkt.size(), MAX_WS_FRAME_BYTES
		)
		if not bool(vres.get("ok", false)):
			protocol_error.emit(str(vres.get("err", "ws_packet_error")))
			disconnect_from_server(str(vres.get("reason", "ws_packet_error")))
			return
		pulled += 1
		_route_inbound_packet(pkt, force_all, priority_pkts)

	for ppkt: PackedByteArray in priority_pkts:
		var was_closing: bool = _state == State.CLOSING
		_handle_inbound_packet(ppkt)
		if _peer != active_peer or (not was_closing and (_state == State.CLOSING or _state == State.DISCONNECTED)):
			return

	var chunk_processed: int = 0
	while _peer == active_peer and _deferred_chunk_head < _deferred_chunk_packets.size():
		if not force_all and (chunk_processed > 0 or not priority_pkts.is_empty()):
			if (Time.get_ticks_usec() - start_usec) >= DRAIN_BUDGET_USEC:
				break
		var cpkt: PackedByteArray = _deferred_chunk_packets[_deferred_chunk_head]
		_deferred_chunk_head += 1
		chunk_processed += 1
		var was_closing_c: bool = _state == State.CLOSING
		_handle_inbound_packet(cpkt)
		if _peer != active_peer or (not was_closing_c and (_state == State.CLOSING or _state == State.DISCONNECTED)):
			return

	if _deferred_chunk_head >= _deferred_chunk_packets.size():
		_clear_deferred_chunks()
	elif _deferred_chunk_head >= 32 and _deferred_chunk_head * 2 >= _deferred_chunk_packets.size():
		_deferred_chunk_packets = _deferred_chunk_packets.slice(_deferred_chunk_head)
		_deferred_chunk_head = 0

func _send_encoded(enc: MsgPack.EncodeResult) -> bool:
	if not enc.ok:
		protocol_error.emit(enc.error)
		return false
	return _send_frame(enc.bytes)

func send_move(target_x: int, target_y: int) -> bool:
	if not is_connected_ready():
		return false
	if not _send_encoded(WSPacketCodec.encode_player_move(_seq, target_x, target_y)):
		return false
	_seq += 1
	return true

func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
	if not is_connected_ready():
		return false
	if not _send_encoded(WSPacketCodec.encode_tile_action(_seq, action, x, y, slot_index)):
		return false
	_seq += 1
	return true

func send_ping() -> bool:
	if not is_connected_ready():
		return false
	var now_ms: int = Time.get_ticks_msec()
	if not _send_encoded(WSPacketCodec.encode_ping(now_ms)):
		return false
	if not _pending_pong:
		_pending_pong = true
		_ping_sent_ms = now_ms
	return true

func send_say_chat(text: String) -> bool:
	if not is_connected_ready():
		return false
	return _send_encoded(WSPacketCodec.encode_say_chat(text))

func send_social_cmd(op: String, bond_type: String = "", target: String = "") -> bool:
	if not is_connected_ready():
		return false
	return _send_encoded(WSPacketCodec.encode_social_cmd(op, bond_type, target))

func send_admin_cmd(raw_command: String) -> bool:
	if not is_connected_ready():
		return false
	return _send_encoded(WSPacketCodec.encode_admin_cmd(raw_command))

func _send_frame(raw: PackedByteArray) -> bool:
	if raw.size() > MAX_WS_FRAME_BYTES:
		protocol_error.emit("outbound_frame_exceeds_64kib")
		return false
	var send_err: Error = _peer.send(raw, WebSocketPeer.WRITE_MODE_BINARY)
	if send_err != OK:
		protocol_error.emit("ws_send_failed:%d" % send_err)
		return false
	return true

func _handle_inbound_packet(raw: PackedByteArray) -> void:
	_last_rx_ms = Time.get_ticks_msec()
	var res: ProtocolCodec.PacketResult = WSPacketCodec.decode_server_packet(raw)
	if not res.ok:
		protocol_error.emit(res.error)
		return
	var simple_sig: String = WSPacketCodec.get_simple_signal_name(res.tag)
	if simple_sig != "":
		if _state != State.READY and not (_state == State.CLOSING and _local_close_reason == ""):
			return
		emit_signal(simple_sig, res.data)
		return
	match res.tag:
		"auth_result":
			var ok: bool = bool(res.data.get("ok", false))
			last_tutorial_done = bool(res.data.get("tutorial_done", false))
			if last_tutorial_done:
				ClientSettings.ensure_loaded()
				ClientSettings.set_value("tutorialDone", 1, true)
			if ok:
				if _state == State.AUTHENTICATING:
					_state = State.AUTHED
					_state_entered_ms = Time.get_ticks_msec()
				auth_received.emit(res.data)
			else:
				disconnect_from_server("auth_rejected")
				auth_received.emit(res.data)
		"welcome":
			if _state != State.AUTHED:
				protocol_error.emit("unexpected_welcome_state:%d" % int(_state))
				disconnect_from_server("unexpected_welcome")
				return
			_state = State.READY
			_state_entered_ms = Time.get_ticks_msec()
			welcome_received.emit(res.data)
		GeneratedProtocol.TAG_TUTORIAL_STATE:
			if _state == State.READY or (_state == State.CLOSING and _local_close_reason == ""):
				tutorial_state_received.emit(res.data)
		"pong":
			_pending_pong = false
			pong_received.emit(res.data)
		_:
			pass
