class_name WSClient
extends Node
## Native WebSocketPeer client enforcing 64 KiB frame cap and AuthLogin -> WelcomeSnapshot state machine.

const MAX_WS_FRAME_BYTES: int = 65536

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
var _connecting: bool = false
var _connected: bool = false
var _welcomed: bool = false
var _closing: bool = false
var _auth_sent: bool = false
var _pending_identifier: String = ""
var _pending_key: String = ""
var _pending_data_version: int = 441
var _seq: int = 1


func connect_to_server(url: String, identifier: String, key: String, data_version: int = 441) -> int:
	if _peer.get_ready_state() != WebSocketPeer.STATE_CLOSED:
		_peer.close(1000, "reconnect")
	_peer = WebSocketPeer.new()
	_peer.inbound_buffer_size = MAX_WS_FRAME_BYTES * 2
	_peer.outbound_buffer_size = MAX_WS_FRAME_BYTES * 2
	_pending_identifier = identifier
	_pending_key = key
	_pending_data_version = data_version
	_connecting = true
	_connected = false
	_welcomed = false
	_closing = false
	_auth_sent = false
	_seq = 1
	var err: int = _peer.connect_to_url(url)
	if err != OK:
		_connecting = false
		protocol_error.emit("connect_failed:%d" % err)
	return err


func disconnect_from_server() -> void:
	_connecting = false
	_welcomed = false
	if _peer.get_ready_state() != WebSocketPeer.STATE_CLOSED:
		_closing = true
		_peer.close(1000, "client_exit")
	else:
		_connected = false
		_closing = false


func is_connected_ready() -> bool:
	return _connected and _welcomed and not _closing and _peer.get_ready_state() == WebSocketPeer.STATE_OPEN


func poll_network() -> void:
	if not _connecting and not _connected and not _closing:
		return
	_peer.poll()
	var st: WebSocketPeer.State = _peer.get_ready_state()
	if st == WebSocketPeer.STATE_OPEN:
		if not _connected:
			_connected = true
			_connecting = false
		if not _auth_sent and not _closing:
			_auth_sent = true
			var enc: MsgPack.EncodeResult = ProtocolCodec.make_auth_login(
				_pending_identifier, _pending_key, _pending_data_version
			)
			if enc.ok:
				_send_frame(enc.bytes)
			else:
				protocol_error.emit(enc.error)
		_drain_inbound_packets()
	elif st == WebSocketPeer.STATE_CLOSING:
		_drain_inbound_packets()
	elif st == WebSocketPeer.STATE_CLOSED:
		_drain_inbound_packets()
		var code: int = _peer.get_close_code()
		var reason: String = _peer.get_close_reason()
		_connecting = false
		_connected = false
		_welcomed = false
		_closing = false
		disconnected.emit("%d:%s" % [code, reason])


func _drain_inbound_packets() -> void:
	while _peer.get_available_packet_count() > 0:
		var pkt: PackedByteArray = _peer.get_packet()
		if pkt.size() > MAX_WS_FRAME_BYTES:
			protocol_error.emit("inbound_frame_exceeds_64kib")
			disconnect_from_server()
			return
		_handle_inbound_packet(pkt)


func send_move(target_x: int, target_y: int) -> bool:
	if not is_connected_ready():
		return false
	var enc: MsgPack.EncodeResult = ProtocolCodec.make_player_move(_seq, target_x, target_y)
	_seq += 1
	if not enc.ok:
		protocol_error.emit(enc.error)
		return false
	return _send_frame(enc.bytes)


func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
	if not is_connected_ready():
		return false
	var enc: MsgPack.EncodeResult = ProtocolCodec.make_tile_action(_seq, action, x, y, slot_index)
	_seq += 1
	if not enc.ok:
		protocol_error.emit(enc.error)
		return false
	return _send_frame(enc.bytes)


func send_ping() -> bool:
	if not is_connected_ready():
		return false
	var enc: MsgPack.EncodeResult = ProtocolCodec.make_ping(Time.get_ticks_msec())
	if not enc.ok:
		return false
	return _send_frame(enc.bytes)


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
	return _peer.send(raw, WebSocketPeer.WRITE_MODE_BINARY) == OK


func _handle_inbound_packet(raw: PackedByteArray) -> void:
	var res: ProtocolCodec.PacketResult = ProtocolCodec.decode_server_packet(raw)
	if not res.ok:
		protocol_error.emit(res.error)
		return
	match res.tag:
		"auth_result":
			auth_received.emit(res.data)
		"welcome":
			_welcomed = true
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
			pong_received.emit(res.data)
		_:
			pass
