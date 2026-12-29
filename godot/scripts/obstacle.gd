@tool
class_name Obstacle
extends StaticBody2D
## 障礙物：牆、機櫃、桌子、椅子、行人。平面單位 cm（= px），高度單位 m。
## 每個障礙物由數個「零件」組成（例如桌面＋四支桌腳），只有跨過光達掃描高度的零件才有碰撞，
## 所以光達架 30 cm 高時只會掃到桌腳和椅腳，和實際情況一樣。

enum Kind { BOX, DESK, CHAIR }

## 光達掃描平面的高度（m），所有障礙物共用；修改後呼叫 rebuild_all()
static var scan_height := 0.3

@export var kind := Kind.BOX:
	set(v):
		kind = v
		_rebuild()
@export var size := Vector2(60, 120):  # 外框寬高（cm）；椅子的椅背在 +y 那一側
	set(v):
		size = v
		_rebuild()
@export var radius := 0.0:  # > 0 時為圓柱（只用於 BOX）
	set(v):
		radius = v
		_rebuild()
@export var height := 2.0:  # 總高度（m）
	set(v):
		height = v
		_rebuild()
@export var color := Color(0.42, 0.46, 0.52):
	set(v):
		color = v
		queue_redraw()
@export var draggable := true
## 巡邏路徑（全域座標），依序循環走；少於 2 點就不動
@export var patrol := PackedVector2Array()
@export var speed := 80.0  # cm/s

var patrolling := true
var _target := 0
var _shapes: Array[CollisionShape2D] = []


static func rebuild_all(tree: SceneTree) -> void:
	for o in tree.get_nodes_in_group("obstacles"):
		o._rebuild()


func _ready() -> void:
	add_to_group("obstacles")
	_rebuild()


## 零件清單：{rect: Rect2（區域座標，cm）或 radius, z0, z1（m）}
func parts() -> Array[Dictionary]:
	var list: Array[Dictionary] = []
	match kind:
		Kind.DESK:
			var top := 0.03  # 桌板厚度
			list.append({"rect": Rect2(-size / 2.0, size), "z0": height - top, "z1": height})
			for c in _leg_centers(5.0, 2.0):
				list.append({"rect": Rect2(c - Vector2(2.5, 2.5), Vector2(5, 5)), "z0": 0.0, "z1": height - top})
		Kind.CHAIR:
			var seat := 0.45
			list.append({"rect": Rect2(-size / 2.0, size), "z0": seat - 0.04, "z1": seat})
			for c in _leg_centers(3.0, 2.0):
				list.append({"rect": Rect2(c - Vector2(1.5, 1.5), Vector2(3, 3)), "z0": 0.0, "z1": seat - 0.04})
			list.append({"rect": Rect2(-size.x / 2.0, size.y / 2.0 - 3.0, size.x, 3.0), "z0": seat, "z1": height})
		_:
			if radius > 0.0:
				list.append({"radius": radius, "z0": 0.0, "z1": height})
			else:
				list.append({"rect": Rect2(-size / 2.0, size), "z0": 0.0, "z1": height})
	return list


static func crosses_scan(part: Dictionary) -> bool:
	return part["z0"] <= scan_height and scan_height <= part["z1"]


func _leg_centers(leg: float, inset: float) -> Array[Vector2]:
	var h := size / 2.0 - Vector2.ONE * (inset + leg / 2.0)
	return [Vector2(-h.x, -h.y), Vector2(h.x, -h.y), Vector2(h.x, h.y), Vector2(-h.x, h.y)]


## 只替跨過掃描高度的零件建立碰撞形狀（掛成內部子節點，不會存進場景檔）
func _rebuild() -> void:
	queue_redraw()
	if not is_inside_tree():
		return
	for s in _shapes:
		remove_child(s)
		s.queue_free()
	_shapes.clear()
	for p in parts():
		if not crosses_scan(p):
			continue
		var cs := CollisionShape2D.new()
		if p.has("radius"):
			var circle := CircleShape2D.new()
			circle.radius = p["radius"]
			cs.shape = circle
		else:
			var r: Rect2 = p["rect"]
			var rect := RectangleShape2D.new()
			rect.size = r.size
			cs.shape = rect
			cs.position = r.get_center()
		add_child(cs, false, Node.INTERNAL_MODE_FRONT)
		_shapes.append(cs)
	update_configuration_warnings()


func _physics_process(delta: float) -> void:
	if Engine.is_editor_hint() or not patrolling or patrol.size() < 2:
		return
	var goal := patrol[_target]
	global_position = global_position.move_toward(goal, speed * delta)
	if global_position.is_equal_approx(goal):
		_target = (_target + 1) % patrol.size()


func has_point(p: Vector2) -> bool:
	var local := to_local(p)
	if radius > 0.0:
		return local.length() <= radius
	return Rect2(-size / 2.0, size).has_point(local)


## 掃描高度以上的零件（桌面、椅面）畫半透明外框，會被光達掃到的零件（腳）畫實心
func _draw() -> void:
	var list := parts()
	for p in list:
		if crosses_scan(p):
			continue
		if p.has("radius"):
			draw_circle(Vector2.ZERO, p["radius"], Color(color, 0.3))
			continue
		var r: Rect2 = p["rect"]
		draw_rect(r, Color(color, 0.3))
		draw_rect(r, Color(color, 0.8), false, 1.0)
	for p in list:
		if not crosses_scan(p):
			continue
		if p.has("radius"):
			draw_circle(Vector2.ZERO, p["radius"], color)
		else:
			draw_rect(p["rect"], color)
