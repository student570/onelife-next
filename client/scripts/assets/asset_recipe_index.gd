@tool
class_name AssetRecipeIndex
extends RefCounted
## Object search index and crafting/transition recipe index helpers for AssetBundleLoader.

const MAX_INHERITANCE_DEPTH: int = 8
const MAX_FLAT_CACHE_LOADERS: int = 8
const FLAG_HAS_RECIPES: int = 1
const FLAG_HIDDEN: int = 2

static var _flat_cache: Dictionary = {}


static func _extract_raw_en(primary: Dictionary, secondary: Dictionary) -> String:
	var s: String = str(primary.get("base_name", ""))
	if s == "":
		s = str(secondary.get("base_name", ""))
	if s == "":
		s = str(primary.get("name", ""))
	return s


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
		if _extract_raw_en(bobj, btags).begins_with("@"):
			return true
		return AssetCatalogParser.get_object_display_name(oid, i18n_objects_chinese, bobj).begins_with("@")
	if dummy_overrides.has(oid):
		var ov: Dictionary = AssetCatalogParser.to_dict(dummy_overrides[oid])
		if _extract_raw_en(ov, {}).begins_with("@"):
			return true
		var resolved_ov: Dictionary = AssetCatalogParser.resolve_object(
			oid, base_objects, dummy_overrides, resolved_cache
		)
		if str(resolved_ov.get("base_name", "")).begins_with("@"):
			return true
		return AssetCatalogParser.get_object_display_name(oid, i18n_objects_chinese, resolved_ov).begins_with("@")
	return false


static func is_category_object_id(oid: int, loader: AssetBundleLoader) -> bool:
	return is_category_object_id_from_data(
		oid, loader.base_objects, loader.dummy_overrides, loader.i18n_objects_chinese, loader._resolved_cache
	)


