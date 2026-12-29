class_name TrackRenderer
extends Node2D
## 畫樹莓派送來的停留追蹤結果（lidar_server.py 訊息裡的 tracks／dwell_limit／events 欄位）：
## 黃圈 = 追蹤中，外圈進度弧 = 停留秒數 / 警報秒數；紅圈閃爍 = 已警報。
## 訊息沒有這些欄位（模擬模式、樹莓派沒有背景檔）就不畫。
## events 每筆都會重送最近 10 個，這裡用 kind + track_id + ts 去重，畫面跳幀也不會漏掉警報。

const MM_PER_PX := 10.0
const STALE_MSEC := 1500  # 超過這麼久沒收到資料（斷線）就清掉畫面上的人
const MIN_RADIUS_MM := 150.0
const KEEP_EVENTS := 5

@export var sensor: Node2D
@export var tracking_color := Color(1.0, 0.8, 0.2)
@export var alert_color := Color(1.0, 0.22, 0.2)

var enabled := false  # 樹莓派有沒有在送追蹤資料
var dwell_limit := 30.0
var _tracks: Array = []
var _events: Array = []  # 最近的事件，新的在前
var _seen := {}
var _last_msec := 0
var _font := SystemFont.new()


func _ready() -> void:
	_font.font_names = PackedStringArray(["Microsoft JhengHei UI", "Microsoft JhengHei", "PingFang TC", "Noto Sans CJK TC", "Noto Sans TC"])


func on_scan(scan: Dictionary) -> void:
	_last_msec = Time.get_ticks_msec()
	enabled = scan.has("tracks")
	if not enabled:
		_tracks = []
		queue_redraw()
		return
	dwell_limit = float(scan.get("dwell_limit", 30.0))
	_tracks = scan["tracks"]
	var events: Array = scan.get("events", [])
	if _seen.size() > 500:  # 去重表只需要記得目前還會重送的事件
		_seen.clear()
		for e in events:
			_seen[_event_key(e)] = true
	for e in events:
		var key := _event_key(e)
		if not _seen.has(key):
			_seen[key] = true
			_events.push_front(e)
	if _events.size() > KEEP_EVENTS:
		_events.resize(KEEP_EVENTS)
	queue_redraw()


func clear() -> void:
	enabled = false
	_tracks = []
	_events = []
	_seen = {}
	queue_redraw()


func alert_count() -> int:
	var n := 0
	for t in _tracks:
		if t["alerted"]:
			n += 1
	return n


func summary() -> String:
	if not enabled:
		return "追蹤：未啟用（樹莓派沒有背景檔，或背景和光達不符）"
	return "追蹤 %d 個｜已警報 %d 個｜停留 %.0f 秒警報" % [_tracks.size(), alert_count(), dwell_limit]


## 最久的那個已警報物體，給橫幅用；沒有就回傳空字典。
func top_alert() -> Dictionary:
	var best := {}
	for t in _tracks:
		if t["alerted"] and (best.is_empty() or float(t["dwell_s"]) > float(best["dwell_s"])):
			best = t
	return best


func event_lines() -> String:
	var lines := PackedStringArray()
	for e in _events:
		var where := "%.2f m @ %+.0f°" % [float(e["distance_mm"]) / 1000.0, float(e["angle_deg"])]
		if e["kind"] == "alert":
			lines.append("%s　警報　#%d　%s　停留 %.0f 秒" % [_clock(e["ts"]), int(e["track_id"]), where, float(e["dwell_s"])])
		else:
			lines.append("%s　解除　#%d　共停留 %.0f 秒" % [_clock(e["ts"]), int(e["track_id"]), float(e["dwell_s"])])
	return "\n".join(lines)


func _process(_delta: float) -> void:
	if not _tracks.is_empty() and Time.get_ticks_msec() - _last_msec > STALE_MSEC:
		_tracks = []
		queue_redraw()
	elif alert_count() > 0:
		queue_redraw()  # 閃爍


func _draw() -> void:
	if sensor == null:
		return
	var origin := sensor.global_position
	var rot := sensor.global_rotation
	var blink := 0.5 + 0.5 * sin(Time.get_ticks_msec() / 1000.0 * 8.0)
	for t in _tracks:
		# 座標轉換同 VisionRenderer：角度逆時針為正，10 mm = 1 px
		var dir := Vector2.from_angle(rot - deg_to_rad(float(t["angle_deg"])))
		var p := origin + dir * (float(t["distance_mm"]) / MM_PER_PX)
		var r := maxf(float(t["width_mm"]) / 2.0, MIN_RADIUS_MM) / MM_PER_PX
		var alerted: bool = t["alerted"]
		var c := alert_color if alerted else tracking_color
		draw_circle(p, r, Color(c, 0.2 + 0.35 * blink if alerted else 0.2))
		draw_arc(p, r, 0.0, TAU, 40, c, 2.0, true)
		var frac := clampf(float(t["dwell_s"]) / maxf(dwell_limit, 0.1), 0.0, 1.0)
		draw_arc(p, r + 5.0, -PI / 2.0, -PI / 2.0 + TAU * frac, 48, c, 4.0, true)
		var label := "#%d  停留 %.0f 秒" % [int(t["id"]), float(t["dwell_s"])] if alerted \
			else "#%d  %.0f / %.0f 秒" % [int(t["id"]), float(t["dwell_s"]), dwell_limit]
		var at := p + Vector2(r + 10.0, 5.0)
		draw_string_outline(_font, at, label, HORIZONTAL_ALIGNMENT_LEFT, -1, 15, 4, Color(0, 0, 0, 0.85))
		draw_string(_font, at, label, HORIZONTAL_ALIGNMENT_LEFT, -1, 15, c)


func _event_key(e: Dictionary) -> String:
	return "%s/%d/%.3f" % [e["kind"], int(e["track_id"]), float(e["ts"])]


func _clock(ts) -> String:
	var bias: int = Time.get_time_zone_from_system()["bias"]  # 分鐘
	var d := Time.get_time_dict_from_unix_time(int(ts) + bias * 60)
	return "%02d:%02d:%02d" % [d["hour"], d["minute"], d["second"]]
