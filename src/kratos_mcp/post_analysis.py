"""Pure-Python engineering post-processing on VTK/VTU result files (numpy + meshio).

No Kratos or PyVista imports. Provides:
- Ranked hot spots with optional spatial separation
- Surface/volume field integration and pressure/flux resultants
- Multi-boundary flow balance
- Linear load-case combinations and envelopes
- Stress tensor derived quantities & engineering limit checks
  (von Mises, Tresca, principal stresses, stress triaxiality, ductile rupture,
   Mohr-Coulomb utilization, concrete reinforcement demand, scalar/vector threshold)
- MPI per-rank VTK/VTU partition merging
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import meshio
import numpy as np


def _extract_scalar_series(arr: np.ndarray, component: str | int | None = None) -> np.ndarray:
    a = np.asarray(arr, dtype=float)
    if a.ndim == 1:
        return a
    if component is None or component == "magnitude":
        return np.linalg.norm(a, axis=1)
    if isinstance(component, str):
        comp_map = {"x": 0, "y": 1, "z": 2, "xx": 0, "yy": 1, "zz": 2, "xy": 3, "yz": 4, "xz": 5}
        if component.lower() in comp_map:
            idx = comp_map[component.lower()]
        else:
            idx = int(component)
    else:
        idx = int(component)
    if not (0 <= idx < a.shape[1]):
        raise ValueError(f"component {component!r} out of range for shape {a.shape}")
    return a[:, idx]


# --------------------------------------------------------------- hot spots

def ranked_hotspots(
    mesh: meshio.Mesh,
    variable: str,
    top_k: int = 10,
    mode: str = "abs_max",
    component: str | int | None = None,
    min_separation: float = 0.0,
) -> dict[str, Any]:
    """Return top-k ranked nodal extrema with coordinates and optional spatial separation."""
    if variable not in mesh.point_data:
        raise ValueError(f"Variable '{variable}' not in point_data; available: {sorted(mesh.point_data)}")
    if top_k < 1:
        raise ValueError("top_k must be >= 1")
    if mode not in ("max", "min", "abs_max"):
        raise ValueError("mode must be 'max', 'min', or 'abs_max'")

    vals = _extract_scalar_series(mesh.point_data[variable], component)
    pts = np.asarray(mesh.points, dtype=float)
    if mode == "max":
        order = np.argsort(-vals)
    elif mode == "min":
        order = np.argsort(vals)
    else:
        order = np.argsort(-np.abs(vals))

    chosen: list[dict[str, Any]] = []
    chosen_pts: list[np.ndarray] = []
    min_sep2 = float(min_separation) ** 2
    for idx in order:
        p = pts[int(idx)]
        if min_sep2 > 0 and any(float(np.sum((p - cp) ** 2)) < min_sep2 for cp in chosen_pts):
            continue
        chosen_pts.append(p)
        raw = np.asarray(mesh.point_data[variable])[int(idx)]
        chosen.append({
            "rank": len(chosen) + 1,
            "node_index": int(idx),
            "coordinates": [float(c) for c in p],
            "score": float(vals[int(idx)]),
            "value": raw.tolist() if hasattr(raw, "tolist") else float(raw),
        })
        if len(chosen) >= top_k:
            break

    return {
        "variable": variable,
        "mode": mode,
        "component": component or ("magnitude" if np.asarray(mesh.point_data[variable]).ndim > 1 else "scalar"),
        "min_separation": float(min_separation),
        "hotspots": chosen,
    }


# --------------------------------------------------------- field integration

def _cell_measure_and_normal(cell_type: str, pts: np.ndarray) -> tuple[float, np.ndarray | None]:
    """Return (measure, unit_normal_or_None) for one cell."""
    if cell_type in ("line", "line3"):
        t = pts[1] - pts[0]
        length = float(np.linalg.norm(t))
        n = np.array([t[1], -t[0], 0.0]) / length if length > 1e-15 else None
        return length, n
    if cell_type in ("triangle", "triangle6"):
        c = np.cross(pts[1] - pts[0], pts[2] - pts[0])
        norm = float(np.linalg.norm(c))
        return 0.5 * norm, (c / norm if norm > 1e-15 else None)
    if cell_type in ("quad", "quad8", "quad9"):
        c1 = np.cross(pts[1] - pts[0], pts[2] - pts[0])
        c2 = np.cross(pts[2] - pts[0], pts[3] - pts[0])
        c = c1 + c2
        norm = float(np.linalg.norm(c))
        return 0.5 * norm, (c / norm if norm > 1e-15 else None)
    if cell_type in ("tetra", "tetra10"):
        v = abs(float(np.dot(pts[1] - pts[0], np.cross(pts[2] - pts[0], pts[3] - pts[0])))) / 6.0
        return v, None
    if cell_type in ("hexahedron", "hexahedron20", "hexahedron27"):
        # Decompose hex into 6 tets sharing diagonal (0, 6)
        tets = [(0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)]
        v = sum(
            abs(float(np.dot(pts[b] - pts[a], np.cross(pts[c] - pts[a], pts[d] - pts[a])))) / 6.0
            for a, b, c, d in tets
        )
        return v, None
    if cell_type in ("wedge", "wedge15"):
        tets = [(0, 1, 2, 3), (1, 2, 3, 4), (2, 3, 4, 5)]
        v = sum(
            abs(float(np.dot(pts[b] - pts[a], np.cross(pts[c] - pts[a], pts[d] - pts[a])))) / 6.0
            for a, b, c, d in tets
        )
        return v, None
    return 0.0, None


def integrate_field(mesh: meshio.Mesh, variable: str) -> dict[str, Any]:
    """Integrate a nodal scalar or vector field over all mesh cells."""
    if variable not in mesh.point_data:
        raise ValueError(f"Variable '{variable}' not in point_data; available: {sorted(mesh.point_data)}")
    pts = np.asarray(mesh.points, dtype=float)
    data = np.asarray(mesh.point_data[variable], dtype=float)
    is_vec = data.ndim > 1

    total_measure = 0.0
    integral = np.zeros(data.shape[1], dtype=float) if is_vec else 0.0
    surface_flux = 0.0
    pressure_force = np.zeros(3, dtype=float)
    has_normals = False
    cell_count = 0

    for block in mesh.cells:
        ctype = block.type
        for conn in block.data:
            cpts = pts[conn]
            meas, normal = _cell_measure_and_normal(ctype, cpts)
            if meas <= 0:
                continue
            cell_count += 1
            total_measure += meas
            val_avg = data[conn].mean(axis=0)
            integral = integral + meas * val_avg
            if normal is not None:
                has_normals = True
                if is_vec and data.shape[1] == 3:
                    surface_flux += meas * float(np.dot(val_avg, normal))
                elif not is_vec:
                    pressure_force += meas * float(val_avg) * normal

    avg = (integral / total_measure) if total_measure > 0 else (np.zeros_like(integral) if is_vec else 0.0)
    out: dict[str, Any] = {
        "variable": variable,
        "cells_integrated": cell_count,
        "total_measure": float(total_measure),
        "integral": [float(v) for v in integral] if is_vec else float(integral),
        "average": [float(v) for v in avg] if is_vec else float(avg),
    }
    if has_normals:
        if is_vec and data.shape[1] == 3:
            out["surface_flux"] = float(surface_flux)
        elif not is_vec:
            out["normal_resultant"] = [float(v) for v in pressure_force]
    return out


# ----------------------------------------------------------- flow balance

def flow_balance(
    boundaries: list[dict[str, Any]],
    velocity_variable: str = "VELOCITY",
    density: float = 1.0,
) -> dict[str, Any]:
    """Compute volumetric and mass flow rates across named boundary VTK/VTU files."""
    if not boundaries:
        raise ValueError("boundaries list must not be empty")
    rows = []
    net_vol = 0.0
    for b in boundaries:
        name = b.get("name", Path(b["file"]).stem)
        sign = float(b.get("sign", 1.0))
        mesh = meshio.read(str(Path(b["file"]).expanduser().resolve()))
        integ = integrate_field(mesh, velocity_variable)
        q_vol = sign * float(integ.get("surface_flux", 0.0))
        q_mass = density * q_vol
        net_vol += q_vol
        rows.append({
            "name": name,
            "file": str(b["file"]),
            "measure": integ["total_measure"],
            "volumetric_flow_rate": q_vol,
            "mass_flow_rate": q_mass,
        })
    return {
        "velocity_variable": velocity_variable,
        "density": float(density),
        "boundaries": rows,
        "net_volumetric_imbalance": float(net_vol),
        "net_mass_imbalance": float(density * net_vol),
    }


# --------------------------------------------------- load-case combinations

def combine_load_cases(
    cases: list[dict[str, Any]],
    mode: str = "linear",
    variables: list[str] | None = None,
    output_file: str | None = None,
) -> dict[str, Any]:
    """Combine VTK/VTU results on identical meshes via linear combination or envelope."""
    if not cases:
        raise ValueError("cases list must not be empty")
    if mode not in ("linear", "max", "min", "abs_max"):
        raise ValueError("mode must be 'linear', 'max', 'min', or 'abs_max'")

    meshes = [meshio.read(str(Path(c["file"]).expanduser().resolve())) for c in cases]
    factors = [float(c.get("factor", 1.0)) for c in cases]
    n_pts = len(meshes[0].points)
    for idx, m in enumerate(meshes[1:], start=1):
        if len(m.points) != n_pts:
            raise ValueError(f"cases[{idx}] has {len(m.points)} points, expected {n_pts}")

    common = set(meshes[0].point_data)
    for m in meshes[1:]:
        common &= set(m.point_data)
    target_vars = sorted(common) if variables is None else [v for v in variables if v in common]
    if not target_vars:
        raise ValueError(f"No common variables to combine (available: {sorted(common)})")

    combined_data: dict[str, np.ndarray] = {}
    summary: dict[str, Any] = {}
    for var in target_vars:
        arrays = [np.asarray(m.point_data[var], dtype=float) * f for m, f in zip(meshes, factors)]
        if mode == "linear":
            res = sum(arrays)
        elif mode == "max":
            res = np.maximum.reduce(arrays)
        elif mode == "min":
            res = np.minimum.reduce(arrays)
        else:  # abs_max (signed value with largest magnitude at each entry)
            res = arrays[0].copy()
            for a in arrays[1:]:
                mask = np.abs(a) > np.abs(res)
                res[mask] = a[mask]
        combined_data[var] = res
        if res.ndim == 1:
            summary[var] = {"min": float(res.min()), "max": float(res.max()), "abs_max": float(np.abs(res).max())}
        else:
            mag = np.linalg.norm(res, axis=1)
            summary[var] = {"min_magnitude": float(mag.min()), "max_magnitude": float(mag.max())}

    out: dict[str, Any] = {
        "mode": mode,
        "num_cases": len(cases),
        "variables": target_vars,
        "summary": summary,
    }
    if output_file:
        dst = Path(output_file).expanduser().resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        meshio.Mesh(points=meshes[0].points, cells=meshes[0].cells, point_data=combined_data).write(str(dst))
        out["written_to"] = str(dst)
    return out


# ----------------------------------------- derived stress & limit checks

def _stress_tensors_3x3(arr: np.ndarray) -> np.ndarray:
    """Convert Voigt 3-comp (2D), 6-comp (3D), or 9-comp stress arrays into (N, 3, 3) matrices."""
    a = np.asarray(arr, dtype=float)
    if a.ndim != 2:
        raise ValueError(f"Expected 2D stress array (N, 3|6|9), got shape {a.shape}")
    n, k = a.shape
    t = np.zeros((n, 3, 3), dtype=float)
    if k == 3:  # 2D Voigt: [sxx, syy, sxy]
        t[:, 0, 0] = a[:, 0]
        t[:, 1, 1] = a[:, 1]
        t[:, 0, 1] = t[:, 1, 0] = a[:, 2]
    elif k == 6:  # 3D Voigt: [sxx, syy, szz, sxy, syz, sxz]
        t[:, 0, 0] = a[:, 0]
        t[:, 1, 1] = a[:, 1]
        t[:, 2, 2] = a[:, 2]
        t[:, 0, 1] = t[:, 1, 0] = a[:, 3]
        t[:, 1, 2] = t[:, 2, 1] = a[:, 4]
        t[:, 0, 2] = t[:, 2, 0] = a[:, 5]
    elif k == 9:
        t = a.reshape(n, 3, 3)
    else:
        raise ValueError(f"Unsupported stress tensor component count {k}; expected 3, 6, or 9")
    return t


def limit_check(
    mesh: meshio.Mesh,
    variable: str,
    criterion: str = "threshold",
    limit: float | None = None,
    cohesion: float | None = None,
    friction_angle_deg: float = 30.0,
) -> dict[str, Any]:
    """Evaluate engineering stress invariants and pass/fail limit checks."""
    if variable not in mesh.point_data:
        raise ValueError(f"Variable '{variable}' not in point_data; available: {sorted(mesh.point_data)}")
    c = criterion.strip().lower()
    pts = np.asarray(mesh.points, dtype=float)
    raw = np.asarray(mesh.point_data[variable], dtype=float)

    if c == "threshold":
        vals = _extract_scalar_series(raw, None)
        worst_idx = int(np.argmax(np.abs(vals)))
        max_val = float(np.abs(vals[worst_idx]))
        res: dict[str, Any] = {
            "criterion": "threshold",
            "variable": variable,
            "max_abs_value": max_val,
            "worst_node_index": worst_idx,
            "worst_coordinates": [float(v) for v in pts[worst_idx]],
        }
        if limit is not None and limit > 0:
            res["limit"] = float(limit)
            res["utilization"] = float(max_val / limit)
            res["safety_factor"] = float(limit / max_val) if max_val > 0 else float("inf")
            res["passed"] = bool(max_val <= limit)
        return res

    tensors = _stress_tensors_3x3(raw)
    eigs = np.linalg.eigvalsh(tensors)  # sorted ascending: s3 <= s2 <= s1
    s3, s2, s1 = eigs[:, 0], eigs[:, 1], eigs[:, 2]
    sigma_m = (s1 + s2 + s3) / 3.0
    vm = np.sqrt(0.5 * ((s1 - s2) ** 2 + (s2 - s3) ** 2 + (s3 - s1) ** 2))
    tresca = s1 - s3

    if c == "von_mises":
        metric = vm
    elif c == "tresca":
        metric = tresca
    elif c == "triaxiality":
        metric = np.where(vm > 1e-12, sigma_m / vm, 0.0)
    elif c == "mohr_coulomb":
        if cohesion is None or cohesion <= 0:
            raise ValueError("mohr_coulomb criterion requires positive 'cohesion'")
        phi = math.radians(friction_angle_deg)
        sin_p, cos_p = math.sin(phi), math.cos(phi)
        # Mohr-Coulomb shear demand / capacity ratio (tension positive convention)
        demand = 0.5 * (s1 - s3) + 0.5 * (s1 + s3) * sin_p
        capacity = cohesion * cos_p
        metric = demand / capacity if capacity > 0 else np.zeros_like(demand)
    elif c == "reinforcement_demand":
        # Principal tensile stress demand (positive principal stresses > 0)
        metric = np.maximum(s1, 0.0)
    else:
        raise ValueError(
            f"Unknown criterion '{criterion}'. Use threshold, von_mises, tresca, "
            "triaxiality, mohr_coulomb, or reinforcement_demand."
        )

    worst_idx = int(np.argmax(metric))
    max_val = float(metric[worst_idx])
    out: dict[str, Any] = {
        "criterion": c,
        "variable": variable,
        "min": float(metric.min()),
        "max": max_val,
        "mean": float(metric.mean()),
        "worst_node_index": worst_idx,
        "worst_coordinates": [float(v) for v in pts[worst_idx]],
        "principal_stresses_at_worst": [float(s1[worst_idx]), float(s2[worst_idx]), float(s3[worst_idx])],
    }
    if c == "mohr_coulomb":
        out["cohesion"] = float(cohesion)
        out["friction_angle_deg"] = float(friction_angle_deg)
        out["passed"] = bool(max_val <= 1.0)
        out["safety_factor"] = float(1.0 / max_val) if max_val > 0 else float("inf")
    elif limit is not None and limit > 0:
        out["limit"] = float(limit)
        out["utilization"] = float(max_val / limit)
        out["safety_factor"] = float(limit / max_val) if max_val > 0 else float("inf")
        out["passed"] = bool(max_val <= limit)
    return out


# --------------------------------------------------- MPI partition merging

def merge_vtk_partitions(files: list[str], output_file: str) -> dict[str, Any]:
    """Merge per-rank MPI VTK/VTU partition files into one unified VTU/VTK mesh."""
    if not files:
        raise ValueError("files list must not be empty")
    meshes = [meshio.read(str(Path(f).expanduser().resolve())) for f in files]
    all_pts = []
    cells_by_type: dict[str, list[np.ndarray]] = {}
    common_vars = set(meshes[0].point_data)
    for m in meshes[1:]:
        common_vars &= set(m.point_data)
    pdata: dict[str, list[np.ndarray]] = {v: [] for v in sorted(common_vars)}

    offset = 0
    for m in meshes:
        pts = np.asarray(m.points, dtype=float)
        all_pts.append(pts)
        for block in m.cells:
            cells_by_type.setdefault(block.type, []).append(np.asarray(block.data, dtype=int) + offset)
        for v in pdata:
            pdata[v].append(np.asarray(m.point_data[v]))
        offset += len(pts)

    merged_pts = np.vstack(all_pts)
    merged_cells = [(ctype, np.vstack(blocks)) for ctype, blocks in cells_by_type.items()]
    merged_pdata = {v: np.concatenate(arrs, axis=0) for v, arrs in pdata.items()}

    dst = Path(output_file).expanduser().resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    meshio.Mesh(points=merged_pts, cells=merged_cells, point_data=merged_pdata).write(str(dst))
    return {
        "written_to": str(dst),
        "partitions_merged": len(files),
        "total_points": int(len(merged_pts)),
        "total_cells": int(sum(len(c) for _, c in merged_cells)),
        "point_variables": sorted(merged_pdata),
    }
