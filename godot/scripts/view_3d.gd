extends Node3D
## 3D 空間圖：URG-04LX 只掃一個水平面，這裡把相鄰的回波點往上長成半透明的「掃描牆」，
## 地板亮起光達看得到的範圍，其餘維持暗色。牆高只是視覺化用的固定值，不是量測結果。
## 掃描資料直接沿用 VisionRenderer 前處理後的結果，2D 與 3D 永遠一致。

const M_PER_PX := 0.01  # 2D 場景 1 px = 1 cm

@export var wall_height := 1.2  # 掃描牆顯示高度（m）
@export var break_dist := 0.25  # 相鄰回波點距離超過就斷開，不連成牆（m）
@export var visible_color := Color(0.35, 0.8, 1.0, 0.22)
@export var wall_color := Color(1.0, 0.36, 0.24)

var active := false

var _world: Node2D
var _vision: VisionRenderer
var _sensor: Node2D
var _camera := Camera3D.new()
var _sensor_3d := Node3D.new()
var _sensor_stand := MeshInstance3D.new()
var _sensor_head := Node3D.new()
var _scan := MeshInstance3D.new()
var _truth := {}  # Obstacle → MeshInstance3D
var _target := Vector3.ZERO
var _yaw := -0.3
var _pitch := 1.0
var _dist := 12.5
var cloud := ScanCloud3D.new()  # 升降台掃描累積的點雲
var _lift_z := -1.0  # 升降台掃描時光達的高度（m）；< 0 = 沒在掃，光達高度用 Obstacle.scan_height


func _ready() -> void:
	var env := Environment.new()
	env.background_mode = Environment.BG_COLOR
	env.background_color = Color(0.08, 0.09, 0.1)
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.6, 0.65, 0.7)
	env.ambient_light_energy = 0.6
	var world_env := WorldEnvironment.new()
	world_env.environment = env
	add_child(world_env)

	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-55, -30, 0)
	sun.light_energy = 0.9
	add_child(sun)

	_camera.fov = 50.0
	add_child(_camera)

	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.vertex_color_use_as_albedo = true
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	_scan.material_override = mat
	_scan.mesh = ArrayMesh.new()
	add_child(_scan)

	_build_sensor()
	add_child(_sensor_3d)
	add_child(cloud)


func setup(world: Node2D, vision: VisionRenderer, sensor: Node2D) -> void:
	_world = world
	_vision = vision
	_sensor = sensor
	vision.processed.connect(_on_processed)
	var area: Rect2 = world.get_node("Floor").area
	_build_floor(area)
	_target = _to3(area.get_center(), 0.0)
	_update_camera()


## 升降台掃描：光達模型沿 y 軸移到 z（m）。
func set_lift_height(z_m: float) -> void:
	_lift_z = maxf(z_m, 0.0)


## 光達座標的點（x 前、y 左、z 高）→ 場景座標，加進點雲。
## 轉換沿用光達模型的位置與朝向（2D 角度是逆時針為正，3D 的 z 軸方向相反，所以 y 取負）。
func add_lift_scan(points_lidar: PackedVector3Array, z_fraction: float) -> void:
	var world := PackedVector3Array()
	for p in points_lidar:
		world.append(_sensor_3d.transform * Vector3(p.x, p.z, -p.y))
	cloud.add_points(world, z_fraction)


## 清掉點雲並回到一般模式（光達高度用 Obstacle.scan_height、掃描牆重新顯示）。
func clear_lift_cloud() -> void:
	cloud.clear()
	_lift_z = -1.0


func set_active(on: bool) -> void:
	active = on
	var vp := get_viewport() as SubViewport
	vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS if on else SubViewport.UPDATE_DISABLED


func _process(delta: float) -> void:
	if _world == null or not active:
		return
	_sensor_3d.position = _to3(_sensor.global_position, 0.0)
	_sensor_3d.rotation.y = -_sensor.global_rotation  # 2D 順時針為正，3D 繞 y 軸逆時針為正
	var h := Obstacle.scan_height if _lift_z < 0.0 else _lift_z
	_scan.visible = _lift_z < 0.0  # 掃描牆跟點雲重疊，升降台掃描時只留點雲
	_sensor_stand.scale.y = h
	_sensor_stand.position.y = h / 2.0
	_sensor_head.position.y = h
	# 同步 2D 場景裡的障礙物（實際環境的參考模型），霧全遮（實機視角）時隱藏
	for o in _world.get_children():
		if not o is Obstacle:
			continue
		var model: Node3D = _truth.get(o)
		if model == null:
			model = _make_truth(o)
			_truth[o] = model
		model.position = _to3(o.global_position, 0.0)
		if model is Creature3D:
			model.animate(delta)  # 會走路的生物自己決定朝向與動作
		else:
			model.rotation.y = -o.global_rotation
		model.visible = o.visible and not _vision.fog_opaque


