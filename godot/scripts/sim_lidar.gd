class_name SimLidar
extends Node2D
## 模擬 Hokuyo URG-04LX-UG01：240°、683 點、20–5600 mm、約 10 Hz。
## 輸出格式與實機 JSON 相同：{ts, angle_min, angle_step, ranges}（角度：度，距離：mm，0 = 無效）。
## 之後換成網路資料來源時，只要發出同樣格式的 scan_ready，渲染端不用改。

signal scan_ready(scan: Dictionary)

const MM_PER_PX := 10.0  # 1 px = 1 cm

@export var steps := 683
@export var angle_step_deg := 360.0 / 1024.0  # URG-04LX 角解析度約 0.352°
@export var range_min_mm := 20.0
@export var range_max_mm := 5600.0
@export var scan_hz := 10.0
@export var noise_enabled := true
@export var noise_mm := 10.0  # 距離雜訊標準差
@export var dropout_rate := 0.005  # 隨機掉點比例

var _accum := 0.0
var _rng := RandomNumberGenerator.new()


func _physics_process(delta: float) -> void:
	_accum += delta
	var period := 1.0 / scan_hz
	if _accum < period:
		return
	_accum = minf(_accum - period, period)
	scan_ready.emit(_scan())


func _scan() -> Dictionary:
	var space := get_world_2d().direct_space_state
	var origin := global_position
	var step := deg_to_rad(angle_step_deg)
	var a0 := -step * (steps - 1) / 2.0
	var max_px := range_max_mm / MM_PER_PX
	var query := PhysicsRayQueryParameters2D.new()
	query.from = origin
	var ranges := PackedInt32Array()
	ranges.resize(steps)
	for i in steps:
		# 雷達角度逆時針為正，Godot 的 y 軸朝下，所以畫面角度要取負號
		var dir := Vector2.from_angle(global_rotation - (a0 + step * i))
		query.to = origin + dir * max_px
		var hit := space.intersect_ray(query)
		var r := 0
		if not hit.is_empty():
			var d_mm: float = origin.distance_to(hit["position"]) * MM_PER_PX
			if noise_enabled:
				d_mm += _rng.randfn(0.0, noise_mm)
				if _rng.randf() < dropout_rate:
					d_mm = 0.0
			if d_mm >= range_min_mm and d_mm <= range_max_mm:
				r = roundi(d_mm)
		ranges[i] = r
	return {
		"ts": Time.get_unix_time_from_system(),
		"angle_min": rad_to_deg(a0),
		"angle_step": angle_step_deg,
		"ranges": ranges,
	}


func _draw() -> void:
	var accent := Color(1.0, 0.75, 0.2)
	draw_circle(Vector2.ZERO, 9.0, Color(0.1, 0.1, 0.12))
	draw_arc(Vector2.ZERO, 9.0, 0.0, TAU, 24, accent, 2.0)
	draw_line(Vector2.ZERO, Vector2(18, 0), accent, 2.0)
