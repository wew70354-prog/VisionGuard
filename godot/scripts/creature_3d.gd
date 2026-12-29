class_name Creature3D
extends Node3D
## 行走生物模型：黃色豆子形身體、乳白色肚子、綠框大眼睛、深灰色手腳，全部用程式產生（不需外部模型檔）。
## 每幀呼叫 animate()：依移動距離推進步伐、面向移動方向，走路時短腿交替、身體左右搖擺；停下時輕微呼吸。
## 單位 m，腳底在 y = 0，正面朝 +z。

const STRIDE := 0.25  # 每一步前進的距離
const HIP_Y := 0.2

const YELLOW := Color(0.96, 0.78, 0.38)
const CREAM := Color(0.98, 0.93, 0.85)
const DARK := Color(0.33, 0.32, 0.27)
const IRIS := Color(0.55, 0.85, 0.74)
const MOUTH := Color(0.78, 0.5, 0.45)

## 身體輪廓（由下往上）：[高度 y, 左右半徑, 前後半徑, 前後中心偏移（負 = 往後，屁股微翹）]
const PROFILE := [
	[0.15, 0.0, 0.0, -0.01],
	[0.16, 0.12, 0.11, -0.015],
	[0.2, 0.2, 0.19, -0.02],
	[0.28, 0.25, 0.235, -0.025],
	[0.4, 0.265, 0.245, -0.02],
	[0.52, 0.255, 0.235, -0.01],
	[0.64, 0.225, 0.205, 0.0],
	[0.76, 0.195, 0.18, 0.01],
	[0.86, 0.185, 0.172, 0.015],
	[0.95, 0.18, 0.165, 0.01],
	[1.02, 0.155, 0.145, 0.0],
	[1.07, 0.115, 0.108, -0.005],
	[1.095, 0.06, 0.056, -0.008],
	[1.105, 0.0, 0.0, -0.01],
]

var _body := Node3D.new()  # 身體、頭、眼睛、手：會搖擺與起伏
var _legs: Array[Node3D] = []  # 左右髖關節
var _arms: Array[Node3D] = []  # 左右肩關節
var _rows := []  # 身體網格每一圈的 [y, rx, rz, cz]，用來把五官貼在表面上
var _materials := {}
var _phase := 0.0
var _amp := 0.0  # 走路動作幅度，停下來時漸漸歸零
var _time := 0.0
var _last := Vector3.INF
var _target_yaw := 0.0


func _ready() -> void:
	add_child(_body)
	var body_mesh := MeshInstance3D.new()
	body_mesh.mesh = _body_mesh()
	body_mesh.material_override = _mat(YELLOW)
	_body.add_child(body_mesh)

	# 肚子：扁橢圓球，稍微凸出身體表面
	_ball(_body, Vector3(0, 0.42, _surface_z(0, 0.42) - 0.062), Vector3(0.185, 0.21, 0.085), CREAM)

	# 嘴：小小的嘴喙凸起加一條細線
	var snout_z := _surface_z(0, 0.79) - 0.01
	_ball(_body, Vector3(0, 0.79, snout_z), Vector3(0.038, 0.024, 0.03), YELLOW)
	var mouth := MeshInstance3D.new()
	var mouth_mesh := CapsuleMesh.new()
	mouth_mesh.radius = 0.003
	mouth_mesh.height = 0.05
	mouth.mesh = mouth_mesh
	mouth.material_override = _mat(MOUTH)
	mouth.position = Vector3(0, 0.786, snout_z + 0.027)
	mouth.rotation.z = PI / 2.0
	_body.add_child(mouth)

	for side in [-1.0, 1.0]:
		_build_eye(side)
		_build_arm(side)
		_build_leg(side)

	# 腳下的圓形陰影
	var shadow := MeshInstance3D.new()
	var disc := CylinderMesh.new()
	disc.top_radius = 0.3
	disc.bottom_radius = 0.3
	disc.height = 0.002
	shadow.mesh = disc
	var shadow_mat := StandardMaterial3D.new()
	shadow_mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	shadow_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	shadow_mat.albedo_color = Color(0, 0, 0, 0.35)
	shadow.material_override = shadow_mat
	shadow.position.y = 0.004
	add_child(shadow)


## 每幀呼叫一次；位置由外部設定（position），這裡只負責朝向與動作
func animate(delta: float) -> void:
	_time += delta
	var moved := 0.0
	if _last != Vector3.INF:
		var d := position - _last
		d.y = 0.0
		moved = d.length()
		if moved > 0.5:
			moved = 0.0  # 視圖切回來時位置跳很遠，當作瞬移，不算走路
		elif moved > 0.0005:
			_target_yaw = atan2(d.x, d.z)
	_last = position
	var walking := moved / maxf(delta, 0.001) > 0.05
	_amp = move_toward(_amp, 1.0 if walking else 0.0, delta * 4.0)
	_phase += moved / STRIDE * PI
	rotation.y = lerp_angle(rotation.y, _target_yaw, minf(1.0, delta * 8.0))

	var s := sin(_phase)
	_body.position.y = absf(s) * 0.035 * _amp
	_body.rotation.z = s * 0.08 * _amp  # 企鵝式左右搖擺
	_body.scale.y = 1.0 + sin(_time * 2.2) * 0.012  # 呼吸
	_legs[0].rotation.x = s * 0.5 * _amp
	_legs[1].rotation.x = -s * 0.5 * _amp
	_legs[0].position.y = HIP_Y + maxf(0.0, -s) * 0.03 * _amp  # 往前跨的那隻腳抬起來
	_legs[1].position.y = HIP_Y + maxf(0.0, s) * 0.03 * _amp
	_arms[0].rotation.x = -s * 0.25 * _amp
	_arms[1].rotation.x = s * 0.25 * _amp


