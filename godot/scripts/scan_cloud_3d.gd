class_name ScanCloud3D
extends MeshInstance3D
## 升降台掃描累積出來的 3D 點雲。每次 add_points 傳入一圈（場景座標）的點，
## 顏色依高度比例（0 = 最低、1 = 最高）從藍漸層到紅。每圈資料只重建一次 mesh。

@export var point_size := 4.0

var _points := PackedVector3Array()
var _colors := PackedColorArray()


func _init() -> void:
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.vertex_color_use_as_albedo = true
	mat.use_point_size = true
	mat.point_size = point_size
	material_override = mat
	mesh = ArrayMesh.new()


func add_points(points: PackedVector3Array, z_fraction: float) -> void:
	if points.is_empty():
		return
	var c := Color.from_hsv(0.66 * (1.0 - clampf(z_fraction, 0.0, 1.0)), 0.9, 1.0)
	_points.append_array(points)
	for i in points.size():
		_colors.append(c)
	_rebuild()


func clear() -> void:
	_points.clear()
	_colors.clear()
	_rebuild()


func point_count() -> int:
	return _points.size()


func color_at(index: int) -> Color:
	return _colors[index]


func _rebuild() -> void:
	var m := mesh as ArrayMesh
	m.clear_surfaces()
	if _points.is_empty():
		return
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = _points
	arrays[Mesh.ARRAY_COLOR] = _colors
	m.add_surface_from_arrays(Mesh.PRIMITIVE_POINTS, arrays)
