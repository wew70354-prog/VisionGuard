extends Node3D
## 生物模型預覽：牠沿著圓圈走，鏡頭慢慢繞一圈，方便檢查外型與走路動作。
## 用 Godot 開啟 creature_preview.tscn 按 F6 執行。

var _creature := Creature3D.new()
var _camera := Camera3D.new()
var _t := 0.0


func _ready() -> void:
	var env := Environment.new()
	env.background_mode = Environment.BG_COLOR
	env.background_color = Color(0.13, 0.15, 0.18)
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.7, 0.72, 0.78)
	env.ambient_light_energy = 0.5
	var world_env := WorldEnvironment.new()
	world_env.environment = env
	add_child(world_env)

	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-40, -35, 0)
	sun.light_energy = 1.1
	add_child(sun)

	var floor_mi := MeshInstance3D.new()
	var plane := PlaneMesh.new()
	plane.size = Vector2(6, 6)
	floor_mi.mesh = plane
	var floor_mat := StandardMaterial3D.new()
	floor_mat.albedo_color = Color(0.2, 0.22, 0.25)
	floor_mi.material_override = floor_mat
	add_child(floor_mi)

	add_child(_creature)
	_camera.fov = 40.0
	add_child(_camera)


func _process(delta: float) -> void:
	_t += delta
	# 走 6 秒、停 2 秒，可以同時看到走路和站著的樣子
	var walking := fmod(_t, 8.0) < 6.0
	if walking:
		var a := _t * 0.5
		_creature.position = Vector3(cos(a), 0, sin(a)) * 0.8
	_creature.animate(delta)
	var cam_a := _t * 0.25
	_camera.position = Vector3(sin(cam_a) * 3.2, 1.3, cos(cam_a) * 3.2)
	_camera.look_at(Vector3(0, 0.55, 0))
