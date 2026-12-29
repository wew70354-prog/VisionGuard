extends Node2D
## 互動操作與狀態列。

@onready var lidar: SimLidar = $SimLidar
@onready var tcp: TcpLidar = $TcpLidar
@onready var vision: VisionRenderer = $VisionRenderer
@onready var world: Node2D = $World
@onready var info: Label = $HUD/Info
@onready var view_3d_layer: CanvasLayer = $View3DLayer
@onready var view_3d = $View3DLayer/View3D/SubViewport/Space

var _drag: Obstacle = null
var _drag_offset := Vector2.ZERO
var _last_ts := 0.0
var _hz := 0.0
var _status := "等待資料…"
var _tcp_mode := false
var _show_3d := false
var tracks := TrackRenderer.new()  # 樹莓派送來的停留追蹤（黃圈倒數、紅圈警報）
var _events_label := Label.new()
var _banner := Label.new()

# ---- 升降台 3D 掃描（按 L 開始、K 停止；需要先跑 tools/lift_bridge.py）----
@export var lift_height_m := 1.15  # 升降台最低到最高的總行程（m，使用者 2026-12-15 實測）
@export var up_full_s := 4.5  # 往上全程秒數（實測）
@export var down_full_s := 6.5  # 往下全程秒數（由上往下掃時用來換算高度；要和橋接 --down-seconds 一致）
@export var scan_down := false  # false＝由下往上掃（先降到底，預設）；--scan-down 改成由上往下（先升到頂）
@export var latency_s := 0.2  # 光達串流＋濾波延遲，實機用已知高度的箱子校正
var lift := LiftClient.new()
var _flow := ScanFlow.new()
var _lift_label := Label.new()
var _lift_note := ""  # 沒辦法開始時的提示（橋接未連線、光達沒資料…），下次開始時清掉
var _last_scan_s := -100.0
var _lift_pos := "unknown"  # 橋接回報的升降台位置："top"／"bottom"／"unknown"
var _auto_scan := false


func _ready() -> void:
	# 預設字型沒有中文字，改用系統字型（Windows / macOS / Linux 依序嘗試）
	var font := SystemFont.new()
	font.font_names = PackedStringArray(["Microsoft JhengHei UI", "Microsoft JhengHei", "PingFang TC", "Noto Sans CJK TC", "Noto Sans TC"])
	info.add_theme_font_override("font", font)
	info.add_theme_font_size_override("font_size", 15)
	_setup_tracking(font)
	_setup_lift(font)
	view_3d.setup(world, vision, lidar)
	_export_layout()
	# 命令列加上 -- --tcp 會直接以 TCP 模式啟動，-- --3d 直接開 3D 視圖
	# -- --host=192.168.x.x 指定樹莓派 IP（不用到 TcpLidar 節點改 host），-- --port=5005 指定 port
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--host="):
			tcp.host = arg.get_slice("=", 1)
		elif arg.begins_with("--port="):
			tcp.port = int(arg.get_slice("=", 1))
		elif arg.begins_with("--lift-height="):
			lift_height_m = float(arg.get_slice("=", 1))
		elif arg.begins_with("--up-full="):
			up_full_s = float(arg.get_slice("=", 1))  # 往上全程秒數；橋接 --up-speed 調慢後要跟著改
		elif arg.begins_with("--down-full="):
			down_full_s = float(arg.get_slice("=", 1))  # 往下全程秒數（由上往下掃時用）
		elif arg == "--scan-down":
			scan_down = true  # 由上往下掃：先升到頂，再往下掃
		elif arg == "--scan-up":
			scan_down = false  # 由下往上掃：先降到底，再往上掃（預設）
		elif arg.begins_with("--latency="):
			latency_s = float(arg.get_slice("=", 1))
		elif arg == "--auto-scan":
			_auto_scan = true  # 連上橋接與光達後自動開始一次掃描（截圖驗證用）
		elif arg.begins_with("--screenshot="):
			# -- --screenshot=out.png[@秒數]：等幾秒（預設 8）後存下畫面並結束，報告截圖與自動檢查用
			var spec := arg.get_slice("=", 1)
			var wait := float(spec.get_slice("@", 1)) if "@" in spec else 8.0
			_screenshot_later(spec.get_slice("@", 0), wait)
	_set_tcp_mode("--tcp" in OS.get_cmdline_user_args())
	_set_3d("--3d" in OS.get_cmdline_user_args())


