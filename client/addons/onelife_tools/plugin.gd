@tool
extends EditorPlugin
## OneLife Tools: mounts the read-only inspector dock.

const InspectorDockScript := preload("res://addons/onelife_tools/inspector_dock.gd")

var _dock: InspectorDockScript = null


func _enter_tree() -> void:
	if not Engine.is_editor_hint():
		return
	if _dock != null:
		return
	_dock = InspectorDockScript.new()
	add_control_to_dock(EditorPlugin.DOCK_SLOT_RIGHT_UL, _dock)


func _exit_tree() -> void:
	if _dock != null:
		_dock.cleanup()
		remove_control_from_docks(_dock)
		_dock.queue_free()
		_dock = null
