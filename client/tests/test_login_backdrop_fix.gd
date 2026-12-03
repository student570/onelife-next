extends SceneTree
## Headless verification test for Issue 3: LoginBackdrop background image & _draw() layering fix.


func _fail(msg: String) -> void:
	printerr("FAIL: " + msg)
	quit(1)


func _initialize() -> void:
	call_deferred("_run_tests")


func _run_tests() -> void:
	# 1. Verify built-in res://resources/login_bg.png exists and loads as a valid Texture2D
	var bg_path: String = "res://resources/login_bg.png"
	if not ResourceLoader.exists(bg_path):
		_fail("Built-in login background resource does not exist: " + bg_path)
	var loaded_tex: Texture2D = ResourceLoader.load(bg_path) as Texture2D
	if loaded_tex == null:
		_fail("ResourceLoader.load failed to return a valid Texture2D for " + bg_path)
	if loaded_tex.get_width() != 1280 or loaded_tex.get_height() != 720:
		_fail("Expected 1280x720 login_bg.png, got %dx%d" % [loaded_tex.get_width(), loaded_tex.get_height()])

	# 2. Verify LoginBackdrop construction state and show_behind_parent layering
	var backdrop: LoginBackdrop = LoginBackdrop.new()
	if backdrop._sky_rect == null:
		_fail("LoginBackdrop._sky_rect must not be null")
	if backdrop._ground_overlay == null:
		_fail("LoginBackdrop._ground_overlay must not be null")
	if backdrop._bg_image_rect == null:
		_fail("LoginBackdrop._bg_image_rect must not be null")

	if not backdrop._sky_rect.show_behind_parent:
		_fail("LoginBackdrop._sky_rect.show_behind_parent must be true")
	if not backdrop._ground_overlay.show_behind_parent:
		_fail("LoginBackdrop._ground_overlay.show_behind_parent must be true")
	if not backdrop._bg_image_rect.show_behind_parent:
		_fail("LoginBackdrop._bg_image_rect.show_behind_parent must be true")

	if backdrop._bg_image_rect.expand_mode != TextureRect.EXPAND_IGNORE_SIZE:
		_fail("LoginBackdrop._bg_image_rect.expand_mode must be EXPAND_IGNORE_SIZE")
	if backdrop._bg_image_rect.stretch_mode != TextureRect.STRETCH_KEEP_ASPECT_COVERED:
		_fail("LoginBackdrop._bg_image_rect.stretch_mode must be STRETCH_KEEP_ASPECT_COVERED")
	if not backdrop._bg_image_rect.visible:
		_fail("LoginBackdrop._bg_image_rect.visible must be true after construction")
	if backdrop._bg_image_rect.texture == null:
		_fail("LoginBackdrop._bg_image_rect.texture must not be null after construction")

	# 3. Verify adding to tree & calling refresh_ground_overlay() keeps backdrop state intact
	root.add_child(backdrop)
	await process_frame
	backdrop.refresh_ground_overlay()
	if not backdrop._bg_image_rect.visible or backdrop._bg_image_rect.texture == null:
		_fail("LoginBackdrop._bg_image_rect must remain visible with valid texture after refresh_ground_overlay()")
	if not is_equal_approx(backdrop._ground_overlay.modulate.a, 0.22):
		_fail("LoginBackdrop._ground_overlay fallback alpha must be 0.22")

	backdrop.queue_free()
	print("PASS: test_login_backdrop_fix")
	quit(0)