func _process(delta: float) -> void:
	var turn := float(Input.is_key_pressed(KEY_E)) - float(Input.is_key_pressed(KEY_Q))
	lidar.rotation += turn * 1.5 * delta
	var mode := "TCP 模式（%s）" % tcp.status_text() if _tcp_mode else "模擬模式｜雜訊 %s｜行人 %s" % [
		"開" if lidar.noise_enabled else "關",
		"暫停" if _walkers_paused() else "移動中",
	]
	var mouse_help := "3D：左鍵拖曳旋轉　右鍵拖曳平移　滾輪縮放" if _show_3d else "左鍵拖曳障礙物　右鍵移動光達"
	if _tcp_mode:
		mode += "｜" + tracks.summary()
	_update_tracking_hud()
	_tick_lift()
	info.text = "VisionGuard（1 格 = 1 m）　%s\n%s｜光達高度 %.2f m｜霧 %s\n%s　Q/E 旋轉　[ ] 高度　F 霧　N 雜訊　P 掃描點　空白鍵 暫停行人　M 模擬／TCP　V 2D／3D" % [
		_status,
		mode,
		Obstacle.scan_height,
		"全遮（實機視角）" if vision.fog_opaque else "半透明（除錯視角）",
		mouse_help,
	]


func _set_3d(on: bool) -> void:
	_show_3d = on
	view_3d_layer.visible = on
	view_3d.set_active(on)
	if _drag:
		_drag.set_physics_process(true)
		_drag = null


## TCP 模式：停掉虛擬光達、改收網路資料，並隱藏全部模擬用的障礙物（牆、機櫃、桌椅、行人），
## 畫面只留光達實際掃到的東西；切回模擬模式會全部恢復。
func _set_tcp_mode(on: bool) -> void:
	_tcp_mode = on
	lidar.set_physics_process(not on)
	tcp.active = on
	tracks.clear()
	for o in _obstacles():
		o.visible = not on
	_last_ts = 0.0
	_hz = 0.0
	_status = "等待資料…"


## ---- 升降台 3D 掃描 ----
func _setup_lift(font: Font) -> void:
	add_child(lift)
	lift.event_received.connect(_on_lift_event)
	tcp.scan_ready.connect(_on_lift_scan)
	_lift_label.add_theme_font_override("font", font)
	_lift_label.add_theme_font_size_override("font_size", 16)
	var sb := StyleBoxFlat.new()
	sb.set_content_margin_all(8)
	sb.bg_color = Color(0, 0, 0, 0.6)
	_lift_label.add_theme_stylebox_override("normal", sb)
	_lift_label.position = Vector2(16, 650)
	info.get_parent().add_child(_lift_label)


func _now() -> float:
	return Time.get_ticks_msec() / 1000.0


func _run_lift(cmds: Array[String]) -> void:
	for c in cmds:
		print("[lift] 送出 %s（流程狀態 %d，原因「%s」）" % [c, _flow.state, _flow.reason])  # 寫進 Godot 紀錄檔，查「為什麼停了」用
		lift.send_cmd(c)


func _lift_busy() -> bool:
	return _flow.state in [ScanFlow.State.HOMING, ScanFlow.State.SCANNING]


