@tool
class_name AssetRecipeIndex
extends RefCounted
## Object search index and crafting/transition recipe index helpers for AssetBundleLoader.

const MAX_INHERITANCE_DEPTH: int = 8


static func normalize_recipe_object_id(oid: int, base_objects: Dictionary, dummy_overrides: Dictionary) -> int:
	if oid <= 0:
		return oid
	var cur: int = oid
	var visited: Dictionary = {}
	for _step: int in range(MAX_INHERITANCE_DEPTH):
		if visited.has(cur):
			break
		visited[cur] = true
		if dummy_overrides.has(cur):
			var ov: Dictionary = AssetCatalogParser.to_dict(dummy_overrides[cur])
			var dkind: String = str(ov.get("dummy_kind", ""))
			if bool(ov.get("is_use_dummy", false)) or dkind == "use" or dkind == "variable":
				var pid: int = int(ov.get("parent_id", ov.get("use_dummy_parent", 0)))
				if pid > 0 and pid != cur:
					cur = pid
					continue
		if base_objects.has(cur):
			var bobj: Dictionary = AssetCatalogParser.to_dict(base_objects[cur])
			var btags: Dictionary = AssetCatalogParser.to_dict(bobj.get("tags", {}))
			var is_ud: bool = bool(bobj.get("is_use_dummy", false)) or bool(btags.get("is_use_dummy", false))
			var udp: int = int(bobj.get("use_dummy_parent", btags.get("use_dummy_parent", 0)))
			if (is_ud or udp > 0) and udp > 0 and udp != cur:
				cur = udp
				continue
		break
	return cur


static func is_person_object(obj_def: Dictionary, tags: Dictionary) -> bool:
	if bool(obj_def.get("is_person", false)) or bool(tags.get("is_person", false)):
		return true
	return int(obj_def.get("person", tags.get("person", 0))) > 0


static func is_category_object_id_from_data(
	oid: int,
	base_objects: Dictionary,
	dummy_overrides: Dictionary,
	i18n_objects_chinese: Dictionary,
	resolved_cache: Dictionary,
) -> bool:
	if oid <= 0:
		return false
	if base_objects.has(oid):
		var bobj: Dictionary = AssetCatalogParser.to_dict(base_objects[oid])
		var btags: Dictionary = AssetCatalogParser.to_dict(bobj.get("tags", {}))
		var raw_en: String = str(bobj.get("base_name", ""))
		if raw_en == "":
			raw_en = str(btags.get("base_name", ""))
		if raw_en == "":
			raw_en = str(bobj.get("name", ""))
		if raw_en.begins_with("@"):
			return true
		var disp_b: String = AssetCatalogParser.get_object_display_name(oid, i18n_objects_chinese, bobj)
		return disp_b.begins_with("@")
	if dummy_overrides.has(oid):
		var ov: Dictionary = AssetCatalogParser.to_dict(dummy_overrides[oid])
		var ov_en: String = str(ov.get("base_name", ""))
		if ov_en == "":
			ov_en = str(ov.get("name", ""))
		if ov_en.begins_with("@"):
			return true
		var resolved_ov: Dictionary = AssetCatalogParser.resolve_object(
			oid, base_objects, dummy_overrides, resolved_cache
		)
		if str(resolved_ov.get("base_name", "")).begins_with("@"):
			return true
		var disp_ov: String = AssetCatalogParser.get_object_display_name(oid, i18n_objects_chinese, resolved_ov)
		return disp_ov.begins_with("@")
	return false


static func is_category_object_id(oid: int, loader: AssetBundleLoader) -> bool:
	return is_category_object_id_from_data(
		oid, loader.base_objects, loader.dummy_overrides, loader.i18n_objects_chinese, loader._resolved_cache
	)


static func _normalize_cached(
	oid: int,
	base_objects: Dictionary,
	dummy_overrides: Dictionary,
	norm_cache: Dictionary,
) -> int:
	if oid <= 0:
		return oid
	if norm_cache.has(oid):
		return int(norm_cache[oid])
	var norm: int = normalize_recipe_object_id(oid, base_objects, dummy_overrides)
	norm_cache[oid] = norm
	return norm


