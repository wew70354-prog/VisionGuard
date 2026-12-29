class_name VisionRenderer
extends Node2D
## 把一筆掃描資料畫成視野遮蔽：光達每個角度的回波點連起來就是可視範圍，
## 其餘區域（被擋住的、超出量程的、背後 120° 盲區）蓋上霧。
## 輸入格式同實機 JSON：{ts, angle_min, angle_step, ranges}，角度單位度、距離單位 mm。

## 每處理完一筆掃描發出：光達位置、每個角度的可視邊界、該角度是否有回波（1/0）
signal processed(origin: Vector2, edge: PackedVector2Array, valid: PackedByteArray)

const MM_PER_PX := 10.0
const FAR_PX := 5000.0  # 霧延伸到畫面外的距離
const BLIND_SEGMENTS := 24

@export var sensor: Node2D
@export var range_max_mm := 5600.0
@export var fog_color := Color(0.02, 0.03, 0.05, 0.72)
@export var visible_color := Color(0.35, 0.8, 1.0, 0.07)
@export var point_color := Color(1.0, 0.36, 0.24)
@export var fog_opaque := false:
	set(v):
		fog_opaque = v
		queue_redraw()
@export var show_points := true:
	set(v):
		show_points = v
		queue_redraw()

var _origin := Vector2.ZERO
var _edge := PackedVector2Array()  # 每個角度的可視邊界（沒回波時取最大量程）
var _far := PackedVector2Array()
var _hits := PackedVector2Array()  # 有回波的點
var _valid := PackedByteArray()
var _blind_from := 0.0
var _blind_sweep := 0.0


func on_scan(scan: Dictionary) -> void:
	if sensor == null:
		return
	var ranges = scan["ranges"]
	var n: int = ranges.size()
	if n < 2:
		return
	var a0 := deg_to_rad(float(scan["angle_min"]))
	var step := deg_to_rad(float(scan["angle_step"]))
	var rot := sensor.global_rotation
	_origin = sensor.global_position
	_edge.resize(n)
	_far.resize(n)
	_valid.resize(n)
	_hits.clear()
	for i in n:
		var r_mm := _filled_range(ranges, i)
		var dir := Vector2.from_angle(rot - (a0 + step * i))
		_valid[i] = 1 if r_mm > 0.0 else 0
		if r_mm > 0.0:
			_hits.append(_origin + dir * (r_mm / MM_PER_PX))
		else:
			r_mm = range_max_mm  # 沒有回波 = 量程內都沒擋到
		_edge[i] = _origin + dir * (r_mm / MM_PER_PX)
		_far[i] = _origin + dir * FAR_PX
	# 從最後一個角度繼續繞回第一個角度，中間就是背後的盲區
	_blind_from = rot - (a0 + step * (n - 1))
	_blind_sweep = TAU - step * (n - 1)
	queue_redraw()
	processed.emit(_origin, _edge, _valid)


## 前處理：單一個無效點夾在兩個有效點中間，視為雜訊，用左右平均補上，避免霧被戳出一條縫。
func _filled_range(ranges, i: int) -> float:
	var r := float(ranges[i])
	if r > 0.0 or i == 0 or i == ranges.size() - 1:
		return r
	var left := float(ranges[i - 1])
	var right := float(ranges[i + 1])
	if left > 0.0 and right > 0.0:
		return (left + right) * 0.5
	return r


func _draw() -> void:
	var n := _edge.size()
	if n < 2:
		return
	var fog := fog_color
	if fog_opaque:
		fog.a = 1.0
	var ci := get_canvas_item()

	# 可視範圍：以光達為中心的扇形三角網
	var pts := PackedVector2Array([_origin])
	pts.append_array(_edge)
	var idx := PackedInt32Array()
	for i in n - 1:
		idx.append_array([0, i + 1, i + 2])
	RenderingServer.canvas_item_add_triangle_array(ci, idx, pts, _colors(pts.size(), visible_color))

	# 被擋住的霧：每兩條相鄰射線之間，從回波點延伸到遠方的四邊形
	pts = PackedVector2Array()
	idx = PackedInt32Array()
	for i in n - 1:
		var b := pts.size()
		pts.append_array([_edge[i], _edge[i + 1], _far[i + 1], _far[i]])
		idx.append_array([b, b + 1, b + 2, b, b + 2, b + 3])
	# 背後盲區
	var c := pts.size()
	pts.append(_origin)
	for k in BLIND_SEGMENTS + 1:
		pts.append(_origin + Vector2.from_angle(_blind_from - _blind_sweep * k / BLIND_SEGMENTS) * FAR_PX)
		if k > 0:
			idx.append_array([c, c + k, c + k + 1])
	RenderingServer.canvas_item_add_triangle_array(ci, idx, pts, _colors(pts.size(), fog))

	if show_points:
		for p in _hits:
			draw_rect(Rect2(p - Vector2(1.5, 1.5), Vector2(3, 3)), point_color)


func _colors(count: int, c: Color) -> PackedColorArray:
	var arr := PackedColorArray()
	arr.resize(count)
	arr.fill(c)
	return arr