func _on_processed(origin: Vector2, edge: PackedVector2Array, valid: PackedByteArray) -> void:
	var mesh: ArrayMesh = _scan.mesh
	mesh.clear_surfaces()
	var n := edge.size()
	if n < 2:
		return

	# 地板上的可視範圍
	var verts := PackedVector3Array()
	var o3 := _to3(origin, 0.01)
	for i in n - 1:
		verts.append_array([o3, _to3(edge[i], 0.01), _to3(edge[i + 1], 0.01)])
	_add_surface(mesh, Mesh.PRIMITIVE_TRIANGLES, verts, _colors(verts.size(), visible_color))

	# 掃描牆（底部實、往上漸淡）與掃描平面上的輪廓線
	verts = PackedVector3Array()
	var cols := PackedColorArray()
	var lines := PackedVector3Array()
	var bottom := Color(wall_color, 0.85)
	var top := Color(wall_color, 0.05)
	var up := Vector3.UP * wall_height
	for i in n - 1:
		if not (valid[i] and valid[i + 1]) or edge[i].distance_to(edge[i + 1]) * M_PER_PX > break_dist:
			continue
		var a := _to3(edge[i], 0.0)
		var b := _to3(edge[i + 1], 0.0)
		verts.append_array([a, b, b + up, a, b + up, a + up])
		cols.append_array([bottom, bottom, top, bottom, top, top])
		lines.append_array([_to3(edge[i], Obstacle.scan_height), _to3(edge[i + 1], Obstacle.scan_height)])
	if not verts.is_empty():
		_add_surface(mesh, Mesh.PRIMITIVE_TRIANGLES, verts, cols)
		_add_surface(mesh, Mesh.PRIMITIVE_LINES, lines, _colors(lines.size(), Color(wall_color, 1.0)))


func _unhandled_input(event: InputEvent) -> void:
	if not active:
		return
	if event is InputEventMouseMotion:
		if event.button_mask & MOUSE_BUTTON_MASK_LEFT:
			_yaw -= event.relative.x * 0.008
			_pitch = clampf(_pitch + event.relative.y * 0.008, 0.15, 1.5)
		elif event.button_mask & (MOUSE_BUTTON_MASK_RIGHT | MOUSE_BUTTON_MASK_MIDDLE):
			var right := _camera.global_basis.x
			var forward := Vector3(-sin(_yaw), 0.0, -cos(_yaw))
			_target += (-right * event.relative.x + forward * event.relative.y) * _dist * 0.0015
		else:
			return
		_update_camera()
	elif event is InputEventMouseButton and event.pressed:
		if event.button_index == MOUSE_BUTTON_WHEEL_UP:
			_dist = maxf(2.0, _dist * 0.9)
		elif event.button_index == MOUSE_BUTTON_WHEEL_DOWN:
			_dist = minf(30.0, _dist * 1.1)
		else:
			return
		_update_camera()


func _update_camera() -> void:
	var dir := Vector3(cos(_pitch) * sin(_yaw), sin(_pitch), cos(_pitch) * cos(_yaw))
	_camera.position = _target + dir * _dist
	_camera.look_at(_target)


