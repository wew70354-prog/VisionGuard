extends SceneTree
## 升降台 3D 掃描的純邏輯測試。執行（PowerShell）：
## & "%USERPROFILE%\Downloads\Godot_v4.7.2-stable_win64.exe\Godot_v4.7.2-stable_win64_console.exe" --headless --path godot --script tests/run_tests.gd
## 全過會印 ALL PASSED、結束碼 0。

var _failed := 0
var _completed := 0  # 跑完的測試函式數；函式中途遇到腳本錯誤會少算，不能因此誤判全過
const EXPECTED_SECTIONS := 4
var _Logic = load("res://scripts/scan_logic.gd")
var _Flow = load("res://scripts/scan_flow.gd")
var _Cloud = load("res://scripts/scan_cloud_3d.gd")


func _init() -> void:
	if _Logic == null or _Flow == null or _Cloud == null:
		print("FAIL 載入不到 scan_logic.gd／scan_flow.gd／scan_cloud_3d.gd")
		quit(1)
		return
	_test_height_at()
	_test_scan_points()
	_test_flow()
	_test_cloud()
	if _completed != EXPECTED_SECTIONS:
		_failed += 1
		print("FAIL 只有 %d／%d 組測試跑完（中途有腳本錯誤）" % [_completed, EXPECTED_SECTIONS])
	if _failed == 0:
		print("ALL PASSED")
	else:
		print("FAILED: %d" % _failed)
	quit(1 if _failed > 0 else 0)


func _check(name: String, cond: bool) -> void:
	if not cond:
		_failed += 1
		print("FAIL %s" % name)


func _near(a: float, b: float) -> bool:
	return absf(a - b) < 1e-6


func _eq(a: Array, b: Array) -> bool:
	if a.size() != b.size():
		return false
	for i in a.size():
		if a[i] != b[i]:
			return false
	return true


func _test_height_at() -> void:
	_check("scan_timeout 全速 4.5 秒維持原本 8 秒", is_equal_approx(_Logic.scan_timeout(4.5), 8.2) or _Logic.scan_timeout(4.5) >= 8.0)
	_check("scan_timeout 全程 18 秒要放寬到 18 秒以上", _Logic.scan_timeout(18.0) > 18.0 + 5.0)
	_check("scan_timeout 全程 18 秒 = 29.8", is_equal_approx(_Logic.scan_timeout(18.0), 29.8))
	_check("height_at 還沒動 = 0", _Logic.height_at(0.0, 0.6, 4.5, 0.2) == 0.0)
	_check("height_at 中間", _near(_Logic.height_at(2.45, 0.6, 4.5, 0.2), 0.3))
	_check("height_at 超過全程夾在上限", _Logic.height_at(99.0, 0.6, 4.5, 0.2) == 0.6)
	_check("height_at 負時間夾在 0", _Logic.height_at(-1.0, 0.6, 4.5, 0.2) == 0.0)
	_check("height_at_down 還沒動 = 頂", _Logic.height_at_down(0.0, 1.15, 6.5, 0.2) == 1.15)
	_check("height_at_down 中間", _near(_Logic.height_at_down(3.45, 1.15, 6.5, 0.2), 0.575))
	_check("height_at_down 超過全程夾在 0", _Logic.height_at_down(99.0, 1.15, 6.5, 0.2) == 0.0)
	_check("height_at_down 負時間夾在頂", _Logic.height_at_down(-1.0, 1.15, 6.5, 0.2) == 1.15)
	_completed += 1


func _test_scan_points() -> void:
	var p: PackedVector3Array = _Logic.scan_points([1000], 0.0, 0.35, 0.5)
	_check("scan_points 正前方 1 m", p.size() == 1 and _near(p[0].x, 1.0) and _near(p[0].y, 0.0) and _near(p[0].z, 0.5))
	p = _Logic.scan_points([1000], 90.0, 0.35, 0.0)
	_check("scan_points 90 度在左邊", p.size() == 1 and _near(p[0].x, 0.0) and _near(p[0].y, 1.0))
	p = _Logic.scan_points([0, 5000, 2000], 0.0, 0.35, 0.0)
	_check("scan_points 略過 0 與超出範圍", p.size() == 1)
	p = _Logic.scan_points([1000, 1000], 10.0, 5.0, 0.0)
	_check("scan_points 第二點角度 = angle_min + angle_step",
		p.size() == 2 and _near(p[1].y, sin(deg_to_rad(15.0))) and _near(p[1].x, cos(deg_to_rad(15.0))))
	p = _Logic.scan_points([4000], 0.0, 0.35, 0.0)
	_check("scan_points 剛好 4000 mm 保留", p.size() == 1)
	_completed += 1


