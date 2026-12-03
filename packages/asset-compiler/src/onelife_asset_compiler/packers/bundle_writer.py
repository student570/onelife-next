"""Write consumer-isolated MessagePack bundles, read-only SQLite catalog, and SplitAssetManifest."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import msgspec
from onelife_schema.assets import (
    AnimationDef,
    AtlasEntry,
    CategoryDef,
    I18nBundle,
    ObjectDef,
    SoundAsset,
    SpriteMeta,
    TransitionRule,
)
from onelife_schema.bundles import (
    ANIM_TRACK_FIELD_ORDER,
    ArtifactEntry,
    ClientAnimationsBundle,
    ClientBaseObjectDef,
    ClientCatalogBundle,
    ClientDummyOverride,
    CompactAnimationDef,
    ServerObjectDef,
    ServerWorldBundle,
    SplitAssetManifest,
    pack_animation_track,
)
from onelife_schema.version import (
    ANIM_TRACK_SCHEMA_VERSION,
    ASSET_SCHEMA_VERSION,
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    CLIENT_CATALOG_SCHEMA_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    assert_int64_recursive,
)

from onelife_asset_compiler.expanders.object_expander import compute_use_dummy_hidden_layers


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _to_server_object(obj: ObjectDef) -> ServerObjectDef:
    return ServerObjectDef(
        id=obj.id,
        raw_description=obj.tags.raw_description,
        base_name=obj.tags.base_name,
        biomes=obj.tags.biomes,
        permanent=obj.tags.permanent,
        min_pickup_age=obj.tags.min_pickup_age,
        max_pickup_age=obj.tags.max_pickup_age,
        containable=obj.tags.containable,
        contain_size=obj.tags.contain_size,
        vert_slot_rot=obj.tags.vert_slot_rot,
        held_in_hand=obj.tags.held_in_hand,
        rideable=obj.tags.rideable,
        blocks_walking=obj.tags.blocks_walking,
        left_blocking_radius=obj.tags.left_blocking_radius,
        right_blocking_radius=obj.tags.right_blocking_radius,
        map_chance=obj.map_chance,
        heat_value=obj.heat_value,
        r_value=obj.r_value,
        food_value=obj.food_value,
        speed_mult=obj.speed_mult,
        clothing=obj.clothing,
        deadly_distance=obj.deadly_distance,
        use_distance=obj.use_distance,
        num_slots=obj.num_slots,
        slot_size=obj.slot_size,
        slot_time_stretch=obj.slot_time_stretch,
        slots_locked=obj.slots_locked,
        num_uses=obj.num_uses,
        use_chance=obj.use_chance,
        is_person=obj.tags.is_person,
        race=obj.tags.race,
        person_no_spawn=obj.tags.person_no_spawn,
        male=obj.tags.male,
        death_marker=obj.tags.death_marker,
        home_marker=obj.tags.home_marker,
        floor=obj.tags.floor,
        floor_hugging=obj.tags.floor_hugging,
        wall_layer=obj.tags.wall_layer,
        apocalypse_trigger=obj.tags.apocalypse_trigger,
        monument_step=obj.tags.monument_step,
        monument_done=obj.tags.monument_done,
        monument_call=obj.tags.monument_call,
        become_use_target=obj.tags.become_use_target,
        var_is_numeral=obj.tags.var_is_numeral,
        use_var_serial_numbers=obj.tags.use_var_serial_numbers,
        is_use_dummy=obj.is_use_dummy,
        use_dummy_parent=obj.use_dummy_parent,
        use_dummy_index=obj.use_dummy_index,
        use_dummy_ids=obj.use_dummy_ids,
        is_variable_dummy=obj.is_variable_dummy,
        variable_dummy_parent=obj.variable_dummy_parent,
        variable_dummy_index=obj.variable_dummy_index,
        variable_dummy_ids=obj.variable_dummy_ids,
        yum_parent_id=obj.tags.yum_parent_id,
        road_parent_id=obj.tags.road_parent_id,
        alcohol=obj.tags.alcohol,
        written=obj.tags.written,
        writable=obj.tags.writable,
        may_have_metadata=obj.tags.may_have_metadata,
        force_biome=obj.tags.force_biome,
        normal_only=obj.tags.normal_only,
        side_access=obj.tags.side_access,
    )


def _split_client_objects(
    objects: dict[int, ObjectDef],
) -> tuple[dict[int, ClientBaseObjectDef], dict[int, ClientDummyOverride]]:
    base_objects: dict[int, ClientBaseObjectDef] = {}
    dummy_overrides: dict[int, ClientDummyOverride] = {}

    for oid, obj in sorted(objects.items()):
        if not obj.is_use_dummy and not obj.is_variable_dummy:
            base_objects[oid] = ClientBaseObjectDef(
                id=obj.id,
                tags=obj.tags,
                map_chance=obj.map_chance,
                food_value=obj.food_value,
                speed_mult=obj.speed_mult,
                held_offset_x=obj.held_offset_x,
                held_offset_y=obj.held_offset_y,
                clothing=obj.clothing,
                clothing_offset_x=obj.clothing_offset_x,
                clothing_offset_y=obj.clothing_offset_y,
                num_slots=obj.num_slots,
                slot_size=obj.slot_size,
                slots=obj.slots,
                num_uses=obj.num_uses,
                layers=obj.layers,
                creation_sound=obj.creation_sound,
                using_sound=obj.using_sound,
                eating_sound=obj.eating_sound,
                decay_sound=obj.decay_sound,
                creation_sound_initial_only=obj.creation_sound_initial_only,
                creation_sound_force=obj.creation_sound_force,
                cached_height=obj.cached_height,
                use_distance=obj.use_distance,
                deadly_distance=obj.deadly_distance,
                heat_value=obj.heat_value,
                r_value=obj.r_value,
                blocks_walking=obj.tags.blocks_walking,
                side_access=obj.tags.side_access,
                head_indices=obj.head_indices,
                body_indices=obj.body_indices,
                back_foot_indices=obj.back_foot_indices,
                front_foot_indices=obj.front_foot_indices,
                slots_locked=obj.slots_locked,
            )

    for oid, obj in sorted(objects.items()):
        if obj.is_use_dummy:
            parent_obj = objects[obj.use_dummy_parent]
            uses_remaining = obj.use_dummy_index + 1
            hidden_layers = compute_use_dummy_hidden_layers(parent_obj, uses_remaining)
            creation_ov = (
                obj.creation_sound if obj.creation_sound != parent_obj.creation_sound else None
            )
            dummy_overrides[oid] = ClientDummyOverride(
                id=oid,
                parent_id=obj.use_dummy_parent,
                dummy_kind="use",
                dummy_index=obj.use_dummy_index,
                raw_description=obj.tags.raw_description,
                base_name=obj.tags.base_name,
                is_variable_hidden=False,
                map_chance_override=0.0,
                creation_sound_override=creation_ov,
                hidden_layer_indices=hidden_layers,
            )
        elif obj.is_variable_dummy:
            dummy_overrides[oid] = ClientDummyOverride(
                id=oid,
                parent_id=obj.variable_dummy_parent,
                dummy_kind="variable",
                dummy_index=obj.variable_dummy_index,
                raw_description=obj.tags.raw_description,
                base_name=obj.tags.base_name,
                is_variable_hidden=obj.tags.is_variable_hidden,
                map_chance_override=0.0,
            )

    return base_objects, dummy_overrides


def _write_sqlite_catalog(
    sqlite_path: Path,
    objects: dict[int, ObjectDef],
    transitions: tuple[TransitionRule, ...],
    i18n: I18nBundle,
) -> None:
    for candidate in (
        sqlite_path,
        Path(f"{sqlite_path}-wal"),
        Path(f"{sqlite_path}-shm"),
    ):
        if candidate.exists():
            candidate.unlink()

    conn = sqlite3.connect(sqlite_path)
    try:
        conn.executescript(
            """
            CREATE TABLE objects (
                id INTEGER PRIMARY KEY,
                base_name TEXT NOT NULL,
                zh_name TEXT NOT NULL,
                food_value INTEGER NOT NULL,
                heat_value INTEGER NOT NULL,
                num_slots INTEGER NOT NULL,
                num_uses INTEGER NOT NULL,
                is_use_dummy INTEGER NOT NULL,
                is_variable_dummy INTEGER NOT NULL,
                raw_description TEXT NOT NULL
            );
            CREATE TABLE transitions (
                actor INTEGER NOT NULL,
                target INTEGER NOT NULL,
                last_use_actor INTEGER NOT NULL,
                last_use_target INTEGER NOT NULL,
                new_actor INTEGER NOT NULL,
                new_target INTEGER NOT NULL,
                auto_decay_seconds INTEGER NOT NULL,
                reverse_use_actor INTEGER NOT NULL,
                reverse_use_target INTEGER NOT NULL,
                source_kind TEXT NOT NULL,
                PRIMARY KEY (actor, target, last_use_actor, last_use_target)
            );
            CREATE INDEX idx_transitions_target ON transitions(target);
            CREATE INDEX idx_transitions_new ON transitions(new_actor, new_target);
            """
        )
        conn.executemany(
            "INSERT INTO objects VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    o.id,
                    o.tags.base_name,
                    i18n.objects_chinese.get(o.id, o.tags.base_name),
                    o.food_value,
                    o.heat_value,
                    o.num_slots,
                    o.num_uses,
                    1 if o.is_use_dummy else 0,
                    1 if o.is_variable_dummy else 0,
                    o.tags.raw_description,
                )
                for _, o in sorted(objects.items())
            ],
        )
        conn.executemany(
            "INSERT INTO transitions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    t.actor,
                    t.target,
                    1 if t.last_use_actor else 0,
                    1 if t.last_use_target else 0,
                    t.new_actor,
                    t.new_target,
                    t.auto_decay_seconds,
                    1 if t.reverse_use_actor else 0,
                    1 if t.reverse_use_target else 0,
                    t.source_kind,
                )
                for t in transitions
            ],
        )
        conn.commit()
        conn.execute("VACUUM")
    finally:
        conn.close()


def _collect_built_artifact_rels(
    out_dir: Path,
    atlas_pages: tuple[str, ...],
    ground_textures: dict[str, str],
    sounds: dict[int, SoundAsset],
) -> list[str]:
    rels: set[str] = {
        "server_world.msgpack",
        "client_catalog.msgpack",
        "client_animations.msgpack",
        "world_data.sqlite",
    }
    rels.update(atlas_pages)
    rels.update(ground_textures.values())
    rels.update(s.rel_path for s in sounds.values() if s.rel_path)

    for sub in ("audio/music", "ui"):
        sub_dir = out_dir / sub
        if sub_dir.is_dir():
            for p in sub_dir.rglob("*"):
                if p.is_file():
                    rels.add(p.relative_to(out_dir).as_posix())

    return sorted(rel for rel in rels if (out_dir / rel).is_file())


def _enrich_dummy_chinese_names(
    objects: dict[int, ObjectDef],
    base_zh: dict[int, str],
) -> dict[int, str]:
    """Propagate parent Chinese names to synthesized useDummy and variableDummy objects."""
    enriched: dict[int, str] = dict(base_zh)
    for oid, obj in sorted(objects.items()):
        if oid in enriched:
            continue
        if obj.is_use_dummy and obj.use_dummy_parent > 0:
            parent_zh = enriched.get(obj.use_dummy_parent)
            if parent_zh:
                enriched[oid] = parent_zh
        elif obj.is_variable_dummy and obj.variable_dummy_parent > 0:
            parent_zh = enriched.get(obj.variable_dummy_parent)
            if not parent_zh:
                continue
            if obj.tags.is_variable_hidden:
                enriched[oid] = parent_zh
            else:
                parent_obj = objects.get(obj.variable_dummy_parent)
                suffix = ""
                if parent_obj is not None:
                    # Extract the substituted label (e.g. "- A" or "- 01") if present
                    parent_base = parent_obj.tags.base_name
                    child_base = obj.tags.base_name
                    if " - " in child_base and " - " not in parent_base:
                        suffix = child_base[child_base.rfind(" - ") :]
                enriched[oid] = f"{parent_zh}{suffix}" if suffix else parent_zh
    return dict(sorted(enriched.items()))


def write_compiled_bundle(
    out_dir: Path,
    *,
    data_version: int,
    source_commit: str,
    sprites: dict[int, SpriteMeta],
    authored_object_count: int,
    objects: dict[int, ObjectDef],
    categories: dict[int, CategoryDef],
    authored_transition_count: int,
    transitions: tuple[TransitionRule, ...],
    animations: tuple[AnimationDef, ...],
    atlas_entries: dict[int, AtlasEntry],
    atlas_pages: tuple[str, ...],
    ground_textures: dict[str, str],
    ground_heat: dict[int, float],
    sounds: dict[int, SoundAsset],
    i18n: I18nBundle,
    quirks_applied: int,
    content_settings: dict[str, str] | None = None,
    music: dict[str, str] | None = None,
) -> SplitAssetManifest:
    """Serialize 3 consumer-isolated MessagePack bundles, SQLite catalog, and manifest.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    old_mono = out_dir / "world_data.msgpack"
    if old_mono.exists():
        old_mono.unlink()

    sorted_sprites = dict(sorted(sprites.items()))
    sorted_objects = dict(sorted(objects.items()))
    sorted_categories = dict(sorted(categories.items()))
    sorted_transitions = tuple(
        sorted(
            transitions,
            key=lambda t: (t.actor, t.target, t.last_use_actor, t.last_use_target),
        )
    )
    sorted_animations = tuple(
        sorted(animations, key=lambda a: (a.object_id, a.anim_type, a.extra_index))
    )
    sorted_atlas_entries = dict(sorted(atlas_entries.items()))
    sorted_ground_textures = dict(sorted(ground_textures.items()))
    sorted_ground_heat = dict(sorted(ground_heat.items()))
    sorted_sounds = dict(sorted(sounds.items()))
    sorted_content_settings = dict(sorted((content_settings or {}).items()))
    sorted_music = dict(sorted((music or {}).items()))
    sorted_i18n = I18nBundle(
        english_ui=dict(sorted(i18n.english_ui.items())),
        chinese_ui=dict(sorted(i18n.chinese_ui.items())),
        objects_chinese=_enrich_dummy_chinese_names(sorted_objects, i18n.objects_chinese),
    )

    sqlite_path = out_dir / "world_data.sqlite"
    _write_sqlite_catalog(sqlite_path, sorted_objects, sorted_transitions, sorted_i18n)

    # 1. server_world.msgpack (gameplay-only)
    server_bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=data_version,
        source_commit=source_commit,
        objects={oid: _to_server_object(obj) for oid, obj in sorted_objects.items()},
        categories=sorted_categories,
        transitions=sorted_transitions,
        ground_heat=sorted_ground_heat,
        content_settings=sorted_content_settings,
    )
    assert_int64_recursive(server_bundle, "server_world")
    (out_dir / "server_world.msgpack").write_bytes(msgspec.msgpack.encode(server_bundle))

    # 2. client_catalog.msgpack (visual metadata + delta dummy inheritance)
    base_objs, dummy_ovs = _split_client_objects(sorted_objects)
    client_transitions = tuple(
        (t.actor, t.target, t.new_actor, t.new_target) for t in sorted_transitions
    )
    client_catalog = ClientCatalogBundle(
        schema_version=CLIENT_CATALOG_SCHEMA_VERSION,
        data_version=data_version,
        source_commit=source_commit,
        sprites=sorted_sprites,
        base_objects=base_objs,
        dummy_overrides=dummy_ovs,
        atlas_entries=sorted_atlas_entries,
        atlas_pages=atlas_pages,
        ground_textures=sorted_ground_textures,
        sounds=sorted_sounds,
        i18n=sorted_i18n,
        transitions=client_transitions,
        content_settings=sorted_content_settings,
        music=sorted_music,
    )
    assert_int64_recursive(client_catalog, "client_catalog")
    (out_dir / "client_catalog.msgpack").write_bytes(msgspec.msgpack.encode(client_catalog))

    # 3. client_animations.msgpack (compact numeric animation tracks)
    compact_anims = tuple(
        CompactAnimationDef(
            object_id=a.object_id,
            anim_type=a.anim_type,
            extra_index=a.extra_index,
            random_start_phase=a.random_start_phase,
            force_zero_start=a.force_zero_start,
            sounds=a.sounds,
            sprite_tracks=tuple(pack_animation_track(t) for t in a.sprite_tracks),
            slot_tracks=tuple(pack_animation_track(t) for t in a.slot_tracks),
        )
        for a in sorted_animations
    )
    client_anims = ClientAnimationsBundle(
        schema_version=CLIENT_ANIMATIONS_SCHEMA_VERSION,
        data_version=data_version,
        track_schema_version=ANIM_TRACK_SCHEMA_VERSION,
        track_field_order=ANIM_TRACK_FIELD_ORDER,
        animations=compact_anims,
    )
    assert_int64_recursive(client_anims, "client_animations")
    (out_dir / "client_animations.msgpack").write_bytes(msgspec.msgpack.encode(client_anims))

    # Build per-artifact manifest entries with explicit schema versions & dependencies
    schema_versions: dict[str, int] = {
        "server_world.msgpack": SERVER_WORLD_SCHEMA_VERSION,
        "client_catalog.msgpack": CLIENT_CATALOG_SCHEMA_VERSION,
        "client_animations.msgpack": CLIENT_ANIMATIONS_SCHEMA_VERSION,
    }
    sound_deps = tuple(
        sorted(
            s.rel_path
            for s in sorted_sounds.values()
            if s.rel_path and (out_dir / s.rel_path).is_file()
        )
    )
    extra_client_deps: list[str] = []
    for sub in ("audio/music", "ui"):
        sub_dir = out_dir / sub
        if sub_dir.is_dir():
            for p in sorted(sub_dir.rglob("*")):
                if p.is_file():
                    extra_client_deps.append(p.relative_to(out_dir).as_posix())
    dependencies: dict[str, tuple[str, ...]] = {
        "server_world.msgpack": (),
        "client_catalog.msgpack": (
            tuple(atlas_pages)
            + tuple(sorted(sorted_ground_textures.values()))
            + sound_deps
            + tuple(sorted(extra_client_deps))
        ),
        "client_animations.msgpack": ("client_catalog.msgpack",),
        "world_data.sqlite": (),
    }

    artifacts: dict[str, ArtifactEntry] = {}
    for rel in _collect_built_artifact_rels(
        out_dir, atlas_pages, sorted_ground_textures, sorted_sounds
    ):
        path = out_dir / rel
        artifacts[rel] = ArtifactEntry(
            rel_path=rel,
            sha256=_sha256_file(path),
            size_bytes=path.stat().st_size,
            schema_version=schema_versions.get(rel, ASSET_SCHEMA_VERSION),
            data_version=data_version,
            depends_on=dependencies.get(rel, ()),
        )

    manifest = SplitAssetManifest(
        asset_schema_version=ASSET_SCHEMA_VERSION,
        data_version=data_version,
        source_commit=source_commit,
        counts={
            "sprites": len(sorted_sprites),
            "authored_objects": authored_object_count,
            "expanded_objects": len(sorted_objects),
            "base_client_objects": len(base_objs),
            "dummy_client_overrides": len(dummy_ovs),
            "categories": len(sorted_categories),
            "authored_transitions": authored_transition_count,
            "expanded_transitions": len(sorted_transitions),
            "animations": len(sorted_animations),
            "atlas_pages": len(atlas_pages),
            "ground_textures": len(sorted_ground_textures),
            "sounds": len(sorted_sounds),
            "music": len(sorted_music),
        },
        quirks_applied=quirks_applied,
        artifacts=artifacts,
    )
    (out_dir / "manifest.json").write_text(
        json.dumps(msgspec.to_builtins(manifest), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest
