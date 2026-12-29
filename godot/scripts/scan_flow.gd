class_name ScanFlow
extends RefCounted
## 升降台掃描流程（純邏輯、不碰網路）：歸零 → 掃描 → 完成（下次重掃從歸零重做）。
## scan_down = false（預設）：歸零＝降到底，再由下往上掃，停在頂部。
## scan_down = true：歸零＝升到頂，再由上往下掃，停在底部。已在起點位置（bottom／top）才跳過歸零。
## 每個方法回傳「要送給橋接的指令」（"down"／"up"／"stop"），由呼叫端負責實際傳送。

enum State { IDLE, HOMING, SCANNING, DONE }

const HOMING_TIMEOUT_S := 14.0  # 往下全程約 10 秒
const SCAN_TIMEOUT_S := 8.0  # 往上全程約 5 秒（預設值；放慢往上時由 main.gd 依 up_full_s 放寬）
const LIDAR_SILENCE_S := 3.0  # 掃描中光達超過這麼久沒資料就中止

var state := State.IDLE
var reason := ""  # 最後一次中止的原因（開始新流程時清空）
var scan_t0 := -1.0  # 收到「掃描方向開始移動」事件的時間，之前為 -1
var scan_down := false  # true＝由上往下掃；false＝由下往上掃
var _phase_start := 0.0


## pos：橋接回報的升降台位置（"top"／"bottom"／"unknown"）。已在起點位置就直接開始掃。
var scan_timeout_s := SCAN_TIMEOUT_S  # 掃描逾時秒數
var homing_timeout_s := HOMING_TIMEOUT_S  # 歸零逾時秒數（往上放慢到 17 秒以上時，由 main.gd 放寬）


func _home_cmd() -> String:
	return "up" if scan_down else "down"


func _scan_cmd() -> String:
	return "down" if scan_down else "up"


func _home_pos() -> String:
	return "top" if scan_down else "bottom"


func start(now: float, pos := "") -> Array[String]:
	if state != State.IDLE and state != State.DONE:
		return []
	reason = ""
	scan_t0 = -1.0
	_phase_start = now
	if pos == _home_pos():
		state = State.SCANNING
		return [_scan_cmd()]
	state = State.HOMING
	return [_home_cmd()]


func on_event(ev: Dictionary, now: float) -> Array[String]:
	if state == State.IDLE or state == State.DONE:
		return []
	var kind := str(ev.get("event", ""))
	if kind == "error":
		return _abort(str(ev.get("msg", "error")))
	if state == State.HOMING:
		if kind == "stopped":
			state = State.SCANNING
			_phase_start = now
			return [_scan_cmd()]
	elif kind == "moving" and ev.get("dir", "") == _scan_cmd():
		if scan_t0 < 0.0:
			scan_t0 = now
	elif kind == "stopped":
		state = State.DONE  # 掃完了：停在掃描終點。下次 start() 位置不在起點，會先歸零再掃
	return []


## lidar_age_s：距離上次收到光達資料過了幾秒。
func tick(now: float, lidar_age_s: float) -> Array[String]:
	if state == State.HOMING and now - _phase_start > homing_timeout_s:
		return _abort("歸零逾時")
	if state == State.SCANNING:
		if now - _phase_start > scan_timeout_s:
			return _abort("掃描逾時")
		if lidar_age_s > LIDAR_SILENCE_S:
			return _abort("光達串流中斷")
	return []


func stop(why: String) -> Array[String]:
	if state == State.IDLE or state == State.DONE:
		return []  # 沒在動就不用停；DONE 保留「完成」狀態
	return _abort(why)


func elapsed(now: float) -> float:
	return 0.0 if scan_t0 < 0.0 else now - scan_t0


func _abort(why: String) -> Array[String]:
	state = State.IDLE
	reason = why
	return ["stop"]
