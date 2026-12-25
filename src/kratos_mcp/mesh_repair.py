"""Pure-Python mesh repair, topology, SubModelPart algebra, and case preflight checks.

No Kratos import. Operates directly on ``mdpa.Mdpa`` objects (and optional
``ProjectParameters.json`` dicts for preflight checks).
"""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

import numpy as np

from . import mdpa as mdpa_mod, mesh_edit as me


def _all_parts(mesh: mdpa_mod.Mdpa) -> list[mdpa_mod.SubModelPart]:
    out: list[mdpa_mod.SubModelPart] = []

    def walk(part: mdpa_mod.SubModelPart) -> None:
        out.append(part)
        for child in part.children.values():
            walk(child)

    for p in mesh.sub_model_parts.values():
        walk(p)
    return out


def _dedup_preserve(ids: list[int]) -> list[int]:
    return list(dict.fromkeys(ids))


# --------------------------------------------------- merge coincident nodes

def merge_coincident_nodes(mesh: mdpa_mod.Mdpa, tolerance: float = 1e-9) -> dict[str, Any]:
    """Weld nodes within ``tolerance`` (Euclidean), remapping all references."""
    if tolerance <= 0:
        raise ValueError("tolerance must be positive")
    if not mesh.nodes:
        return {"merged_nodes": 0, "dropped_entities": 0}

    # Spatial hashing on a grid of cell size = tolerance
    inv_tol = 1.0 / tolerance
    buckets: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    remap: dict[int, int] = {}
    tol2 = tolerance * tolerance

    for nid in sorted(mesh.nodes):
        x, y, z = mesh.nodes[nid]
        gx, gy, gz = int(np.floor(x * inv_tol)), int(np.floor(y * inv_tol)), int(np.floor(z * inv_tol))
        found: int | None = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for cand in buckets.get((gx + dx, gy + dy, gz + dz), ()):
                        cx, cy, cz = mesh.nodes[cand]
                        if (x - cx) ** 2 + (y - cy) ** 2 + (z - cz) ** 2 <= tol2:
                            found = cand
                            break
                    if found is not None:
                        break
                if found is not None:
                    break
            if found is not None:
                break
        if found is not None:
            remap[nid] = found
        else:
            remap[nid] = nid
            buckets[(gx, gy, gz)].append(nid)

    merged = [nid for nid, tgt in remap.items() if nid != tgt]
    if not merged:
        return {"merged_nodes": 0, "dropped_entities": 0}

    for nid in merged:
        mesh.nodes.pop(nid, None)

    dropped_eids: set[int] = set()
    dropped_cids: set[int] = set()
    dropped_gids: set[int] = set()

    for store, dropped in ((mesh.elements, dropped_eids), (mesh.conditions, dropped_cids)):
        for tname in list(store):
            new_by_id: dict[int, tuple[int, list[int]]] = {}
            for eid, (pid, nids) in store[tname].items():
                mapped = [remap.get(n, n) for n in nids]
                if len(set(mapped)) < len(mapped):
                    dropped.add(eid)
                else:
                    new_by_id[eid] = (pid, mapped)
            if new_by_id:
                store[tname] = new_by_id
            else:
                store.pop(tname)

    for tname in list(mesh.geometries):
        new_g: dict[int, list[int]] = {}
        for gid, nids in mesh.geometries[tname].items():
            mapped = [remap.get(n, n) for n in nids]
            if len(set(mapped)) < len(mapped):
                dropped_gids.add(gid)
            else:
                new_g[gid] = mapped
        if new_g:
            mesh.geometries[tname] = new_g
        else:
            mesh.geometries.pop(tname)

    for part in _all_parts(mesh):
        part.nodes = _dedup_preserve([remap.get(n, n) for n in part.nodes if remap.get(n, n) in mesh.nodes])
        part.elements = [e for e in part.elements if e not in dropped_eids]
        part.conditions = [c for c in part.conditions if c not in dropped_cids]
        part.geometries = [g for g in part.geometries if g not in dropped_gids]

    for var in list(mesh.nodal_data):
        for nid in merged:
            mesh.nodal_data[var].pop(nid, None)
        if var in mesh.nodal_data_fixed:
            mesh.nodal_data_fixed[var].difference_update(merged)
    for var in list(mesh.vector_nodal_data):
        for nid in merged:
            mesh.vector_nodal_data[var].pop(nid, None)
    for var in list(mesh.nodal_flags):
        mesh.nodal_flags[var] = _dedup_preserve([remap.get(n, n) for n in mesh.nodal_flags[var]])

    return {
        "merged_nodes": len(merged),
        "dropped_entities": len(dropped_eids) + len(dropped_cids) + len(dropped_gids),
    }