static func _normalize_cached(
	oid: int, base_objects: Dictionary, dummy_overrides: Dictionary, norm_cache: Dictionary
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

	for src_dict: Dictionary in [base_objects, dummy_overrides]:
		for cat_v: Variant in src_dict.keys():
			if typeof(cat_v) != TYPE_INT:
				continue
			var cat_oid: int = int(cat_v)
			if cat_oid > 0 and not category_oids.has(cat_oid) and is_category_object_id_from_data(
				cat_oid, base_objects, dummy_overrides, i18n_objects_chinese, resolved_cache
			):
				category_oids[cat_oid] = true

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
		if (a == na and t == nt) or (a < 0 and t == nt and na == 0):
			continue
		if category_oids.has(a) or category_oids.has(t) or category_oids.has(na) or category_oids.has(nt):
			continue
		var tuple_key: String = "%d:%d:%d:%d" % [a, t, na, nt]
		if seen_tuples.has(tuple_key):
			continue
		seen_tuples[tuple_key] = true
		var rec: Dictionary = {"actor": a, "target": t, "new_actor": na, "new_target": nt}
		var added_for_rec: Dictionary = {}
		for rid: int in [a, t, na, nt]:
			if rid <= 0 or added_for_rec.has(rid):
				continue
			added_for_rec[rid] = true
			if not recipes_by_oid.has(rid):
				recipes_by_oid[rid] = []
			AssetCatalogParser.to_arr(recipes_by_oid[rid]).append(rec)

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
		var raw_en: String = _extract_raw_en(bobj, btags)
		var disp_name: String = AssetCatalogParser.get_object_display_name(oid, i18n_objects_chinese, bobj)
		var is_hidden: bool = raw_en.begins_with("@") or disp_name.begins_with("@") or is_person_object(bobj, btags)
		search_index.append({
			"oid": oid, "name_lower": disp_name.to_lower(), "en_name_lower": raw_en.to_lower(),
			"oid_str": str(oid), "has_recipes": recipes_by_oid.has(oid), "hidden_in_search": is_hidden,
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
		var resolved_ov: Dictionary = AssetCatalogParser.resolve_object(oid, base_objects, dummy_overrides, resolved_cache)
		var ov_tags: Dictionary = AssetCatalogParser.to_dict(resolved_ov.get("tags", {}))
		var ov_en: String = _extract_raw_en(ov, resolved_ov)
		var disp_ov: String = AssetCatalogParser.get_object_display_name(oid, i18n_objects_chinese, resolved_ov)
		var is_hidden_ov: bool = ov_en.begins_with("@") or disp_ov.begins_with("@") or is_person_object(resolved_ov, ov_tags)
		search_index.append({
			"oid": oid, "name_lower": disp_ov.to_lower(), "en_name_lower": ov_en.to_lower(),
			"oid_str": str(oid), "has_recipes": recipes_by_oid.has(oid), "hidden_in_search": is_hidden_ov,
		})
	search_index.sort_custom(AssetRecipeIndex._compare_flat_entries)
	return {"search_index": search_index, "recipes_by_oid": recipes_by_oid}


static func build_indices(
	loader: AssetBundleLoader,
	search_index: Array[Dictionary],
	recipes_by_oid: Dictionary,
) -> void:
	search_index.clear()
	recipes_by_oid.clear()
	var built: Dictionary = build_indices_from_data(
		loader.base_objects, loader.dummy_overrides, loader.transitions, loader.i18n_objects_chinese, loader._resolved_cache
	)
	for entry_v: Variant in AssetCatalogParser.to_arr(built.get("search_index", [])):
		if entry_v is Dictionary:
			search_index.append(entry_v)
	var built_recipes: Dictionary = AssetCatalogParser.to_dict(built.get("recipes_by_oid", {}))
	for k: Variant in built_recipes.keys():
		recipes_by_oid[k] = built_recipes[k]
	var _flat: Dictionary = _rebuild_flat_index(loader, search_index)


static func _compare_flat_entries(a: Dictionary, b: Dictionary) -> bool:
	var ra: bool = bool(a.get("has_recipes", false))
	var rb: bool = bool(b.get("has_recipes", false))
	if ra != rb:
		return ra and not rb
	return int(a["oid"]) < int(b["oid"])


static func _rebuild_flat_index(loader: AssetBundleLoader, search_index: Array[Dictionary]) -> Dictionary:
	var n: int = search_index.size()
	var sorted_entries: Array[Dictionary] = search_index
	for ci: int in range(1, n):
		if _compare_flat_entries(search_index[ci], search_index[ci - 1]):
			sorted_entries = search_index.duplicate()
			sorted_entries.sort_custom(AssetRecipeIndex._compare_flat_entries)
			break
	var oids: PackedInt32Array = PackedInt32Array()
	var names_lower: PackedStringArray = PackedStringArray()
	var en_names_lower: PackedStringArray = PackedStringArray()
	var flags: PackedByteArray = PackedByteArray()
	oids.resize(n)
	names_lower.resize(n)
	en_names_lower.resize(n)
	flags.resize(n)
	var oid_to_idx: Dictionary = {}
	for i: int in range(n):
		var e: Dictionary = sorted_entries[i]
		var oid: int = int(e["oid"])
		oids[i] = oid
		names_lower[i] = str(e["name_lower"])
		en_names_lower[i] = str(e.get("en_name_lower", ""))
		var fl: int = (FLAG_HAS_RECIPES if bool(e.get("has_recipes", false)) else 0) | (FLAG_HIDDEN if bool(e.get("hidden_in_search", false)) else 0)
		flags[i] = fl
		oid_to_idx[oid] = i
	var flat: Dictionary = {
		"oids": oids, "names_lower": names_lower, "en_names_lower": en_names_lower,
		"flags": flags, "oid_to_idx": oid_to_idx, "size": n,
		"gen": loader.catalog_generation if loader != null else 0,
		"first_oid": int(search_index[0]["oid"]) if n > 0 else 0,
		"last_oid": int(search_index[n - 1]["oid"]) if n > 0 else 0,
	}
	var cache_key: int = loader.get_instance_id() if loader != null else 0
	if not _flat_cache.has(cache_key) and _flat_cache.size() >= MAX_FLAT_CACHE_LOADERS:
		var ks: Array = _flat_cache.keys()
		if not ks.is_empty():
			var _erased: bool = _flat_cache.erase(ks[0])
	_flat_cache[cache_key] = flat
	return flat


static func _get_or_build_flat_index(loader: AssetBundleLoader, search_index: Array[Dictionary]) -> Dictionary:
	var cache_key: int = loader.get_instance_id() if loader != null else 0
	var n: int = search_index.size()
	var gen: int = loader.catalog_generation if loader != null else 0
	var f_oid: int = int(search_index[0]["oid"]) if n > 0 else 0
	var l_oid: int = int(search_index[n - 1]["oid"]) if n > 0 else 0
	if _flat_cache.has(cache_key):
		var cached: Dictionary = _flat_cache[cache_key]
		if int(cached["size"]) == n and int(cached["gen"]) == gen and int(cached["first_oid"]) == f_oid and int(cached["last_oid"]) == l_oid:
			return cached
	return _rebuild_flat_index(loader, search_index)


static func search_objects_with_total(
	loader: AssetBundleLoader,
	search_index: Array[Dictionary],
	query: String,
	limit: int = 24,
) -> Dictionary:
	var out: Array[int] = []
	if limit <= 0 or search_index.is_empty():
		return {"ids": out, "total": 0}
	var q: String = query.strip_edges().to_lower()
	var flat: Dictionary = _get_or_build_flat_index(loader, search_index)
	var oids: PackedInt32Array = flat["oids"]
	var names_lower: PackedStringArray = flat["names_lower"]
	var en_names_lower: PackedStringArray = flat["en_names_lower"]
	var flags: PackedByteArray = flat["flags"]
	var oid_to_idx: Dictionary = flat["oid_to_idx"]
	var n: int = oids.size()

	if q == "":
		var total_vis: int = 0
		for i: int in range(n):
			if (flags[i] & FLAG_HIDDEN) != 0:
				continue
			total_vis += 1
			if out.size() < limit:
				out.append(oids[i])
		return {"ids": out, "total": total_vis}

	var exact_oid: int = int(q) if (q.is_valid_int() and not q.begins_with("-") and not q.begins_with("+")) else -1
	var t0: Array[int] = []
	var t1: Array[int] = []
	var t2: Array[int] = []
	var t3: Array[int] = []
	if exact_oid > 0 and oid_to_idx.has(exact_oid):
		t0.append(exact_oid)
	for i: int in range(n):
		if (flags[i] & FLAG_HIDDEN) != 0:
			continue
		var oid: int = oids[i]
		if oid == exact_oid:
			continue
		var nm: String = names_lower[i]
		var en: String = en_names_lower[i]
		if nm == q or (en != "" and en == q):
			t1.append(oid)
		elif nm.begins_with(q) or (en != "" and en.begins_with(q)):
			t2.append(oid)
		elif nm.contains(q) or (en != "" and en.contains(q)):
			t3.append(oid)
	if t0.is_empty() and t1.is_empty() and t2.is_empty() and t3.is_empty() and exact_oid > 0 and loader != null:
		var norm_oid: int = loader.normalize_recipe_object_id(exact_oid)
		if norm_oid > 0 and norm_oid != exact_oid and oid_to_idx.has(norm_oid):
			t0.append(norm_oid)
	var total: int = t0.size() + t1.size() + t2.size() + t3.size()
	for bucket: Array[int] in [t0, t1, t2, t3]:
		for b_oid: int in bucket:
			if out.size() >= limit:
				return {"ids": out, "total": total}
			out.append(b_oid)
	return {"ids": out, "total": total}


static func search_objects(loader: AssetBundleLoader, search_index: Array[Dictionary], query: String, limit: int = 24) -> Array[int]:
	var res: Dictionary = search_objects_with_total(loader, search_index, query, limit)
	var ids: Array[int] = res["ids"]
	return ids


static func get_recipes_for(loader: AssetBundleLoader, recipes_by_oid: Dictionary, oid: int, limit: int = 16) -> Array[Dictionary]:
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
	var seen_craft: Dictionary = {}
	var seen_mat: Dictionary = {}
	var seen_tool: Dictionary = {}
	for r: Dictionary in get_recipes_for(loader, recipes_by_oid, oid, -1):
		var a: int = int(r.get("actor", 0))
		var t: int = int(r.get("target", 0))
		var na: int = int(r.get("new_actor", 0))
		var nt: int = int(r.get("new_target", 0))
		var key: String = "%d:%d:%d:%d" % [a, t, na, nt]
		var is_tool_self_loop: bool = a >= 0 and ((a == oid and na == oid) or (t == oid and nt == oid))
		if (na == oid or nt == oid) and not is_tool_self_loop and not seen_craft.has(key):
			seen_craft[key] = true
			if a == -1:
				craft_decay.append(r)
			else:
				craft_active.append(r)
		if ((a == oid and na != oid) or (t == oid and nt != oid)) and not seen_mat.has(key):
			seen_mat[key] = true
			material_rows.append(r)
		if is_tool_self_loop and not seen_tool.has(key):
			seen_tool[key] = true
			tool_rows.append(r)
	var craft_rows: Array[Dictionary] = []
	craft_rows.append_array(craft_active)
	craft_rows.append_array(craft_decay)
	return {"craft": craft_rows, "material_uses": material_rows, "tool_uses": tool_rows}