func _flow_scanning(now_scan := 10.0):
	## 回傳已進入 SCANNING 的流程（歸零結束於 now_scan）
	var f = _Flow.new()
	f.start(0.0)
	f.on_event({"event": "stopped"}, now_scan)
	return f


func _test_flow() -> void:
	var f = _Flow.new()
	_check("flow 一開始是 IDLE", f.state == _Flow.State.IDLE)
	_check("flow_start_from_idle_sends_down", _eq(f.start(0.0), ["down"]) and f.state == _Flow.State.HOMING and f.reason == "")
	_check("flow_start_ignored_while_running", _eq(f.start(1.0), []) and f.state == _Flow.State.HOMING)

	f = _Flow.new()
	f.start(0.0)
	_check("flow 歸零時的 moving down 不動作", _eq(f.on_event({"event": "moving", "dir": "down"}, 1.0), []) and f.state == _Flow.State.HOMING)
	var cmds = f.on_event({"event": "stopped"}, 10.0)
	_check("flow_homing_stopped_sends_up", _eq(cmds, ["up"]) and f.state == _Flow.State.SCANNING and f.scan_t0 == -1.0)

	f = _flow_scanning(10.0)
	_check("flow 還沒 moving up 前 elapsed = 0", f.elapsed(12.0) == 0.0)
	f.on_event({"event": "moving", "dir": "up"}, 20.0)
	_check("flow_moving_up_sets_t0_and_elapsed", f.scan_t0 == 20.0 and _near(f.elapsed(22.5), 2.5))

	f = _flow_scanning(10.0)
	f.on_event({"event": "moving", "dir": "up"}, 20.0)
	_check("flow_scan_done_stays_on_top_no_command", _eq(f.on_event({"event": "stopped"}, 25.0), []) and f.state == _Flow.State.DONE)
	_check("flow_done_ignores_lidar_silence", _eq(f.tick(60.0, 10.0), []) and f.state == _Flow.State.DONE)
	_check("flow_rescan_from_top_homes_first", _eq(f.start(70.0, "top"), ["down"]) and f.state == _Flow.State.HOMING and f.scan_t0 == -1.0 and f.reason == "")

	f = _flow_scanning(10.0)
	_check("flow_stop_mid_scan_sends_stop_and_idle",
		_eq(f.stop("使用者停止"), ["stop"]) and f.state == _Flow.State.IDLE and f.reason == "使用者停止")
	_check("flow 已經 IDLE 再 stop 不送指令", _eq(f.stop("x"), []))

	f = _Flow.new()
	f.start(0.0)
	_check("flow_error_event_aborts_with_reason",
		_eq(f.on_event({"event": "error", "msg": "busy"}, 1.0), ["stop"]) and f.state == _Flow.State.IDLE and f.reason == "busy")

	f = _Flow.new()
	_check("flow IDLE 時收到 stopped／error 都忽略",
		_eq(f.on_event({"event": "stopped"}, 1.0), []) and _eq(f.on_event({"event": "error", "msg": "x"}, 1.0), []) and f.state == _Flow.State.IDLE)

	f = _Flow.new()
	f.start(0.0)
	_check("flow 歸零 13.9 秒還沒逾時", _eq(f.tick(13.9, 0.0), []))
	_check("flow_homing_timeout", _eq(f.tick(14.1, 0.0), ["stop"]) and f.state == _Flow.State.IDLE and f.reason != "")

	f = _Flow.new()
	f.start(0.0)
	_check("flow_lidar_silence_ignored_while_homing", _eq(f.tick(5.0, 10.0), []) and f.state == _Flow.State.HOMING)
	f = _flow_scanning(10.0)
	_check("flow_lidar_silence_aborts_while_scanning", _eq(f.tick(11.0, 3.1), ["stop"]) and f.state == _Flow.State.IDLE and f.reason != "")

	f = _flow_scanning(10.0)
	_check("flow 掃描 7.9 秒還沒逾時", _eq(f.tick(17.9, 0.0), []))
	_check("flow_scanning_timeout", _eq(f.tick(18.1, 0.0), ["stop"]) and f.state == _Flow.State.IDLE)

	f = _Flow.new()
	_check("flow_start_known_bottom_skips_homing", _eq(f.start(0.0, "bottom"), ["up"]) and f.state == _Flow.State.SCANNING)
	f.on_event({"event": "moving", "dir": "up"}, 1.0)
	_check("flow 從底部開始也能量到時間", f.scan_t0 == 1.0 and _near(f.elapsed(3.5), 2.5))
	_check("flow 從底部開始的掃描一樣會逾時", _eq(f.tick(8.1, 0.0), ["stop"]) and f.state == _Flow.State.IDLE)
	for pos in ["top", "unknown", ""]:
		f = _Flow.new()
		_check("flow_start_not_at_bottom_homes (%s)" % pos, _eq(f.start(0.0, pos), ["down"]) and f.state == _Flow.State.HOMING)

	f = _flow_scanning(10.0)
	f.scan_timeout_s = 20.0  # 往上放慢（w 50）時全程約 9 秒，逾時要跟著放寬
	_check("flow 放慢後 19.9 秒還沒逾時", _eq(f.tick(29.9, 0.0), []) and f.state == _Flow.State.SCANNING)
	_check("flow 放慢後 20.1 秒才逾時", _eq(f.tick(30.1, 0.0), ["stop"]) and f.state == _Flow.State.IDLE)

	# ---- 由上往下掃（scan_down）：歸零＝升到頂，掃描＝往下 ----
	f = _Flow.new()
	f.scan_down = true
	_check("down_flow 不在頂部先往上歸零", _eq(f.start(0.0, "unknown"), ["up"]) and f.state == _Flow.State.HOMING)
	_check("down_flow 歸零時的 moving up 不動作", _eq(f.on_event({"event": "moving", "dir": "up"}, 1.0), []) and f.state == _Flow.State.HOMING and f.scan_t0 == -1.0)
	_check("down_flow 到頂後送 down 開始掃", _eq(f.on_event({"event": "stopped"}, 6.0), ["down"]) and f.state == _Flow.State.SCANNING and f.scan_t0 == -1.0)
	f.on_event({"event": "moving", "dir": "up"}, 6.5)
	_check("down_flow 掃描中 moving up 不算開始", f.scan_t0 == -1.0)
	f.on_event({"event": "moving", "dir": "down"}, 7.0)
	_check("down_flow moving down 才開始計時", f.scan_t0 == 7.0 and _near(f.elapsed(9.5), 2.5))
	_check("down_flow 掃完停在底部、不再送指令", _eq(f.on_event({"event": "stopped"}, 14.0), []) and f.state == _Flow.State.DONE)
	_check("down_flow 重掃位置在底部要先升到頂", _eq(f.start(20.0, "bottom"), ["up"]) and f.state == _Flow.State.HOMING)
	f = _Flow.new()
	f.scan_down = true
	_check("down_flow 已知在頂部跳過歸零直接往下", _eq(f.start(0.0, "top"), ["down"]) and f.state == _Flow.State.SCANNING)
	for pos in ["bottom", "unknown", ""]:
		f = _Flow.new()
		f.scan_down = true
		_check("down_flow 不在頂部要歸零 (%s)" % pos, _eq(f.start(0.0, pos), ["up"]) and f.state == _Flow.State.HOMING)
	f = _Flow.new()
	f.scan_down = true
	f.start(0.0, "top")
	_check("down_flow 掃描逾時會停", _eq(f.tick(8.1, 0.0), ["stop"]) and f.state == _Flow.State.IDLE)
	_completed += 1


func _test_cloud() -> void:
	var cloud = _Cloud.new()
	cloud.add_points(PackedVector3Array([Vector3(1, 0, 0), Vector3(1, 1, 0), Vector3(1, 2, 0)]), 0.0)
	_check("cloud_add_points_counts", cloud.point_count() == 3)
	cloud.add_points(PackedVector3Array([Vector3(2, 0, 0)]), 1.0)
	_check("cloud 兩次累加", cloud.point_count() == 4)
	_check("cloud_color_gradient_differs", cloud.color_at(0) != cloud.color_at(3))
	cloud.clear()
	_check("cloud clear 後 0 點", cloud.point_count() == 0)
	cloud.free()
	_completed += 1