# ------------------------------------------------------- remove orphan nodes

def find_orphan_nodes(mesh: mdpa_mod.Mdpa) -> list[int]:
    referenced: set[int] = set()
    for by_id in mesh.elements.values():
        for _pid, nids in by_id.values():
            referenced.update(nids)
    for by_id in mesh.conditions.values():
        for _pid, nids in by_id.values():
            referenced.update(nids)
    for by_id in mesh.geometries.values():
        for nids in by_id.values():
            referenced.update(nids)
    return sorted(nid for nid in mesh.nodes if nid not in referenced)


def remove_orphan_nodes(mesh: mdpa_mod.Mdpa, dry_run: bool = False) -> dict[str, Any]:
    orphans = find_orphan_nodes(mesh)
    if dry_run or not orphans:
        return {"orphan_count": len(orphans), "removed": 0, "sample_ids": orphans[:20], "dry_run": dry_run}
    orphan_set = set(orphans)
    for nid in orphans:
        mesh.nodes.pop(nid, None)
    for part in _all_parts(mesh):
        part.nodes = [n for n in part.nodes if n not in orphan_set]
    for var in mesh.nodal_data:
        for nid in orphans:
            mesh.nodal_data[var].pop(nid, None)
        if var in mesh.nodal_data_fixed:
            mesh.nodal_data_fixed[var].difference_update(orphan_set)
    for var in mesh.vector_nodal_data:
        for nid in orphans:
            mesh.vector_nodal_data[var].pop(nid, None)
    for var in mesh.nodal_flags:
        mesh.nodal_flags[var] = [n for n in mesh.nodal_flags[var] if n not in orphan_set]
    return {"orphan_count": len(orphans), "removed": len(orphans), "sample_ids": orphans[:20], "dry_run": False}


# ------------------------------------------------------- fix cell orientation

