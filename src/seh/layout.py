"""Deterministic Sugiyama-style layered layout for dataflow and architecture blank views."""
from __future__ import annotations

from collections import defaultdict, deque


def _topological_ranks(node_ids: list[str], edges: list[tuple[str, str]]) -> dict[str, int]:
    """Compute cycle-safe longest-path left-to-right column ranks for a directed graph."""
    node_set = set(node_ids)
    outgoing: dict[str, list[str]] = defaultdict(list)
    incoming: dict[str, list[str]] = defaultdict(list)
    indegree: dict[str, int] = {uid: 0 for uid in node_ids}

    for src, dst in edges:
        if src in node_set and dst in node_set and src != dst:
            outgoing[src].append(dst)
            incoming[dst].append(src)
            indegree[dst] += 1

    # Deterministic Kahn ordering with deterministic cycle-breaking on lowest remaining indegree.
    remaining = set(node_ids)
    order: list[str] = []
    ready: deque[str] = deque(uid for uid in node_ids if indegree[uid] == 0)

    while remaining:
        if not ready:
            # Break cycle deterministically by picking the remaining node with smallest indegree, then original order.
            pick = min(remaining, key=lambda u: (indegree[u], node_ids.index(u)))
            ready.append(pick)
        while ready:
            uid = ready.popleft()
            if uid not in remaining:
                continue
            remaining.remove(uid)
            order.append(uid)
            for nxt in outgoing[uid]:
                if nxt in remaining:
                    indegree[nxt] -= 1
                    if indegree[nxt] == 0:
                        ready.append(nxt)

    pos_in_order = {uid: idx for idx, uid in enumerate(order)}
    ranks: dict[str, int] = {uid: 0 for uid in node_ids}
    for uid in order:
        # Ignore back-edges (where predecessor appears later in topological order).
        preds = [p for p in incoming[uid] if pos_in_order[p] < pos_in_order[uid]]
        if preds:
            ranks[uid] = max(ranks[p] + 1 for p in preds)
    return ranks


def compute_layered_layout(
    node_ids: list[str],
    edges: list[tuple[str, str]],
    existing_nodes: dict[str, list[int]] | None = None,
    *,
    x_origin: int = 60,
    y_origin: int = 60,
    x_step: int = 660,
    y_step: int = 340,
    min_dx: int = 400,
    min_dy: int = 200,
) -> dict[str, list[int]]:
    """Assign deterministic left-to-right Sugiyama coordinates while preserving existing nodes.

    - Ranks nodes by longest topological path from sources to sinks.
    - Orders nodes within each rank by barycenter of upstream predecessor rows
      to minimize edge crossings.
    - Preserves all coordinates already present in ``existing_nodes``.
    """
    placed: dict[str, list[int]] = {
        uid: [int(xy[0]), int(xy[1])] for uid, xy in (existing_nodes or {}).items()
    }
    ordered_ids = list(dict.fromkeys(node_ids))
    if not ordered_ids:
        return placed

    ranks = _topological_ranks(ordered_ids, edges)
    by_rank: dict[int, list[str]] = defaultdict(list)
    for uid in ordered_ids:
        by_rank[ranks[uid]].append(uid)

    incoming: dict[str, list[str]] = defaultdict(list)
    for src, dst in edges:
        if src != dst and src in ranks and dst in ranks and ranks[src] < ranks[dst]:
            incoming[dst].append(src)

    row_index: dict[str, float] = {}
    for rank in sorted(by_rank):
        group = by_rank[rank]
        if rank > 0:
            def _barycenter(uid: str) -> tuple[float, int]:
                preds = [row_index[p] for p in incoming[uid] if p in row_index]
                mean = sum(preds) / len(preds) if preds else float(ordered_ids.index(uid))
                return (mean, ordered_ids.index(uid))
            group.sort(key=_barycenter)

        for idx, uid in enumerate(group):
            row_index[uid] = float(idx)
            if uid in placed:
                continue
            x = x_origin + rank * x_step
            row = idx
            while True:
                y = y_origin + row * y_step
                if all(abs(x - ax) >= min_dx or abs(y - ay) >= min_dy for ax, ay in placed.values()):
                    placed[uid] = [x, y]
                    break
                row += 1
    return placed


