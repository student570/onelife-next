class_name WSClient
extends Node
## Native WebSocketPeer client enforcing 64 KiB frame cap and AuthLogin -> WelcomeSnapshot state machine.

const MAX_WS_FRAME_BYTES: int = 65536
const WS_BUFFER_BYTES: int = 2 * 1024 * 1024
const MAX_PACKETS_PER_POLL: int = 64
const DRAIN_BUDGET_USEC: int = 3000
const SMALL_CHUNK_DELTA_BYTES: int = 2048
const HANDSHAKE_TIMEOUT_MS: int = 10000
const AUTH_TIMEOUT_MS: int = 10000
const HEARTBEAT_SILENCE_TIMEOUT_MS: int = 45000
const PONG_TIMEOUT_MS: int = 30000
const CLOSE_TIMEOUT_MS: int = 5000
const CHUNK_TAG_BYTES: PackedByteArray = [99, 104, 117, 110, 107, 95, 100, 101, 108, 116, 97]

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
var _pending_data_version: int = 441
var _seq: int = 1
var _in_close_drain: bool = false
var _local_close_reason: String = ""
var _deferred_chunk_packets: Array[PackedByteArray] = []
var _deferred_chunk_head: int = 0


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


func get_state() -> State:
	return _state


func connect_to_server(url: String, identifier: String, key: String, data_version: int = 441) -> int:
	if _peer.get_ready_state() != WebSocketPeer.STATE_CLOSED:
		_peer.close(1000, "reconnect")
	_clear_deferred_chunks()
	_peer = WebSocketPeer.new()
	_peer.inbound_buffer_size = WS_BUFFER_BYTES
	_peer.outbound_buffer_size = WS_BUFFER_BYTES
	_pending_identifier = identifier
	_pending_key = key
	_pending_data_version = data_version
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


func poll_network() -> void:
	if _state == State.DISCONNECTED:
		return
	_peer.poll()
	var now_ms: int = Time.get_ticks_msec()
	var st: WebSocketPeer.State = _peer.get_ready_state()
	if st == WebSocketPeer.STATE_CONNECTING:
		if _state == State.CONNECTING and now_ms - _state_entered_ms > HANDSHAKE_TIMEOUT_MS:
			protocol_error.emit("handshake_timeout")
			disconnect_from_server("handshake_timeout")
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
			var enc: MsgPack.EncodeResult = ProtocolCodec.make_auth_login(
				_pending_identifier, _pending_key, _pending_data_version
			)
			_clear_credentials()
			if enc.ok:
				if not _send_frame(enc.bytes):
					disconnect_from_server("auth_send_failed")
					return
			else:
				protocol_error.emit(enc.error)
				disconnect_from_server("auth_encode_failed")
				return
		elif (_state == State.AUTHENTICATING or _state == State.AUTHED) and now_ms - _state_entered_ms > AUTH_TIMEOUT_MS:
			protocol_error.emit("auth_timeout")
			disconnect_from_server("auth_timeout")
			return
		elif _state == State.READY and (_pending_pong and now_ms - _ping_sent_ms > PONG_TIMEOUT_MS):
			protocol_error.emit("pong_timeout")
			disconnect_from_server("pong_timeout")
			return
		elif _state == State.READY and now_ms - _last_rx_ms > HEARTBEAT_SILENCE_TIMEOUT_MS:
			protocol_error.emit("heartbeat_timeout")
			disconnect_from_server("heartbeat_timeout")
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
			_clear_credentials()
			_clear_deferred_chunks()
			_state = State.DISCONNECTED
			disconnected.emit("1006:close_timeout")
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
	var n: int = raw.size()
	var tag_len: int = CHUNK_TAG_BYTES.size()
	if n < tag_len + 2:
		return false
	var scan_limit: int = mini(n - tag_len, 64)
	for i: int in range(scan_limit + 1):
		if raw[i] != CHUNK_TAG_BYTES[0]:
			continue
		var matched: bool = true
		for j: int in range(1, tag_len):
			if raw[i + j] != CHUNK_TAG_BYTES[j]:
				matched = false
				break
		if matched:
			return true
	return false


static func _should_defer_chunk_packet(raw: PackedByteArray) -> bool:
	## Only defer large bulk chunk snapshots; small incremental tile updates (pickup/drop/craft)
	## must land in the same frame as entity_delta to avoid held/ground ghost duplicates.
	return raw.size() > SMALL_CHUNK_DELTA_BYTES and _is_raw_chunk_delta(raw)