func _start_lift_scan() -> void:
	if _lift_busy():
		return
	if not lift.is_bridge_connected():
		_lift_note = "橋接未連線（先在電腦執行 tools/lift_bridge.py）"
		return
	if not _tcp_mode or not _show_3d:
		_set_tcp_mode(true)
		_set_3d(true)
		_lift_note = "已切到 TCP＋3D，等光達有資料後再按 L"
		return
	if _now() - _last_scan_s > ScanFlow.LIDAR_SILENCE_S:
		_lift_note = "光達沒有資料（確認樹莓派 lidar_server 在跑）"
		return
	_lift_note = ""
	_flow.scan_down = scan_down
	_flow.scan_timeout_s = ScanLogic.scan_timeout(_scan_full_s())  # 在命令列參數讀完之後才算，--up-full／--down-full 才會生效
	_flow.homing_timeout_s = ScanLogic.homing_timeout(up_full_s if scan_down else down_full_s)  # 歸零跑的是掃描的反方向
	view_3d.clear_lift_cloud()
	view_3d.set_lift_height(lift_height_m if scan_down else 0.0)
	_run_lift(_flow.start(_now(), _lift_pos))  # 已在起點（由上往下＝頂、由下往上＝底）就跳過歸零


## 掃描方向的全程秒數。
func _scan_full_s() -> float:
	return down_full_s if scan_down else up_full_s


## 掃描經過 elapsed_s 秒時光達的高度（m）。
func _scan_z(elapsed_s: float) -> float:
	if scan_down:
		return ScanLogic.height_at_down(elapsed_s, lift_height_m, down_full_s, latency_s)
	return ScanLogic.height_at(elapsed_s, lift_height_m, up_full_s, latency_s)


func _on_lift_event(ev: Dictionary) -> void:
	if ev.has("pos"):
		_lift_pos = str(ev["pos"])
	_run_lift(_flow.on_event(ev, _now()))
	if _flow.state == ScanFlow.State.DONE:
		view_3d.set_lift_height(0.0 if scan_down else lift_height_m)  # 掃完了，光達模型停在終點（由上往下＝底、由下往上＝頂）


func _on_lift_scan(scan: Dictionary) -> void:
	_last_scan_s = _now()
	if _flow.state != ScanFlow.State.SCANNING or _flow.scan_t0 < 0.0:
		return
	var z := _scan_z(_flow.elapsed(_now()))
	var points := ScanLogic.scan_points(scan["ranges"], float(scan["angle_min"]), float(scan["angle_step"]), z)
	view_3d.set_lift_height(z)
	view_3d.add_lift_scan(points, z / lift_height_m)


func _tick_lift() -> void:
	_run_lift(_flow.tick(_now(), _now() - _last_scan_s))
	if _auto_scan and lift.is_bridge_connected() and _now() - _last_scan_s < 1.5:
		_auto_scan = false
		_start_lift_scan()
	_lift_label.text = _lift_text()


func _lift_text() -> String:
	var points: int = view_3d.cloud.point_count()
	match _flow.state:
		ScanFlow.State.HOMING:
			return "升降台：歸零中…（%s）　K 停止" % ("升到頂" if scan_down else "降到底")
		ScanFlow.State.SCANNING:
			if _flow.scan_t0 < 0.0:
				return "升降台：準備往%s掃…　K 停止" % ("下" if scan_down else "上")
			var el := _flow.elapsed(_now())
			return "升降台：掃描中 %.1f / %.1f 秒　高度 %.0f cm　%d 點　K 停止" % [
				el, _scan_full_s(), _scan_z(el) * 100.0, points]
		ScanFlow.State.DONE:
			return "升降台：完成　共 %d 點，停在%s（V 可切 2D，3D 可拖曳旋轉；按 L 會先%s再重掃）" % [
				points, "底部" if scan_down else "頂部", "升到頂" if scan_down else "降到底"]
	if not _lift_note.is_empty():
		return "升降台：" + _lift_note
	if not _flow.reason.is_empty():
		return "升降台：已停止（%s）　L 重新掃描" % _flow.reason
	if not lift.is_bridge_connected():
		return "升降台：橋接未連線（L 掃描、K 停止）"
	return "升降台：就緒（L 掃描、K 停止）"