def compute_architecture_layout(
    components: list[str],
    parent_map: dict[str, str | None],
    deployed_on: dict[str, str],
    allocated_functions: dict[str, list[str]],
    component_edges: list[tuple[str, str]],
    existing_boxes: dict[str, list[int]] | None = None,
) -> dict[str, list[int]]:
    """Compute nested GMF bounding boxes ``[x, y, width, height]`` for Architecture Blanks.

    Supports OAB, SAB, LAB, and PAB views:
    - Functions allocated to a component are placed inside that component.
    - Deployed BEHAVIOR components (in PAB) are nested inside their hosting NODE.
    - Child components are nested inside parent components when both are in scope.
    - Top-level components are ranked left-to-right by inter-component flow direction.
    """
    comp_set = set(components)
    # Effective visual container for each component in this view (deployment takes precedence over structural parent).
    visual_parent: dict[str, str | None] = {}
    children: dict[str, list[str]] = defaultdict(list)
    for cid in components:
        host = deployed_on.get(cid)
        if host and host in comp_set and host != cid:
            visual_parent[cid] = host
        else:
            p = parent_map.get(cid)
            visual_parent[cid] = p if (p in comp_set and p != cid) else None
        vp = visual_parent[cid]
        if vp is not None:
            children[vp].append(cid)

    fn_w, fn_h = 240, 80
    fn_gap_x, fn_gap_y = 180, 44
    pad_x, pad_top, pad_bottom = 36, 56, 34
    child_gap_x, child_gap_y = 60, 44

    sizes: dict[str, tuple[int, int]] = {}
    local_pos: dict[str, list[int]] = {}

    def _measure(cid: str) -> tuple[int, int]:
        if cid in sizes:
            return sizes[cid]
        sub_comps = children.get(cid, [])
        funcs = allocated_functions.get(cid, [])
        if not sub_comps and not funcs:
            sizes[cid] = (280, 140)
            return sizes[cid]

        cursor_y = pad_top
        max_w = 280

        if funcs:
            cols = 2 if len(funcs) > 1 else 1
            for i, fid in enumerate(funcs):
                c_idx, r_idx = i % cols, i // cols
                fx = pad_x + c_idx * (fn_w + fn_gap_x)
                fy = cursor_y + r_idx * (fn_h + fn_gap_y)
                local_pos[fid] = [fx, fy, fn_w, fn_h]
            rows = (len(funcs) + cols - 1) // cols
            fn_block_w = pad_x * 2 + cols * fn_w + (cols - 1) * fn_gap_x
            max_w = max(max_w, fn_block_w)
            cursor_y += rows * fn_h + max(0, rows - 1) * fn_gap_y + (child_gap_y if sub_comps else 0)

        if sub_comps:
            cols = 2 if len(sub_comps) > 1 else 1
            sub_sizes = [_measure(sub) for sub in sub_comps]
            row_start = 0
            while row_start < len(sub_comps):
                row_slice = sub_comps[row_start : row_start + cols]
                row_dims = sub_sizes[row_start : row_start + cols]
                row_h = max(h for _, h in row_dims)
                cx = pad_x
                for sub, (sw, sh) in zip(row_slice, row_dims):
                    local_pos[sub] = [cx, cursor_y, sw, sh]
                    cx += sw + child_gap_x
                row_w = cx - child_gap_x + pad_x
                max_w = max(max_w, row_w)
                cursor_y += row_h + child_gap_y
                row_start += cols
            cursor_y -= child_gap_y

        total_h = max(140, cursor_y + pad_bottom)
        sizes[cid] = (max_w, total_h)
        return sizes[cid]

    top_level = [cid for cid in components if visual_parent[cid] is None]
    for cid in top_level:
        _measure(cid)

    # Map every component to its top-level visual ancestor for inter-root ranking.
    def _top_ancestor(cid: str) -> str:
        cur = cid
        seen: set[str] = set()
        while visual_parent.get(cur) is not None and cur not in seen:
            seen.add(cur)
            nxt = visual_parent[cur]
            assert nxt is not None
            cur = nxt
        return cur

    top_edges: list[tuple[str, str]] = []
    for src, dst in component_edges:
        if src in comp_set and dst in comp_set:
            a, b = _top_ancestor(src), _top_ancestor(dst)
            if a != b:
                top_edges.append((a, b))

    ranks = _topological_ranks(top_level, top_edges)
    by_rank: dict[int, list[str]] = defaultdict(list)
    for cid in top_level:
        by_rank[ranks[cid]].append(cid)

    boxes: dict[str, list[int]] = {}
    existing = existing_boxes or {}
    x_cursor = 60
    col_gap = 120
    row_gap = 60

    for rank in sorted(by_rank):
        col_items = by_rank[rank]
        col_w = max(sizes[cid][0] for cid in col_items)
        y_cursor = 60
        for cid in col_items:
            w, h = sizes[cid]
            if cid in existing and len(existing[cid]) == 4:
                boxes[cid] = [int(v) for v in existing[cid]]
            else:
                boxes[cid] = [x_cursor, y_cursor, w, h]
            y_cursor += h + row_gap
        x_cursor += col_w + col_gap

    # Attach relative coordinates for nested components and allocated functions.
    for uid, rect in local_pos.items():
        if uid in existing and len(existing[uid]) == 4:
            boxes[uid] = [int(v) for v in existing[uid]]
        else:
            boxes[uid] = rect
    return boxes