func _build_floor(area: Rect2) -> void:
	var floor_mi := MeshInstance3D.new()
	var plane := PlaneMesh.new()
	plane.size = area.size * M_PER_PX
	floor_mi.mesh = plane
	floor_mi.position = _to3(area.get_center(), 0.0)
	floor_mi.material_override = _solid(Color(0.16, 0.17, 0.19))
	add_child(floor_mi)

	# 1 m 格線
	var grid_mat := StandardMaterial3D.new()
	grid_mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	grid_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	grid_mat.albedo_color = Color(1, 1, 1, 0.08)
	var im := ImmediateMesh.new()
	im.surface_begin(Mesh.PRIMITIVE_LINES, grid_mat)
	var x := area.position.x
	while x <= area.end.x + 0.1:
		im.surface_add_vertex(_to3(Vector2(x, area.position.y), 0.003))
		im.surface_add_vertex(_to3(Vector2(x, area.end.y), 0.003))
		x += 100.0
	var y := area.position.y
	while y <= area.end.y + 0.1:
		im.surface_add_vertex(_to3(Vector2(area.position.x, y), 0.003))
		im.surface_add_vertex(_to3(Vector2(area.end.x, y), 0.003))
		y += 100.0
	im.surface_end()
	var grid := MeshInstance3D.new()
	grid.mesh = im
	add_child(grid)


## 光達模型（比實物放大，方便辨識），橘色短棒指向正前方；支架高度跟著掃描高度變。
func _build_sensor() -> void:
	var accent := _solid(Color(1.0, 0.75, 0.2))
	var stand_mesh := CylinderMesh.new()
	stand_mesh.top_radius = 0.02
	stand_mesh.bottom_radius = 0.02
	stand_mesh.height = 1.0  # 執行時用 scale.y 拉成掃描高度
	_sensor_stand.mesh = stand_mesh
	_sensor_stand.material_override = _solid(Color(0.3, 0.3, 0.32))
	var head_mesh := CylinderMesh.new()
	head_mesh.top_radius = 0.06
	head_mesh.bottom_radius = 0.07
	head_mesh.height = 0.1
	var nose_mesh := BoxMesh.new()
	nose_mesh.size = Vector3(0.18, 0.03, 0.03)
	for p in [[head_mesh, Vector3.ZERO], [nose_mesh, Vector3(0.12, 0, 0)]]:
		var mi := MeshInstance3D.new()
		mi.mesh = p[0]
		mi.position = p[1]
		mi.material_override = accent
		_sensor_head.add_child(mi)
	_sensor_3d.add_child(_sensor_stand)
	_sensor_3d.add_child(_sensor_head)


## 依障礙物的零件組出 3D 參考模型（桌面＋桌腳、椅面＋椅腳＋椅背…）；會巡邏移動的換成行走生物
func _make_truth(o: Obstacle) -> Node3D:
	if o.patrol.size() >= 2:
		var creature := Creature3D.new()
		add_child(creature)
		return creature
	var model := Node3D.new()
	var mat := _solid(Color(o.color, 0.55))
	for p in o.parts():
		var mi := MeshInstance3D.new()
		var z0: float = p["z0"]
		var z1: float = p["z1"]
		if p.has("radius"):
			var cyl := CylinderMesh.new()
			cyl.top_radius = p["radius"] * M_PER_PX
			cyl.bottom_radius = cyl.top_radius
			cyl.height = z1 - z0
			mi.mesh = cyl
			mi.position = Vector3(0, (z0 + z1) / 2.0, 0)
		else:
			var r: Rect2 = p["rect"]
			var box := BoxMesh.new()
			box.size = Vector3(r.size.x * M_PER_PX, z1 - z0, r.size.y * M_PER_PX)
			mi.mesh = box
			mi.position = _to3(r.get_center(), (z0 + z1) / 2.0)
		mi.material_override = mat
		model.add_child(mi)
	add_child(model)
	return model


func _solid(c: Color) -> StandardMaterial3D:
	var mat := StandardMaterial3D.new()
	mat.albedo_color = c
	mat.roughness = 0.9
	if c.a < 1.0:
		mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	return mat


func _add_surface(mesh: ArrayMesh, primitive: Mesh.PrimitiveType, verts: PackedVector3Array, cols: PackedColorArray) -> void:
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = verts
	arrays[Mesh.ARRAY_COLOR] = cols
	mesh.add_surface_from_arrays(primitive, arrays)


func _colors(count: int, c: Color) -> PackedColorArray:
	var arr := PackedColorArray()
	arr.resize(count)
	arr.fill(c)
	return arr


## 2D 場景座標（cm，y 朝下）→ 3D（m，x 向右、z 朝 2D 的下方、y 朝上）
func _to3(p: Vector2, height: float) -> Vector3:
	return Vector3(p.x * M_PER_PX, height, p.y * M_PER_PX)
