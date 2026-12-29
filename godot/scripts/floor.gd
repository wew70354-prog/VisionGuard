@tool
extends Node2D
## 地板與 1 m 格線（1 px = 1 cm）。

@export var area := Rect2(140, 80, 1000, 620):
	set(v):
		area = v
		queue_redraw()


func _draw() -> void:
	draw_rect(area, Color(0.16, 0.17, 0.19))
	var grid := Color(1, 1, 1, 0.06)
	var x := area.position.x
	while x <= area.end.x + 0.1:
		draw_line(Vector2(x, area.position.y), Vector2(x, area.end.y), grid)
		x += 100.0
	var y := area.position.y
	while y <= area.end.y + 0.1:
		draw_line(Vector2(area.position.x, y), Vector2(area.end.x, y), grid)
		y += 100.0