def _signed_area_2d(pts: np.ndarray) -> float:
    x, y = pts[:, 0], pts[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _signed_volume_tet(pts: np.ndarray) -> float:
    return float(np.dot(pts[1] - pts[0], np.cross(pts[2] - pts[0], pts[3] - pts[0]))) / 6.0


def fix_cell_orientation(mesh: mdpa_mod.Mdpa) -> dict[str, Any]:
    """Flip inverted 2D triangles/quads (negative XY area) and 3D tetrahedra (negative volume)."""
    flipped_elements: list[int] = []
    for tname, by_id in mesh.elements.items():
        is_3d = "3D" in tname
        for eid, (pid, nids) in list(by_id.items()):
            pts = np.array([mesh.nodes[n] for n in nids if n in mesh.nodes], dtype=float)
            if len(pts) != len(nids):
                continue
            if len(nids) == 3 and not is_3d:
                if _signed_area_2d(pts) < 0:
                    by_id[eid] = (pid, [nids[0], nids[2], nids[1]])
                    flipped_elements.append(eid)
            elif len(nids) == 4 and not is_3d:
                if _signed_area_2d(pts) < 0:
                    by_id[eid] = (pid, [nids[0], nids[3], nids[2], nids[1]])
                    flipped_elements.append(eid)
            elif len(nids) == 4 and is_3d:
                if _signed_volume_tet(pts) < 0:
                    by_id[eid] = (pid, [nids[0], nids[2], nids[1], nids[3]])
                    flipped_elements.append(eid)
    return {"flipped_count": len(flipped_elements), "flipped_ids": flipped_elements[:50]}


# ----------------------------------------------- SubModelPart region algebra

def region_algebra(
    mesh: mdpa_mod.Mdpa,
    operation: str,
    inputs: list[str],
    output_name: str,
) -> dict[str, Any]:
    """Create a SubModelPart via union, intersection, or difference of input SubModelParts."""
    op = operation.strip().lower()
    if op not in ("union", "intersection", "difference"):
        raise ValueError("operation must be 'union', 'intersection', or 'difference'")
    if len(inputs) < 2:
        raise ValueError("region_algebra requires at least 2 input SubModelParts")
    parts = [me._require_part(mesh, name) for name in inputs]

    def combine(attr: str) -> list[int]:
        sets = [set(getattr(p, attr)) for p in parts]
        if op == "union":
            res = set().union(*sets)
        elif op == "intersection":
            res = sets[0].intersection(*sets[1:])
        else:
            res = sets[0].difference(*sets[1:])
        return sorted(res)

    new_part = mdpa_mod.SubModelPart(
        name=output_name.rsplit(".", 1)[-1],
        nodes=combine("nodes"),
        elements=combine("elements"),
        conditions=combine("conditions"),
        geometries=combine("geometries"),
    )
    if "." in output_name:
        parent_path, child_name = output_name.rsplit(".", 1)
        parent = me._require_part(mesh, parent_path)
        parent.children[child_name] = new_part
    else:
        mesh.sub_model_parts[output_name] = new_part

    return {
        "operation": op,
        "output": output_name,
        "nodes": len(new_part.nodes),
        "elements": len(new_part.elements),
        "conditions": len(new_part.conditions),
    }


def rename_sub_model_part(mesh: mdpa_mod.Mdpa, path: str, new_name: str) -> dict[str, Any]:
    """Rename a top-level or nested SubModelPart."""
    if not new_name or "." in new_name:
        raise ValueError("new_name must be a non-empty single segment without '.'")
    if "." in path:
        parent_path, old_name = path.rsplit(".", 1)
        container = me._require_part(mesh, parent_path).children
    else:
        old_name = path
        container = mesh.sub_model_parts
    if old_name not in container:
        raise ValueError(f"SubModelPart '{path}' not found")
    if new_name in container and new_name != old_name:
        raise ValueError(f"SubModelPart '{new_name}' already exists")
    part = container.pop(old_name)
    part.name = new_name
    container[new_name] = part
    return {"old_path": path, "new_name": new_name}


# ------------------------------------------------------- interior smoothing

def smooth_interior(
    mesh: mdpa_mod.Mdpa,
    method: str = "laplacian",
    iterations: int = 5,
    lam: float = 0.5,
    mu: float = -0.53,
    fix_boundary: bool = True,
) -> dict[str, Any]:
    """Laplacian or Taubin smoothing of interior mesh nodes."""
    m = method.strip().lower()
    if m not in ("laplacian", "taubin"):
        raise ValueError("method must be 'laplacian' or 'taubin'")
    if iterations < 1:
        raise ValueError("iterations must be >= 1")

    adj: dict[int, set[int]] = defaultdict(set)
    edge_count: dict[tuple[int, int], int] = defaultdict(int)
    for by_id in mesh.elements.values():
        for _pid, nids in by_id.values():
            k = len(nids)
            for idx in range(k):
                a, b = nids[idx], nids[(idx + 1) % k]
                adj[a].add(b)
                adj[b].add(a)
                edge_count[(min(a, b), max(a, b))] += 1

    pinned: set[int] = set()
    if fix_boundary:
        for (a, b), cnt in edge_count.items():
            if cnt == 1:
                pinned.add(a)
                pinned.add(b)
        for by_id in mesh.conditions.values():
            for _pid, nids in by_id.values():
                pinned.update(nids)

    movable = [nid for nid in mesh.nodes if nid not in pinned and adj.get(nid)]
    if not movable:
        return {"method": m, "iterations": iterations, "moved_nodes": 0, "max_displacement": 0.0}

    orig = {nid: np.array(mesh.nodes[nid], dtype=float) for nid in mesh.nodes}
    coords = {nid: arr.copy() for nid, arr in orig.items()}

    def step(weight: float) -> None:
        nxt = {}
        for nid in movable:
            nbrs = adj[nid]
            avg = sum(coords[nb] for nb in nbrs) / len(nbrs)
            nxt[nid] = coords[nid] + weight * (avg - coords[nid])
        coords.update(nxt)

    for _ in range(iterations):
        step(lam)
        if m == "taubin":
            step(mu)

    max_disp = 0.0
    for nid in movable:
        d = float(np.linalg.norm(coords[nid] - orig[nid]))
        if d > max_disp:
            max_disp = d
        mesh.nodes[nid] = (float(coords[nid][0]), float(coords[nid][1]), float(coords[nid][2]))

    return {
        "method": m,
        "iterations": iterations,
        "moved_nodes": len(movable),
        "pinned_nodes": len(pinned),
        "max_displacement": max_disp,
    }


# ----------------------------------------------------------- remove islands

def remove_islands(mesh: mdpa_mod.Mdpa, min_cells: int = 2, dry_run: bool = False) -> dict[str, Any]:
    """Find disconnected element components and remove islands smaller than ``min_cells``."""
    if min_cells < 1:
        raise ValueError("min_cells must be >= 1")
    node_to_elems: dict[int, list[int]] = defaultdict(list)
    elem_nodes: dict[int, list[int]] = {}
    for by_id in mesh.elements.values():
        for eid, (_pid, nids) in by_id.items():
            elem_nodes[eid] = nids
            for n in nids:
                node_to_elems[n].append(eid)

    visited: set[int] = set()
    components: list[list[int]] = []
    for eid in elem_nodes:
        if eid in visited:
            continue
        comp: list[int] = []
        q = deque([eid])
        visited.add(eid)
        while q:
            cur = q.popleft()
            comp.append(cur)
            for n in elem_nodes[cur]:
                for nb in node_to_elems[n]:
                    if nb not in visited:
                        visited.add(nb)
                        q.append(nb)
        components.append(comp)

    components.sort(key=len, reverse=True)
    to_drop = {eid for comp in components if len(comp) < min_cells for eid in comp}
    if not dry_run and to_drop:
        for tname in list(mesh.elements):
            for eid in list(mesh.elements[tname]):
                if eid in to_drop:
                    mesh.elements[tname].pop(eid)
            if not mesh.elements[tname]:
                mesh.elements.pop(tname)
        for part in _all_parts(mesh):
            part.elements = [e for e in part.elements if e not in to_drop]
        remove_orphan_nodes(mesh, dry_run=False)

    return {
        "total_components": len(components),
        "component_sizes": [len(c) for c in components[:20]],
        "islands_removed": len(to_drop) if not dry_run else 0,
        "islands_found": len(to_drop),
        "dry_run": dry_run,
    }


# ---------------------------------------------------------- preflight check

def preflight_check(
    mesh: mdpa_mod.Mdpa,
    parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Comprehensive pure-Python mesh + case preflight diagnostics."""
    issues: list[str] = []
    warnings: list[str] = []

    # 1. Duplicate elements / conditions (same sorted node tuple)
    dup_elems: list[int] = []
    seen_e: set[tuple[int, ...]] = set()
    for by_id in mesh.elements.values():
        for eid, (_pid, nids) in by_id.items():
            key = tuple(sorted(nids))
            if key in seen_e:
                dup_elems.append(eid)
            else:
                seen_e.add(key)
    if dup_elems:
        issues.append(f"Found {len(dup_elems)} duplicate element(s): sample {dup_elems[:10]}")

    dup_conds: list[int] = []
    seen_c: set[tuple[int, ...]] = set()
    for by_id in mesh.conditions.values():
        for cid, (_pid, nids) in by_id.items():
            key = tuple(sorted(nids))
            if key in seen_c:
                dup_conds.append(cid)
            else:
                seen_c.add(key)
    if dup_conds:
        warnings.append(f"Found {len(dup_conds)} duplicate condition(s): sample {dup_conds[:10]}")

    # 2. Orphan nodes
    orphans = find_orphan_nodes(mesh)
    if orphans:
        warnings.append(f"Found {len(orphans)} orphan node(s) not referenced by any entity: sample {orphans[:10]}")

    # 3. Inverted / degenerate cells via existing quality()
    qual = me.quality(mesh, worst=5)
    for label, by_type in qual.items():
        for tname, stats in by_type.items():
            bad = stats.get("non_positive_or_invalid")
            if bad:
                bad_ids = bad.get("ids", []) if isinstance(bad, dict) else list(bad)
                bad_cnt = bad.get("count", len(bad_ids)) if isinstance(bad, dict) else len(bad_ids)
                if bad_cnt:
                    issues.append(f"{label} '{tname}' has {bad_cnt} inverted or degenerate cell(s): sample {bad_ids[:10]}")

    # 4. Disconnected components
    comp_info = remove_islands(mesh, min_cells=1, dry_run=True)
    if comp_info["total_components"] > 1:
        warnings.append(
            f"Mesh has {comp_info['total_components']} disconnected element components "
            f"(sizes: {comp_info['component_sizes'][:5]})"
        )

    # 5. Case-level BC / load checks when ProjectParameters is provided
    if parameters:
        root = parameters.get("solver_settings", {}).get("model_part_name", "")
        procs = parameters.get("processes", {})
        cond_type_by_id = {cid: tname for tname, by_id in mesh.conditions.items() for cid in by_id}

        # Check load conditions are real *LoadCondition* (not dummy LineCondition/SurfaceCondition)
        for proc in procs.get("loads_process_list", []):
            p = proc.get("Parameters", {})
            var = p.get("variable_name", "")
            mp = p.get("model_part_name", "")
            if var in ("POINT_LOAD", "LINE_LOAD", "SURFACE_LOAD", "POSITIVE_FACE_PRESSURE") and mp:
                local = mp[len(root) + 1:] if root and mp.startswith(root + ".") else mp
                part = mdpa_mod.find_part(mesh, local)
                if part is not None:
                    if not part.conditions:
                        issues.append(f"Load '{var}' targets '{mp}', which has 0 conditions (unskinned boundary)")
                    else:
                        dummy = [cond_type_by_id.get(c, "") for c in part.conditions
                                 if "LoadCondition" not in cond_type_by_id.get(c, "")]
                        if dummy:
                            issues.append(
                                f"Load '{var}' targets '{mp}', which uses non-load condition type "
                                f"'{dummy[0]}' (silently produces zero RHS in Kratos; use *LoadCondition*)"
                            )

        # Check overlapping / fully-constrained nodes across constraints_process_list
        var_nodes: dict[str, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
        for list_name in ("constraints_process_list", "boundary_conditions_process_list"):
            for proc in procs.get(list_name, []):
                p = proc.get("Parameters", {})
                var = p.get("variable_name", "")
                mp = p.get("model_part_name", "")
                if not var or not mp:
                    continue
                local = mp[len(root) + 1:] if root and mp.startswith(root + ".") else mp
                part = mdpa_mod.find_part(mesh, local)
                if part is None:
                    continue
                for nid in part.nodes:
                    var_nodes[var][nid].append(mp)

        for var, nmap in var_nodes.items():
            overlaps = [nid for nid, mps in nmap.items() if len(set(mps)) > 1]
            if overlaps:
                warnings.append(
                    f"Variable '{var}' is constrained by multiple SubModelParts on {len(overlaps)} shared node(s)"
                )
            if mesh.nodes and len(nmap) == len(mesh.nodes):
                warnings.append(f"All {len(mesh.nodes)} nodes are constrained for '{var}' (fully held mesh)")

    return {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "summary": {
            "duplicate_elements": len(dup_elems),
            "duplicate_conditions": len(dup_conds),
            "orphan_nodes": len(orphans),
            "components": comp_info["total_components"],
        },
    }