func _drain_inbound_packets(force_all: bool = false) -> void:
	var active_peer: WebSocketPeer = _peer
	var start_usec: int = Time.get_ticks_usec()
	var priority_pkts: Array[PackedByteArray] = []
	var pulled: int = 0
	while _peer == active_peer and _peer.get_available_packet_count() > 0 and pulled < MAX_PACKETS_PER_POLL:
		var pkt: PackedByteArray = _peer.get_packet()
		var pkt_err: Error = _peer.get_packet_error()
		if pkt_err != OK:
			protocol_error.emit("ws_packet_error:%d" % pkt_err)
			disconnect_from_server("ws_packet_error")
			return
		if _peer.was_string_packet():
			protocol_error.emit("unexpected_text_frame")
			disconnect_from_server("unexpected_text_frame")
			return
		if pkt.size() > MAX_WS_FRAME_BYTES:
			protocol_error.emit("inbound_frame_exceeds_64kib")
			disconnect_from_server("frame_too_large")
			return
		pulled += 1
		if not force_all and _should_defer_chunk_packet(pkt):
			_deferred_chunk_packets.append(pkt)
		else:
			priority_pkts.append(pkt)

	for ppkt: PackedByteArray in priority_pkts:
		var was_closing: bool = _state == State.CLOSING
		_handle_inbound_packet(ppkt)
		if _peer != active_peer:
			return
		if not was_closing and (_state == State.CLOSING or _state == State.DISCONNECTED):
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
		if _peer != active_peer:
			return
		if not was_closing_c and (_state == State.CLOSING or _state == State.DISCONNECTED):
			return

	if _deferred_chunk_head >= _deferred_chunk_packets.size():
		_clear_deferred_chunks()
	elif _deferred_chunk_head >= 32 and _deferred_chunk_head * 2 >= _deferred_chunk_packets.size():
		_deferred_chunk_packets = _deferred_chunk_packets.slice(_deferred_chunk_head)
		_deferred_chunk_head = 0


func send_move(target_x: int, target_y: int) -> bool:
	if not is_connected_ready():
		return false
	var enc: MsgPack.EncodeResult = ProtocolCodec.make_player_move(_seq, target_x, target_y)
	if not enc.ok:
		protocol_error.emit(enc.error)
		return false
	if not _send_frame(enc.bytes):
		return false
	_seq += 1
	return true


func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
	if not is_connected_ready():
		return false
	var enc: MsgPack.EncodeResult = ProtocolCodec.make_tile_action(_seq, action, x, y, slot_index)
	if not enc.ok:
		protocol_error.emit(enc.error)
		return false
	if not _send_frame(enc.bytes):
		return false
	_seq += 1
	return true


func send_ping() -> bool:
	if not is_connected_ready():
		return false
	var now_ms: int = Time.get_ticks_msec()
	var enc: MsgPack.EncodeResult = ProtocolCodec.make_ping(now_ms)
	if not enc.ok:
		protocol_error.emit(enc.error)
		return false
	if not _send_frame(enc.bytes):
		return false
	if not _pending_pong:
		_pending_pong = true
		_ping_sent_ms = now_ms
	return true


func send_say_chat(text: String) -> bool:
	if not is_connected_ready():
		return false
	var enc: MsgPack.EncodeResult = ProtocolCodec.make_say_chat(text)
	if not enc.ok:
		protocol_error.emit(enc.error)
		return false
	return _send_frame(enc.bytes)


func send_social_cmd(op: String, bond_type: String = "", target: String = "") -> bool:
	if not is_connected_ready():
		return false
	var enc: MsgPack.EncodeResult = ProtocolCodec.make_social_cmd(op, bond_type, target)
	if not enc.ok:
		protocol_error.emit(enc.error)
		return false
	return _send_frame(enc.bytes)


func send_admin_cmd(raw_command: String) -> bool:
	if not is_connected_ready():
		return false
	var enc: MsgPack.EncodeResult = ProtocolCodec.make_admin_cmd(raw_command)
	if not enc.ok:
		protocol_error.emit(enc.error)
		return false
	return _send_frame(enc.bytes)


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
	var res: ProtocolCodec.PacketResult = ProtocolCodec.decode_server_packet(raw)
	if not res.ok:
		protocol_error.emit(res.error)
		return
	match res.tag:
		"auth_result":
			var ok: bool = bool(res.data.get("ok", false))
			auth_received.emit(res.data)
			if ok:
				if _state == State.AUTHENTICATING:
					_state = State.AUTHED
					_state_entered_ms = Time.get_ticks_msec()
			else:
				disconnect_from_server("auth_rejected")
		"welcome":
			if _state != State.AUTHED:
				protocol_error.emit("unexpected_welcome_state:%d" % int(_state))
				disconnect_from_server("unexpected_welcome")
				return
			_state = State.READY
			_state_entered_ms = Time.get_ticks_msec()
			welcome_received.emit(res.data)
		"chunk_delta":
			chunk_delta_received.emit(res.data)
		"entity_delta":
			entity_delta_received.emit(res.data)
		"stats_update":
			stats_received.emit(res.data)
		"death_summary":
			death_received.emit(res.data)
		"soul_awaken":
			soul_awaken_received.emit(res.data)
		"social_invite":
			social_invite_received.emit(res.data)
		"social_update":
			social_update_received.emit(res.data)
		"chat_event":
			chat_event_received.emit(res.data)
		"admin_resp":
			admin_resp_received.emit(res.data)
		"vog_state":
			vog_state_received.emit(res.data)
		"pong":
			_pending_pong = false
			pong_received.emit(res.data)
		_:
			pass
