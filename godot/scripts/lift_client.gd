class_name LiftClient
extends Node
## 連到電腦上的 tools/lift_bridge.py（本機 TCP、JSON Lines），送升降台指令、收事件。
## 指令：send_cmd("up" | "down" | "stop")；事件見 lift_bridge.py 開頭的協定說明。
## 斷線每 2 秒自動重連（寫法比照 tcp_lidar.gd）。

signal event_received(ev: Dictionary)
signal connection_changed(ok: bool)

const RETRY_SEC := 2.0

@export var host := "127.0.0.1"
@export var port := 5006

var _peer := StreamPeerTCP.new()
var _buf := PackedByteArray()
var _retry := 0.0
var _was_connected := false


func is_bridge_connected() -> bool:
	return _peer.get_status() == StreamPeerTCP.STATUS_CONNECTED


func send_cmd(cmd_name: String) -> void:
	if is_bridge_connected():
		_peer.put_data((JSON.stringify({"cmd": cmd_name}) + "\n").to_utf8_buffer())


func _process(delta: float) -> void:
	_peer.poll()
	match _peer.get_status():
		StreamPeerTCP.STATUS_NONE, StreamPeerTCP.STATUS_ERROR:
			_set_connected(false)
			_retry -= delta
			if _retry <= 0.0:
				_retry = RETRY_SEC
				_buf.clear()
				_peer.disconnect_from_host()  # 逾時後會停在 ERROR，不先斷開 connect_to_host 會一直回 ERR_ALREADY_IN_USE
				_peer.connect_to_host(host, port)
		StreamPeerTCP.STATUS_CONNECTED:
			_set_connected(true)
			var n := _peer.get_available_bytes()
			if n > 0:
				var res := _peer.get_partial_data(n)
				if res[0] == OK:
					_buf.append_array(res[1])
				_drain()


func _set_connected(ok: bool) -> void:
	if ok != _was_connected:
		_was_connected = ok
		connection_changed.emit(ok)


## 每一行都要處理（不像光達只取最新一筆）：事件有順序，漏一個流程就卡住。
func _drain() -> void:
	var i := _buf.find(10)  # '\n'
	while i >= 0:
		var line := _buf.slice(0, i).get_string_from_utf8()
		_buf = _buf.slice(i + 1)
		var data = JSON.parse_string(line)
		if data is Dictionary and data.has("event"):
			event_received.emit(data)
		i = _buf.find(10)