static func build_indices_from_data(
	base_objects: Dictionary,
	dummy_overrides: Dictionary,
	transitions: Array,
	i18n_objects_chinese: Dictionary,
	resolved_cache: Dictionary,
) -> Dictionary:
	## Pure-data, thread-safe search + recipe index builder (safe to run on WorkerThreadPool).
	var search_index: Array[Dictionary] = []
	var recipes_by_oid: Dictionary = {}

	var category_oids: Dictionary = {}
	for cat_v: Variant in base_objects.keys():
		if typeof(cat_v) != TYPE_INT:
			continue
		var cat_oid: int = int(cat_v)
		if cat_oid > 0 and is_category_object_id_from_data(
			cat_oid, base_objects, dummy_overrides, i18n_objects_chinese, resolved_cache
		):
			category_oids[cat_oid] = true
	for cat_v2: Variant in dummy_overrides.keys():
		if typeof(cat_v2) != TYPE_INT:
			continue
		var cat_oid2: int = int(cat_v2)
		if cat_oid2 > 0 and not category_oids.has(cat_oid2) and is_category_object_id_from_data(
			cat_oid2, base_objects, dummy_overrides, i18n_objects_chinese, resolved_cache
		):
			category_oids[cat_oid2] = true

	var norm_cache: Dictionary = {}
	var seen_tuples: Dictionary = {}
	for tr_v: Variant in transitions:
		var tr: Array = AssetCatalogParser.to_arr(tr_v)
		if tr.size() < 4:
			continue
		var a: int = _normalize_cached(int(tr[0]), base_objects, dummy_overrides, norm_cache)
		var t: int = _normalize_cached(int(tr[1]), base_objects, dummy_overrides, norm_cache)
		var na: int = _normalize_cached(int(tr[2]), base_objects, dummy_overrides, norm_cache)
		var nt: int = _normalize_cached(int(tr[3]), base_objects, dummy_overrides, norm_cache)
		if a == na and t == nt:
			continue
		if a < 0 and t == nt and na == 0:
			continue
		if category_oids.has(a) or category_oids.has(t) or category_oids.has(na) or category_oids.has(nt):
			continue
		var tuple_key: String = "%d:%d:%d:%d" % [a, t, na, nt]
		if seen_tuples.has(tuple_key):
			continue
		seen_tuples[tuple_key] = true
		var rec: Dictionary = {"actor": a, "target": t, "new_actor": na, "new_target": nt}
		var involved: Array[int] = [a, t, na, nt]
		var added_for_rec: Dictionary = {}
		for rid: int in involved:
			if rid <= 0 or added_for_rec.has(rid):
				continue
			added_for_rec[rid] = true
			if not recipes_by_oid.has(rid):
				recipes_by_oid[rid] = []
			var bucket: Array = AssetCatalogParser.to_arr(recipes_by_oid[rid])
			bucket.append(rec)

	var seen_oids: Dictionary = {}
	for oid_v: Variant in base_objects.keys():
		if typeof(oid_v) != TYPE_INT:
			continue
		var oid: int = int(oid_v)
		if oid <= 0:
			continue
		var bobj: Dictionary = AssetCatalogParser.to_dict(base_objects[oid_v])
		var btags: Dictionary = AssetCatalogParser.to_dict(bobj.get("tags", {}))
		if bool(bobj.get("is_use_dummy", false)) or bool(btags.get("is_use_dummy", false)):
			continue
		if int(bobj.get("use_dummy_parent", btags.get("use_dummy_parent", 0))) > 0:
			continue
		seen_oids[oid] = true
		var raw_en_str: String = str(bobj.get("base_name", ""))
		if raw_en_str == "":
			raw_en_str = str(btags.get("base_name", ""))
		if raw_en_str == "":
			raw_en_str = str(bobj.get("name", ""))
		var disp_name: String = AssetCatalogParser.get_object_display_name(oid, i18n_objects_chinese, bobj)
		var is_hidden: bool = (
			raw_en_str.begins_with("@")
			or disp_name.begins_with("@")
			or is_person_object(bobj, btags)
		)
		search_index.append({
			"oid": oid,
			"name_lower": disp_name.to_lower(),
			"en_name_lower": raw_en_str.to_lower(),
			"oid_str": str(oid),
			"has_recipes": recipes_by_oid.has(oid),
			"hidden_in_search": is_hidden,
		})
	for oid_v: Variant in dummy_overrides.keys():
		if typeof(oid_v) != TYPE_INT:
			continue
		var oid: int = int(oid_v)
		if oid <= 0 or seen_oids.has(oid):
			continue
		var ov: Dictionary = AssetCatalogParser.to_dict(dummy_overrides[oid])
		var dkind: String = str(ov.get("dummy_kind", ""))
		if bool(ov.get("is_variable_hidden", false)) or bool(ov.get("is_use_dummy", false)) or dkind == "use" or dkind == "variable":
			continue
		seen_oids[oid] = true
		var resolved_ov: Dictionary = AssetCatalogParser.resolve_object(
			oid, base_objects, dummy_overrides, resolved_cache
		)
		var ov_tags: Dictionary = AssetCatalogParser.to_dict(resolved_ov.get("tags", {}))
		var ov_en_str: String = str(ov.get("base_name", ""))
		if ov_en_str == "":
			ov_en_str = str(resolved_ov.get("base_name", ""))
		if ov_en_str == "":
			ov_en_str = str(ov.get("name", ""))
		var disp_ov: String = AssetCatalogParser.get_object_display_name(oid, i18n_objects_chinese, resolved_ov)
		var is_hidden_ov: bool = (
			ov_en_str.begins_with("@")
			or disp_ov.begins_with("@")
			or is_person_object(resolved_ov, ov_tags)
		)
		search_index.append({
			"oid": oid,
			"name_lower": disp_ov.to_lower(),
			"en_name_lower": ov_en_str.to_lower(),
			"oid_str": str(oid),
			"has_recipes": recipes_by_oid.has(oid),
			"hidden_in_search": is_hidden_ov,
		})
	return {
		"search_index": search_index,
		"recipes_by_oid": recipes_by_oid,
	}


