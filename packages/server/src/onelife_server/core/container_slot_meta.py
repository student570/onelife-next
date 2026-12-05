"""Per-slot contained metadata ID registry for containers across ground/hand/mount/worn."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

ContainerMetaKey = tuple[str, int, int | str]
ContainerMetaStore = dict[ContainerMetaKey, tuple[int, tuple[tuple[int, int], ...]]]
_MAX_CONTAINER_META_ENTRIES: int = 8192
_CONTAINER_SLOT_META: ContainerMetaStore = {}
_CONTAINER_SLOT_META_CTX: ContextVar[ContainerMetaStore] = ContextVar(
    "container_slot_meta", default=_CONTAINER_SLOT_META
)


def new_contained_metadata_store() -> ContainerMetaStore:
    """Create a fresh isolated container-slot metadata store for an engine instance."""
    return {}


def _get_store() -> ContainerMetaStore:
    return _CONTAINER_SLOT_META_CTX.get()


@contextmanager
def use_contained_metadata_store(store: ContainerMetaStore | None) -> Generator[ContainerMetaStore]:
    """Bind an isolated container-slot metadata store for the duration of the context."""
    if store is None:
        yield _get_store()
        return
    token = _CONTAINER_SLOT_META_CTX.set(store)
    try:
        yield store
    finally:
        _CONTAINER_SLOT_META_CTX.reset(token)


def get_contained_metadata_ids(
    key: ContainerMetaKey,
    container_oid: int,
    contained_ids: tuple[int, ...],
) -> tuple[int, ...]:
    """Return aligned per-slot metadata IDs for a container, defaulting to 0."""
    if container_oid <= 0 or not contained_ids:
        return ()
    entry = _get_store().get(key)
    if entry is None or entry[0] != container_oid:
        return (0,) * len(contained_ids)
    stored = entry[1]
    out: list[int] = []
    pos = 0
    for cur_oid in contained_ids:
        found = 0
        for j in range(pos, len(stored)):
            if stored[j][0] == cur_oid:
                found = stored[j][1]
                pos = j + 1
                break
        out.append(found)
    return tuple(out)


def set_contained_metadata_ids(
    key: ContainerMetaKey,
    container_oid: int,
    contained_ids: tuple[int, ...],
    metadata_ids: tuple[int, ...],
) -> None:
    """Store aligned per-slot metadata IDs, pruning empty or all-zero entries."""
    store = _get_store()
    if container_oid <= 0 or not contained_ids:
        store.pop(key, None)
        return
    pairs = tuple(
        (oid, metadata_ids[i] if i < len(metadata_ids) and metadata_ids[i] > 0 else 0)
        for i, oid in enumerate(contained_ids)
    )
    if not any(meta > 0 for _, meta in pairs):
        store.pop(key, None)
        return
    if key not in store and len(store) >= _MAX_CONTAINER_META_ENTRIES:
        oldest = next(iter(store))
        store.pop(oldest, None)
    store[key] = (container_oid, pairs)


def append_contained_metadata_id(
    key: ContainerMetaKey,
    container_oid: int,
    cur_contained_ids: tuple[int, ...],
    item_oid: int,
    item_metadata_id: int,
) -> None:
    """Append `item_metadata_id` for a newly inserted slot in a container."""
    cur_metas = get_contained_metadata_ids(key, container_oid, cur_contained_ids)
    set_contained_metadata_ids(
        key,
        container_oid,
        (*cur_contained_ids, item_oid),
        (*cur_metas, item_metadata_id if item_metadata_id > 0 else 0),
    )


def pop_contained_metadata_id(
    key: ContainerMetaKey,
    container_oid: int,
    cur_contained_ids: tuple[int, ...],
    slot_index: int,
) -> int:
    """Pop and return the metadata ID for `slot_index`, updating remaining slots."""
    if not cur_contained_ids:
        _get_store().pop(key, None)
        return 0
    idx = slot_index if 0 <= slot_index < len(cur_contained_ids) else len(cur_contained_ids) - 1
    metas = get_contained_metadata_ids(key, container_oid, cur_contained_ids)
    taken = metas[idx]
    rem_ids = cur_contained_ids[:idx] + cur_contained_ids[idx + 1 :]
    rem_metas = metas[:idx] + metas[idx + 1 :]
    set_contained_metadata_ids(key, container_oid, rem_ids, rem_metas)
    return taken


def move_contained_metadata_ids(
    src_key: ContainerMetaKey,
    src_container_oid: int,
    dst_key: ContainerMetaKey,
    dst_container_oid: int,
    dst_contained_ids: tuple[int, ...],
    *,
    src_contained_ids: tuple[int, ...] | None = None,
) -> None:
    """Transfer per-slot metadata IDs when a container moves across ground/hand/mount/worn."""
    store = _get_store()
    ref_ids = dst_contained_ids if src_contained_ids is None else src_contained_ids
    src_metas = get_contained_metadata_ids(src_key, src_container_oid, ref_ids)
    store.pop(src_key, None)
    if not dst_contained_ids or not any(m > 0 for m in src_metas):
        store.pop(dst_key, None)
        return
    if src_contained_ids is None or dst_contained_ids == ref_ids:
        dst_metas = src_metas
    else:
        mapped: list[int] = []
        pos = 0
        for d_oid in dst_contained_ids:
            found = 0
            for j in range(pos, len(ref_ids)):
                if ref_ids[j] == d_oid:
                    found = src_metas[j]
                    pos = j + 1
                    break
            mapped.append(found)
        dst_metas = tuple(mapped)
    set_contained_metadata_ids(dst_key, dst_container_oid, dst_contained_ids, dst_metas)


def swap_contained_metadata_ids(
    key_a: ContainerMetaKey,
    container_oid_a: int,
    contained_ids_a: tuple[int, ...],
    key_b: ContainerMetaKey,
    container_oid_b: int,
    contained_ids_b: tuple[int, ...],
) -> None:
    """Swap per-slot metadata IDs between two containers (e.g. wearing/swapping backpacks)."""
    metas_a = get_contained_metadata_ids(key_a, container_oid_a, contained_ids_a)
    metas_b = get_contained_metadata_ids(key_b, container_oid_b, contained_ids_b)
    set_contained_metadata_ids(key_b, container_oid_a, contained_ids_a, metas_a)
    set_contained_metadata_ids(key_a, container_oid_b, contained_ids_b, metas_b)


def sync_transformed_container_metadata(
    src_a_key: ContainerMetaKey,
    src_a_oid: int,
    src_a_ids: tuple[int, ...],
    dst_a_key: ContainerMetaKey,
    dst_a_oid: int,
    dst_a_ids: tuple[int, ...],
    src_b_key: ContainerMetaKey | None = None,
    src_b_oid: int = 0,
    src_b_ids: tuple[int, ...] = (),
    dst_b_key: ContainerMetaKey | None = None,
    dst_b_oid: int = 0,
    dst_b_ids: tuple[int, ...] = (),
) -> None:
    """Migrate per-slot metadata across transformed or cross-migrated container pairs."""
    store = _get_store()
    pool: list[tuple[int, int]] = []
    if src_a_oid > 0 and src_a_ids:
        pool.extend(
            zip(
                src_a_ids,
                get_contained_metadata_ids(src_a_key, src_a_oid, src_a_ids),
                strict=True,
            )
        )
    if src_b_key is not None and src_b_oid > 0 and src_b_ids:
        pool.extend(
            zip(
                src_b_ids,
                get_contained_metadata_ids(src_b_key, src_b_oid, src_b_ids),
                strict=True,
            )
        )
    store.pop(src_a_key, None)
    if src_b_key is not None:
        store.pop(src_b_key, None)
    if not any(m > 0 for _, m in pool):
        store.pop(dst_a_key, None)
        if dst_b_key is not None:
            store.pop(dst_b_key, None)
        return
    used = [False] * len(pool)

    def _assign(key: ContainerMetaKey, oid: int, ids: tuple[int, ...]) -> None:
        if oid <= 0 or not ids:
            store.pop(key, None)
            return
        metas: list[int] = []
        for cid in ids:
            found = 0
            for idx, (p_oid, p_meta) in enumerate(pool):
                if not used[idx] and p_oid == cid:
                    used[idx] = True
                    found = p_meta
                    break
            metas.append(found)
        set_contained_metadata_ids(key, oid, ids, tuple(metas))

    _assign(dst_a_key, dst_a_oid, dst_a_ids)
    if dst_b_key is not None:
        _assign(dst_b_key, dst_b_oid, dst_b_ids)


def sync_use_action_container_metadata(
    use_coord: tuple[int, int],
    entity_id: int,
    old_t_src: int,
    old_t_ids: tuple[int, ...],
    new_t_oid: int,
    new_t_ids: tuple[int, ...],
    used_mount_actor: bool,
    route_to_mount: bool,
    old_a_oid: int,
    old_a_ids: tuple[int, ...],
    new_a_oid: int,
    new_a_ids: tuple[int, ...],
) -> None:
    """Sync ground + held/mounted slot metadata after a tile `use` transition."""
    gk = ("ground", use_coord[0], use_coord[1])
    ak_src = ("mounted" if used_mount_actor else "held", entity_id, 0)
    ak_dst = ("mounted" if route_to_mount else "held", entity_id, 0)
    sync_transformed_container_metadata(
        gk,
        old_t_src,
        old_t_ids,
        gk,
        new_t_oid,
        new_t_ids,
        ak_src,
        old_a_oid,
        old_a_ids,
        ak_dst,
        new_a_oid,
        new_a_ids,
    )


def update_slot_oid_metadata(
    key: ContainerMetaKey,
    container_oid: int,
    old_contained_ids: tuple[int, ...],
    new_contained_ids: tuple[int, ...],
) -> None:
    """Re-bind stored per-slot metadata when a contained slot mutates in place."""
    metas = get_contained_metadata_ids(key, container_oid, old_contained_ids)
    set_contained_metadata_ids(key, container_oid, new_contained_ids, metas)


def purge_chunk_contained_metadata(cx: int, cy: int, chunk_size: int = 32) -> int:
    """Remove all stored ground container per-slot metadata entries within chunk `(cx, cy)`."""
    store = _get_store()
    min_x = cx * chunk_size
    max_x = min_x + chunk_size
    min_y = cy * chunk_size
    max_y = min_y + chunk_size
    to_remove = [
        key
        for key in store
        if key[0] == "ground"
        and isinstance(key[2], int)
        and min_x <= key[1] < max_x
        and min_y <= key[2] < max_y
    ]
    for key in to_remove:
        store.pop(key, None)
    return len(to_remove)


def clear_contained_metadata_store() -> None:
    """Clear all stored per-slot container metadata entries (used in tests/resets)."""
    _get_store().clear()