func _screenshot_later(path: String, wait: float) -> void:
	await get_tree().create_timer(wait).timeout
	await RenderingServer.frame_post_draw
	var err := get_viewport().get_texture().get_image().save_png(path)
	print("[截圖] %s（%s）" % [path, "OK" if err == OK else error_string(err)])
	get_tree().quit()


## 停留追蹤的畫面元件：TrackRenderer 畫在視野遮蔽上面，事件列表在右上，警報橫幅在狀態列下方。
func _setup_tracking(font: Font) -> void:
	tracks.sensor = lidar
	add_child(tracks)
	move_child(tracks, vision.get_index() + 1)
	tcp.scan_ready.connect(tracks.on_scan)
	var hud := info.get_parent()
	for l: Label in [_events_label, _banner]:
		l.add_theme_font_override("font", font)
		l.visible = false
		var sb := StyleBoxFlat.new()
		sb.set_content_margin_all(8)
		l.add_theme_stylebox_override("normal", sb)
		hud.add_child(l)
	_events_label.add_theme_font_size_override("font_size", 14)
	(_events_label.get_theme_stylebox("normal") as StyleBoxFlat).bg_color = Color(0, 0, 0, 0.6)
	_events_label.position = Vector2(890, 84)
	_events_label.size = Vector2(380, 0)
	_banner.add_theme_font_size_override("font_size", 20)
	_banner.add_theme_color_override("font_color", Color.WHITE)
	(_banner.get_theme_stylebox("normal") as StyleBoxFlat).bg_color = Color(0.8, 0.1, 0.1, 0.9)
	_banner.position = Vector2(16, 84)


func _update_tracking_hud() -> void:
	var lines := tracks.event_lines() if _tcp_mode else ""
	_events_label.visible = not lines.is_empty()
	_events_label.text = "最近事件\n" + lines
	var top := tracks.top_alert() if _tcp_mode else {}
	_banner.visible = not top.is_empty()
	if _banner.visible:
		var n := tracks.alert_count()
		_banner.text = "停留警報：#%d 在 %.2f m @ %+.0f°，已停留 %.0f 秒%s" % [
			int(top["id"]), float(top["distance_mm"]) / 1000.0, float(top["angle_deg"]), float(top["dwell_s"]),
			"（共 %d 個）" % n if n > 1 else ""]


func _on_scan(scan: Dictionary) -> void:
	var ts: float = scan["ts"]
	if _last_ts > 0.0 and ts > _last_ts:
		_hz = lerpf(_hz, 1.0 / (ts - _last_ts), 0.2) if _hz > 0.0 else 1.0 / (ts - _last_ts)
	_last_ts = ts
	var ranges = scan["ranges"]
	var valid := 0
	var nearest := INF
	var nearest_i := 0
	for i in ranges.size():
		var r := float(ranges[i])
		if r > 0.0:
			valid += 1
			if r < nearest:
				nearest = r
				nearest_i = i
	var nearest_text := "—"
	if valid > 0:
		var ang := float(scan["angle_min"]) + float(scan["angle_step"]) * nearest_i
		nearest_text = "%.2f m @ %+.0f°" % [nearest / 1000.0, ang]
	_status = "掃描 %.1f Hz｜有效點 %d / %d｜最近障礙 %s" % [_hz, valid, ranges.size(), nearest_text]