static func build_indices(
	loader: AssetBundleLoader,
	search_index: Array[Dictionary],
	recipes_by_oid: Dictionary,
) -> void:
	search_index.clear()
	recipes_by_oid.clear()
	var built: Dictionary = build_indices_from_data(
		loader.base_objects,
		loader.dummy_overrides,
		loader.transitions,
		loader.i18n_objects_chinese,
		loader._resolved_cache,
	)
	var built_search: Array = AssetCatalogParser.to_arr(built.get("search_index", []))
	for entry_v: Variant in built_search:
		if entry_v is Dictionary:
			search_index.append(entry_v)
	var built_recipes: Dictionary = AssetCatalogParser.to_dict(built.get("recipes_by_oid", {}))
	for k: Variant in built_recipes.keys():
		recipes_by_oid[k] = built_recipes[k]


static func compare_search_candidates(a: Dictionary, b: Dictionary) -> bool:
	var ta: int = int(a["tier"])
	var tb: int = int(b["tier"])
	if ta != tb:
		return ta < tb
	var ra: bool = bool(a["has_recipes"])
	var rb: bool = bool(b["has_recipes"])
	if ra != rb:
		return ra and not rb
	return int(a["oid"]) < int(b["oid"])


static func search_objects(
	loader: AssetBundleLoader,
	search_index: Array[Dictionary],
	query: String,
	limit: int = 24,
) -> Array[int]:
	var q: String = query.strip_edges().to_lower()
	var out: Array[int] = []
	if limit <= 0:
		return out
	var candidates: Array[Dictionary] = []
	for entry: Dictionary in search_index:
		var oid: int = int(entry["oid"])
		var name_lower: String = str(entry["name_lower"])
		var en_lower: String = str(entry.get("en_name_lower", ""))
		var oid_str: String = str(entry["oid_str"])
		var hidden: bool = bool(entry.get("hidden_in_search", false))
		var has_rec: bool = bool(entry.get("has_recipes", false))
		if q == "":
			if hidden:
				continue
			candidates.append({"oid": oid, "tier": 3, "has_recipes": has_rec})
			continue
		if oid_str == q:
			candidates.append({"oid": oid, "tier": 0, "has_recipes": has_rec})
			continue
		if hidden:
			continue
		if name_lower == q or (en_lower != "" and en_lower == q):
			candidates.append({"oid": oid, "tier": 1, "has_recipes": has_rec})
		elif name_lower.begins_with(q) or (en_lower != "" and en_lower.begins_with(q)):
			candidates.append({"oid": oid, "tier": 2, "has_recipes": has_rec})
		elif name_lower.contains(q) or (en_lower != "" and en_lower.contains(q)):
			candidates.append({"oid": oid, "tier": 3, "has_recipes": has_rec})
	if candidates.is_empty() and q.is_valid_int() and not q.begins_with("-") and not q.begins_with("+"):
		var raw_oid: int = int(q)
		if raw_oid > 0:
			var norm_oid: int = loader.normalize_recipe_object_id(raw_oid)
			if norm_oid > 0 and norm_oid != raw_oid:
				var norm_str: String = str(norm_oid)
				for entry: Dictionary in search_index:
					if str(entry["oid_str"]) == norm_str:
						candidates.append({
							"oid": int(entry["oid"]),
							"tier": 0,
							"has_recipes": bool(entry.get("has_recipes", false)),
						})
						break
	candidates.sort_custom(AssetRecipeIndex.compare_search_candidates)
	var take_n: int = mini(candidates.size(), limit)
	for i: int in range(take_n):
		out.append(int(candidates[i]["oid"]))
	return out