func _build_eye(side: float) -> void:
	var x := 0.095 * side
	var y := 0.88
	var center := Vector3(x, y, _surface_z(x, y) - 0.024)
	_ball(_body, center, Vector3.ONE * 0.064, IRIS, true)
	var look := Vector3(side * 0.35, 0.05, 1.0).normalized()
	var pupil := center + look * 0.032
	_ball(_body, pupil, Vector3.ONE * 0.044, Color(0.02, 0.02, 0.03), true)
	_ball(_body, pupil + look * 0.04 + Vector3(-0.013, 0.015, 0), Vector3.ONE * 0.01, Color(1, 1, 1))


func _build_arm(side: float) -> void:
	var shoulder := Vector3(0.17 * side, 0.62, 0.0)  # 肩膀藏在身體裡，手臂貼著身體側面往前彎
	var elbow := Vector3(0.225 * side, 0.5, 0.07)
	var hand := Vector3(0.13 * side, 0.4, 0.255)
	var pivot := Node3D.new()
	pivot.position = shoulder
	_body.add_child(pivot)
	_limb(pivot, Vector3.ZERO, elbow - shoulder, 0.05, YELLOW)
	_limb(pivot, elbow - shoulder, hand - shoulder, 0.045, YELLOW)
	_ball(pivot, hand - shoulder, Vector3(0.05, 0.045, 0.05), DARK)
	for dy in [0.022, 0.0, -0.022]:  # 手指朝肚子中間彎
		_ball(pivot, hand - shoulder + Vector3(-0.04 * side, dy, 0.018), Vector3.ONE * 0.021, DARK)
	_arms.append(pivot)


func _build_leg(side: float) -> void:
	var hip := Node3D.new()
	hip.position = Vector3(0.105 * side, HIP_Y, -0.01)
	add_child(hip)
	_limb(hip, Vector3.ZERO, Vector3(0, -0.15, 0.01), 0.075, YELLOW)
	_ball(hip, Vector3(0, -0.165, 0.045), Vector3(0.07, 0.035, 0.1), DARK)
	for dx in [-0.04, 0.0, 0.04]:  # 三根腳趾
		_ball(hip, Vector3(dx, -0.17, 0.13), Vector3.ONE * 0.028, DARK)
	_legs.append(hip)


## 依 PROFILE 做平滑內插，繞 y 軸一圈圈建立身體網格
func _body_mesh() -> ArrayMesh:
	var rings := 40
	var segs := 36
	var n := PROFILE.size()
	var pts := []
	_rows.clear()
	for k in rings + 1:
		var u := float(k) / rings * (n - 1)
		var i := mini(int(u), n - 2)
		var w := u - i
		var row := []
		for c in 4:
			var a: float = PROFILE[i][c]
			var b: float = PROFILE[i + 1][c]
			var pre: float = PROFILE[maxi(i - 1, 0)][c]
			var post: float = PROFILE[mini(i + 2, n - 1)][c]
			row.append(cubic_interpolate(a, b, pre, post, w))
		_rows.append(row)
		var ring := PackedVector3Array()
		for j in segs:
			var ang := TAU * j / segs
			ring.append(Vector3(maxf(row[1], 0.0) * cos(ang), row[0], row[3] + maxf(row[2], 0.0) * sin(ang)))
		pts.append(ring)
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	for k in rings:
		for j in segs:
			var j2 := (j + 1) % segs
			var a: Vector3 = pts[k][j]
			var b: Vector3 = pts[k][j2]
			var c: Vector3 = pts[k + 1][j2]
			var d: Vector3 = pts[k + 1][j]
			# Godot 以順時針為正面
			st.add_vertex(a)
			st.add_vertex(b)
			st.add_vertex(c)
			st.add_vertex(a)
			st.add_vertex(c)
			st.add_vertex(d)
	st.generate_normals()
	return st.commit()


## 身體表面在 (x, y) 處的正面 z 座標
func _surface_z(x: float, y: float) -> float:
	var best: Array = _rows[0]
	for row in _rows:
		if absf(row[0] - y) < absf(best[0] - y):
			best = row
	var rx: float = best[1]
	var k := clampf(x / maxf(rx, 0.001), -1.0, 1.0)
	return best[3] + best[2] * sqrt(1.0 - k * k)


func _ball(parent: Node3D, pos: Vector3, radii: Vector3, color: Color, glossy := false) -> void:
	var mi := MeshInstance3D.new()
	var sphere := SphereMesh.new()
	sphere.radius = 1.0
	sphere.height = 2.0
	sphere.radial_segments = 24
	sphere.rings = 12
	mi.mesh = sphere
	mi.scale = radii
	mi.position = pos
	mi.material_override = _mat(color, glossy)
	parent.add_child(mi)


## 兩點之間的膠囊（手臂、腿）
func _limb(parent: Node3D, a: Vector3, b: Vector3, r: float, color: Color) -> void:
	var mi := MeshInstance3D.new()
	var capsule := CapsuleMesh.new()
	capsule.radius = r
	capsule.height = a.distance_to(b) + 2.0 * r
	mi.mesh = capsule
	mi.position = (a + b) / 2.0
	mi.basis = Basis(Quaternion(Vector3.UP, (b - a).normalized()))
	mi.material_override = _mat(color)
	parent.add_child(mi)


func _mat(color: Color, glossy := false) -> StandardMaterial3D:
	var key := "%s%s" % [color, glossy]
	if not _materials.has(key):
		var m := StandardMaterial3D.new()
		m.albedo_color = color
		m.roughness = 0.12 if glossy else 0.75
		_materials[key] = m
	return _materials[key]