func _unhandled_input(event: InputEvent) -> void:
	var mouse := get_global_mouse_position()
	if _show_3d and event is InputEventMouse:
		return  # 3D 視圖的滑鼠操作由 view_3d.gd 處理
	if event is InputEventMouseButton:
		if event.button_index == MOUSE_BUTTON_LEFT:
			if event.pressed:
				_drag = _obstacle_at(mouse)
				if _drag:
					_drag_offset = _drag.global_position - mouse
					_drag.set_physics_process(false)
			elif _drag:
				_drag.set_physics_process(true)
				_drag = null
		elif event.button_index == MOUSE_BUTTON_RIGHT and event.pressed:
			lidar.global_position = mouse
	elif event is InputEventMouseMotion and _drag:
		_drag.global_position = mouse + _drag_offset
	elif event is InputEventKey and event.pressed and not event.echo:
		match event.keycode:
			KEY_F:
				vision.fog_opaque = not vision.fog_opaque
			KEY_N:
				lidar.noise_enabled = not lidar.noise_enabled
			KEY_P:
				vision.show_points = not vision.show_points
			KEY_L:
				_start_lift_scan()
			KEY_K:
				_run_lift(_flow.stop("使用者停止"))
			KEY_M:
				_set_tcp_mode(not _tcp_mode)
			KEY_V:
				_set_3d(not _show_3d)
			KEY_BRACKETLEFT, KEY_BRACKETRIGHT:
				var dh := 0.05 if event.keycode == KEY_BRACKETRIGHT else -0.05
				Obstacle.scan_height = clampf(snappedf(Obstacle.scan_height + dh, 0.05), 0.05, 2.0)
				Obstacle.rebuild_all(get_tree())
				_export_layout()
			KEY_SPACE:
				var pause := not _walkers_paused()
				for o in _obstacles():
					o.patrolling = not pause


## 把場景配置寫到 ../pi/layout.json，Python 假光達讀同一份配置；場景只要在 Godot 裡改。
## 只在用編輯器執行時寫（匯出的成品沒有原始碼資料夾）。
func _export_layout() -> void:
	if not OS.has_feature("editor"):
		return
	var parts := []
	var walkers := []
	for o in _obstacles():
		if o.patrol.size() >= 2:
			var path := []
			for p in o.patrol:
				path.append([p.x, p.y])
			walkers.append({"path": path, "radius": o.radius, "speed": o.speed, "z0": 0.0, "z1": o.height})
			continue
		for p in o.parts():
			var part := {"z0": p["z0"], "z1": p["z1"]}
			if p.has("radius"):
				var c := o.to_global(Vector2.ZERO)
				part["circle"] = [c.x, c.y, p["radius"]]
			else:
				var r: Rect2 = p["rect"]
				var poly := []
				for v in [r.position, Vector2(r.end.x, r.position.y), r.end, Vector2(r.position.x, r.end.y)]:
					var g := o.to_global(v)
					poly.append([g.x, g.y])
				part["poly"] = poly
			parts.append(part)
	var data := {
		"note": "由 Godot main.gd 自動產生，請勿手動修改；座標單位 cm（y 朝下），高度單位 m",
		"sensor": [lidar.global_position.x, lidar.global_position.y, lidar.global_rotation],
		"mount_height": Obstacle.scan_height,
		"parts": parts,
		"walkers": walkers,
	}
	var file_path := ProjectSettings.globalize_path("res://").path_join("../pi/layout.json").simplify_path()
	var f := FileAccess.open(file_path, FileAccess.WRITE)
	if f == null:
		push_warning("無法寫入 %s" % file_path)
		return
	f.store_string(JSON.stringify(data, "  "))


func _obstacles() -> Array[Obstacle]:
	var list: Array[Obstacle] = []
	for c in world.get_children():
		if c is Obstacle:
			list.append(c)
	return list


func _obstacle_at(p: Vector2) -> Obstacle:
	var list := _obstacles()
	list.reverse()  # 後畫的在上面，優先選
	for o in list:
		if o.draggable and o.has_point(p):
			return o
	return null


func _walkers_paused() -> bool:
	for o in _obstacles():
		if o.patrol.size() >= 2:
			return not o.patrolling
	return false