static func get_recipes_for(
	loader: AssetBundleLoader,
	recipes_by_oid: Dictionary,
	oid: int,
	limit: int = 16,
) -> Array[Dictionary]:
	var norm_oid: int = loader.normalize_recipe_object_id(oid)
	var out: Array[Dictionary] = []
	if limit == 0 or not recipes_by_oid.has(norm_oid):
		return out
	var bucket: Array = AssetCatalogParser.to_arr(recipes_by_oid[norm_oid])
	var count: int = bucket.size() if limit < 0 else mini(bucket.size(), limit)
	for i: int in range(count):
		out.append(AssetCatalogParser.to_dict(bucket[i]))
	return out


static func get_structured_recipes(
	loader: AssetBundleLoader,
	recipes_by_oid: Dictionary,
	object_id: int,
) -> Dictionary:
	var oid: int = loader.normalize_recipe_object_id(object_id)
	var craft_active: Array[Dictionary] = []
	var craft_decay: Array[Dictionary] = []
	var material_rows: Array[Dictionary] = []
	var tool_rows: Array[Dictionary] = []
	var all_rows: Array[Dictionary] = get_recipes_for(loader, recipes_by_oid, oid, -1)
	var seen_craft: Dictionary = {}
	var seen_mat: Dictionary = {}
	var seen_tool: Dictionary = {}
	for r: Dictionary in all_rows:
		var a: int = int(r.get("actor", 0))
		var t: int = int(r.get("target", 0))
		var na: int = int(r.get("new_actor", 0))
		var nt: int = int(r.get("new_target", 0))
		var key: String = "%d:%d:%d:%d" % [a, t, na, nt]
		var is_tool_self_loop: bool = a >= 0 and ((a == oid and na == oid) or (t == oid and nt == oid))
		if (na == oid or nt == oid) and not is_tool_self_loop:
			if not seen_craft.has(key):
				seen_craft[key] = true
				if a == -1:
					craft_decay.append(r)
				else:
					craft_active.append(r)
		if (a == oid and na != oid) or (t == oid and nt != oid):
			if not seen_mat.has(key):
				seen_mat[key] = true
				material_rows.append(r)
		if is_tool_self_loop:
			if not seen_tool.has(key):
				seen_tool[key] = true
				tool_rows.append(r)
	var craft_rows: Array[Dictionary] = []
	craft_rows.append_array(craft_active)
	craft_rows.append_array(craft_decay)
	return {
		"craft": craft_rows,
		"material_uses": material_rows,
		"tool_uses": tool_rows,
	}
