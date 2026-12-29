class_name TcpLidar
extends Node
## 連到樹莓派的 lidar_server.py，讀 JSON Lines，每收到一筆就發出 scan_ready（格式同 SimLidar）。
## 斷線或 3 秒沒收到資料會自動重連。

signal scan_ready(scan: Dictionary)

const RETRY_SEC := 2.0
const SILENCE_SEC := 3.0
const MAX_BUFFER := 1 << 20

@export var host := "127.0.0.1"  # 接樹莓派時改成樹莓派的 IP
@export var port := 5005
@export var active := false:
	set(v):
		active = v
		_reset()

var _peer := StreamPeerTCP.new()
var _buf := PackedByteArray()
var _retry := 0.0
var _silence := 0.0


func status_text() -> String:
	var where := "%s:%d" % [host, port]
	match _peer.get_status():
		StreamPeerTCP.STATUS_CONNECTED:
			return "%s 已連線" % where
		StreamPeerTCP.STATUS_CONNECTING:
			return "%s 連線中…" % where
		_:
			return "%s 連不上，%.0f 秒後重試" % [where, maxf(_retry, 0.0)]


func _process(delta: float) -> void:
	if not active:
		return
	_peer.poll()
	match _peer.get_status():
		StreamPeerTCP.STATUS_NONE, StreamPeerTCP.STATUS_ERROR:
			_retry -= delta
			if _retry <= 0.0:
				_retry = RETRY_SEC
				_silence = 0.0
				_buf.clear()
				# 連線逾時後會停在 STATUS_ERROR，不先斷開的話 connect_to_host 會一直回 ERR_ALREADY_IN_USE
				_peer.disconnect_from_host()
				# 主機名稱（如 651d.local）只解析 IPv4，server 只聽 IPv4
				var addr := host
				if not addr.is_valid_ip_address():
					addr = IP.resolve_hostname(host, IP.TYPE_IPV4)
				if not addr.is_empty():
					_peer.connect_to_host(addr, port)
		StreamPeerTCP.STATUS_CONNECTED:
			var n := _peer.get_available_bytes()
			if n > 0:
				var res := _peer.get_partial_data(n)
				if res[0] == OK:
					_buf.append_array(res[1])
					_silence = 0.0
				_drain()
			else:
				_silence += delta
				if _silence > SILENCE_SEC:
					_reset()


## 只處理最新一筆完整資料，畫面落後時直接丟掉舊的，避免延遲越積越多。
func _drain() -> void:
	var latest := PackedByteArray()
	var i := _buf.find(10)  # '\n'
	while i >= 0:
		latest = _buf.slice(0, i)
		_buf = _buf.slice(i + 1)
		i = _buf.find(10)
	if _buf.size() > MAX_BUFFER:
		_buf.clear()
	if latest.is_empty():
		return
	var data = JSON.parse_string(latest.get_string_from_utf8())
	if data is Dictionary and data.has("ranges"):
		scan_ready.emit(data)


func _reset() -> void:
	_peer.disconnect_from_host()
	_buf.clear()
	_retry = 0.0
	_silence = 0.0
