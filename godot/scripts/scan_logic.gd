class_name ScanLogic
extends RefCounted
## 升降台 3D 掃描的換算（純函式，方便測試）。

## 往上掃描時，經過 elapsed_s 秒後光達的高度（m）。latency_s 補償串流與濾波延遲。
## 往上掃描的逾時秒數：實測全程的 1.6 倍＋1 秒，但不低於預設的 8 秒。
static func scan_timeout(full_s: float) -> float:
	return maxf(ScanFlow.SCAN_TIMEOUT_S, full_s * 1.6 + 1.0)


## 歸零（跑一趟全程）的逾時：至少 14 秒，全程較長（例如往上放慢到 17.4 秒）時依全程放寬。
static func homing_timeout(full_s: float) -> float:
	return maxf(ScanFlow.HOMING_TIMEOUT_S, full_s * 1.3 + 2.0)


static func height_at(elapsed_s: float, height_m: float, full_s: float, latency_s: float) -> float:
	return height_m * clampf((elapsed_s - latency_s) / full_s, 0.0, 1.0)


## 由上往下掃描時，經過 elapsed_s 秒後光達的高度（m）：從 height_m（頂）降到 0（底）。
static func height_at_down(elapsed_s: float, height_m: float, full_s: float, latency_s: float) -> float:
	return height_m - height_at(elapsed_s, height_m, full_s, latency_s)


## 一圈掃描 → 光達座標的 3D 點（m）：x 正前方、y 左方、z 高度。
## 角度逆時針為正、0° 為正前方；距離 0（無效）或超過 max_mm 的點略過。
static func scan_points(ranges: Array, angle_min: float, angle_step: float, z: float, max_mm := 4000.0) -> PackedVector3Array:
	var points := PackedVector3Array()
	for i in ranges.size():
		var r := float(ranges[i])
		if r <= 0.0 or r > max_mm:
			continue
		var a := deg_to_rad(angle_min + angle_step * i)
		var m := r / 1000.0
		points.append(Vector3(m * cos(a), m * sin(a), z))
	return points
