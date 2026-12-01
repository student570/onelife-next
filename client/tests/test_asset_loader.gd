extends SceneTree
## Headless GDScript test for AssetBundleLoader (AtlasTexture, ground_textures, schema_version, cycle guard).


func _init() -> void:
	var ok: bool = _run_all()
	quit(0 if ok else 1)


func _run_all() -> bool:
	var args: PackedStringArray = OS.get_cmdline_user_args()
	var catalog_path: String = ""
	var bad_catalog_path: String = ""
	var assets_root: String = ""
	for i: int in range(args.size() - 1):
		if args[i] == "--catalog":
			catalog_path = args[i + 1]
		elif args[i] == "--bad-catalog":
			bad_catalog_path = args[i + 1]
		elif args[i] == "--assets-root":
			assets_root = args[i + 1]

	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.register_animations_hook("res://assets/client_animations.msgpack")
	if loader.animations_bundle_path == "":
		push_error("animations hook not registered")
		return false

	# Fallback texture works even offline without catalog
	var fb: Texture2D = loader.get_object_texture(99999)
	if fb == null or fb.get_width() != 32:
		push_error("offline fallback texture failed")
		return false

	if bad_catalog_path != "":
		var bad_res: Dictionary = loader.load_catalog(bad_catalog_path, assets_root)
		if bool(bad_res.get("ok", true)) or not str(bad_res.get("error", "")).begins_with("schema_version_mismatch"):
			push_error("expected schema_version_mismatch, got: " + str(bad_res))
			return false

	if catalog_path != "":
		var res: Dictionary = loader.load_catalog(catalog_path, assets_root)
		if not bool(res.get("ok", false)):
			push_error("load_catalog failed: " + str(res))
			return false
		var resolved: Dictionary = loader.resolve_object(2001)
		if resolved.is_empty() or int(resolved.get("id", 0)) != 2001:
			push_error("ClientDummyOverride resolution failed")
			return false
		var layers_v: Variant = resolved.get("layers", [])
		var layers: Array = layers_v if layers_v is Array else []
		if layers.is_empty():
			push_error("missing layers")
			return false
		var l0_v: Variant = layers[0]
		var l0: Dictionary = l0_v if l0_v is Dictionary else {}
		if not bool(l0.get("skip_drawing", false)):
			push_error("hidden_layer_indices not applied")
			return false

		# Cycle guard: 3001 -> 3002 -> 3001 must return {} without infinite recursion
		if not loader.resolve_object(3001).is_empty():
			push_error("parent_id cycle was not rejected")
			return false

		# AtlasTexture check on 1001
		var tex: Texture2D = loader.get_object_texture(1001)
		if not (tex is AtlasTexture):
			push_error("expected AtlasTexture for sprite in atlas_entries")
			return false
		var atex: AtlasTexture = tex
		if atex.region != Rect2(1.0, 2.0, 3.0, 4.0):
			push_error("unexpected AtlasTexture region: " + str(atex.region))
			return false

		# Ground texture check & cache hit
		var g1: Texture2D = loader.get_ground_texture(0)
		var g2: Texture2D = loader.get_ground_texture(0)
		if g1 == null or g1 != g2 or g1.get_width() != 2:
			push_error("ground_texture load/cache failed")
			return false

	print("ASSET_LOADER_OK")
	return true
