"""Pure-Python engineering calculators and authoring helpers (no Kratos import).

Provides:
- Beam & truss cross-section property calculator (CROSS_AREA, I22, I33, TORSIONAL_INERTIA)
- Rayleigh damping (alpha, beta) calculator from two target frequencies
- Shell laminate ply-stack builder
- FreeCAD .FCMat material card parser with SI unit conversion and mu = rho * nu
- Convective CFL time-step estimator from an MDPA mesh
- Linear solver advisor from DOF estimate, physics, and serial/MPI mode
"""

from __future__ import annotations

import configparser
import math
import re
from pathlib import Path
from typing import Any

import numpy as np

from . import mdpa as mdpa_mod


# ------------------------------------------------------------ beam sections

def compute_beam_section(shape: str, dimensions: dict[str, float]) -> dict[str, Any]:
    """Compute structural beam/truss cross-section properties in SI units.

    Supported shapes:
    - 'rectangular': width b, height h
    - 'hollow_rectangular' / 'box': b, h, t (uniform wall) or tw, tf
    - 'circular': r (radius) or d (diameter)
    - 'pipe' / 'hollow_circular': r_outer + r_inner, or d_outer + t
    - 'i_beam' / 'h_beam': b (flange width), h (total depth), tw (web), tf (flange)
    - 't_section': b, h, tw, tf
    - 'l_angle': b, h, t
    - 'c_channel': b, h, tw, tf
    """
    s = shape.strip().lower().replace("-", "_")
    d = {k.lower(): float(v) for k, v in dimensions.items()}

    def req(key: str) -> float:
        if key not in d or d[key] <= 0:
            raise ValueError(f"Shape '{shape}' requires positive '{key}'")
        return d[key]

    if s == "rectangular":
        b, h = req("b"), req("h")
        area = b * h
        i33 = b * h**3 / 12.0   # strong axis (bending in y)
        i22 = h * b**3 / 12.0   # weak axis (bending in z)
        a_max, a_min = max(b, h), min(b, h)
        r = a_min / a_max
        # Roark's approximation for rectangular Saint-Venant torsion constant
        j = a_max * a_min**3 * (1.0 / 3.0 - 0.21 * r * (1.0 - r**4 / 12.0))
        ay = area * 5.0 / 6.0
        az = area * 5.0 / 6.0
    elif s in ("hollow_rectangular", "box"):
        b, h = req("b"), req("h")
        tw = d.get("tw", d.get("t", 0.0))
        tf = d.get("tf", d.get("t", 0.0))
        if tw <= 0 or tf <= 0 or 2 * tw >= b or 2 * tf >= h:
            raise ValueError("Box section requires 0 < 2*tw < b and 0 < 2*tf < h")
        bi, hi = b - 2 * tw, h - 2 * tf
        area = b * h - bi * hi
        i33 = (b * h**3 - bi * hi**3) / 12.0
        i22 = (h * b**3 - hi * bi**3) / 12.0
        bm, hm = b - tw, h - tf
        # Bredt's formula for thin-walled closed box
        j = (2.0 * (bm * hm) ** 2) / (bm / tf + hm / tw)
        ay = 2.0 * h * tw
        az = 2.0 * b * tf
    elif s == "circular":
        r = d["r"] if "r" in d and d["r"] > 0 else req("d") / 2.0
        area = math.pi * r**2
        i33 = i22 = math.pi * r**4 / 4.0
        j = math.pi * r**4 / 2.0
        ay = az = area * 0.9
    elif s in ("pipe", "hollow_circular"):
        ro = d["r_outer"] if "r_outer" in d and d["r_outer"] > 0 else req("d_outer") / 2.0
        if "r_inner" in d:
            ri = d["r_inner"]
        elif "d_inner" in d:
            ri = d["d_inner"] / 2.0
        elif "t" in d:
            ri = ro - d["t"]
        else:
            raise ValueError("Pipe section requires r_inner, d_inner, or wall thickness t")
        if not (0 < ri < ro):
            raise ValueError("Pipe section requires 0 < r_inner < r_outer")
        area = math.pi * (ro**2 - ri**2)
        i33 = i22 = math.pi * (ro**4 - ri**4) / 4.0
        j = math.pi * (ro**4 - ri**4) / 2.0
        ay = az = area * 0.5
    elif s in ("i_beam", "h_beam"):
        b, h, tw, tf = req("b"), req("h"), req("tw"), req("tf")
        if 2 * tf >= h or tw >= b:
            raise ValueError("I/H-beam requires 2*tf < h and tw < b")
        hw = h - 2 * tf
        area = 2 * b * tf + hw * tw
        i33 = (b * h**3 - (b - tw) * hw**3) / 12.0
        i22 = (2 * tf * b**3 + hw * tw**3) / 12.0
        j = (2 * b * tf**3 + (h - tf) * tw**3) / 3.0
        ay = hw * tw
        az = 2 * b * tf * 5.0 / 6.0
    elif s == "t_section":
        b, h, tw, tf = req("b"), req("h"), req("tw"), req("tf")
        if tf >= h or tw >= b:
            raise ValueError("T-section requires tf < h and tw < b")
        hw = h - tf
        af, aw = b * tf, hw * tw
        area = af + aw
        yf, yw = h - tf / 2.0, hw / 2.0
        yc = (af * yf + aw * yw) / area
        i33 = (b * tf**3 / 12.0 + af * (yf - yc) ** 2) + (tw * hw**3 / 12.0 + aw * (yw - yc) ** 2)
        i22 = (tf * b**3 + hw * tw**3) / 12.0
        j = (b * tf**3 + hw * tw**3) / 3.0
        ay = hw * tw
        az = b * tf * 5.0 / 6.0
    elif s == "l_angle":
        b, h, t = req("b"), req("h"), req("t")
        if t >= b or t >= h:
            raise ValueError("L-angle requires t < b and t < h")
        a1, a2 = b * t, (h - t) * t
        area = a1 + a2
        xc = (a1 * (b / 2.0) + a2 * (t / 2.0)) / area
        yc = (a1 * (t / 2.0) + a2 * (t + (h - t) / 2.0)) / area
        i33 = (b * t**3 / 12.0 + a1 * (t / 2.0 - yc) ** 2) + (t * (h - t) ** 3 / 12.0 + a2 * (t + (h - t) / 2.0 - yc) ** 2)
        i22 = (t * b**3 / 12.0 + a1 * (b / 2.0 - xc) ** 2) + ((h - t) * t**3 / 12.0 + a2 * (t / 2.0 - xc) ** 2)
        j = (b + h - t) * t**3 / 3.0
        ay = h * t
        az = b * t
    elif s == "c_channel":
        b, h, tw, tf = req("b"), req("h"), req("tw"), req("tf")
        if 2 * tf >= h or tw >= b:
            raise ValueError("C-channel requires 2*tf < h and tw < b")
        hw = h - 2 * tf
        aw, af = hw * tw, b * tf
        area = aw + 2 * af
        xc = (aw * (tw / 2.0) + 2 * af * (b / 2.0)) / area
        i33 = (b * h**3 - (b - tw) * hw**3) / 12.0
        i22 = (hw * tw**3 / 12.0 + aw * (tw / 2.0 - xc) ** 2) + 2 * (tf * b**3 / 12.0 + af * (b / 2.0 - xc) ** 2)
        j = (2 * b * tf**3 + (h - tf) * tw**3) / 3.0
        ay = hw * tw
        az = 2 * b * tf * 5.0 / 6.0
    else:
        raise ValueError(
            f"Unknown beam section shape '{shape}'. Supported: rectangular, "
            "hollow_rectangular, circular, pipe, i_beam, t_section, l_angle, c_channel."
        )

    return {
        "shape": s,
        "variables": {
            "CROSS_AREA": float(area),
            "I22": float(i22),
            "I33": float(i33),
            "TORSIONAL_INERTIA": float(j),
            "AREA_EFFECTIVE_Y": float(ay),
            "AREA_EFFECTIVE_Z": float(az),
        },
    }


# --------------------------------------------------------- rayleigh damping

def compute_rayleigh_damping(
    f1: float,
    f2: float,
    zeta1: float,
    zeta2: float | None = None,
) -> dict[str, Any]:
    """Compute Rayleigh damping coefficients (alpha, beta) from two frequencies (Hz)."""
    if f1 <= 0 or f2 <= 0:
        raise ValueError("Frequencies f1 and f2 must be positive (Hz)")
    if math.isclose(f1, f2, rel_tol=1e-9):
        raise ValueError("Frequencies f1 and f2 must be distinct")
    z2 = zeta1 if zeta2 is None else zeta2
    if zeta1 < 0 or z2 < 0:
        raise ValueError("Damping ratios zeta1 and zeta2 must be non-negative")
    w1, w2 = 2.0 * math.pi * f1, 2.0 * math.pi * f2
    denom = w2**2 - w1**2
    alpha = 2.0 * w1 * w2 * (zeta1 * w2 - z2 * w1) / denom
    beta = 2.0 * (z2 * w2 - zeta1 * w1) / denom
    return {
        "f1_hz": float(f1),
        "f2_hz": float(f2),
        "omega1_rad_s": float(w1),
        "omega2_rad_s": float(w2),
        "zeta1": float(zeta1),
        "zeta2": float(z2),
        "variables": {
            "RAYLEIGH_ALPHA": float(alpha),
            "RAYLEIGH_BETA": float(beta),
        },
    }


# ---------------------------------------------------------- shell laminates

def build_shell_laminate(plies: list[dict[str, Any]]) -> dict[str, Any]:
    """Build Kratos shell laminate metadata and composite ply table from a ply list.

    Each ply dict needs 'thickness' (>0) and 'angle_deg' (default 0.0), plus
    optional material overrides (YOUNG_MODULUS, POISSON_RATIO, DENSITY, etc.).
    """
    if not plies:
        raise ValueError("Laminate requires at least one ply")
    layers = []
    total_thickness = 0.0
    angles = []
    thicknesses = []
    for idx, ply in enumerate(plies):
        t = float(ply.get("thickness", 0.0))
        if t <= 0:
            raise ValueError(f"ply[{idx}] requires positive thickness")
        angle = float(ply.get("angle_deg", 0.0))
        total_thickness += t
        angles.append(angle)
        thicknesses.append(t)
        layers.append({
            "ply_index": idx,
            "thickness": t,
            "angle_deg": angle,
            "variables": dict(ply.get("variables", {})),
        })
    symmetric = (
        all(math.isclose(a, b, abs_tol=1e-9) for a, b in zip(angles, reversed(angles)))
        and all(math.isclose(a, b, rel_tol=1e-9) for a, b in zip(thicknesses, reversed(thicknesses)))
    )
    return {
        "num_plies": len(layers),
        "total_thickness": float(total_thickness),
        "symmetric": symmetric,
        "angles_deg": angles,
        "variables": {
            "THICKNESS": float(total_thickness),
            "SHELL_ORTHOTROPIC_LAYERS": [
                [layer["thickness"], layer["angle_deg"]] for layer in layers
            ],
        },
        "plies": layers,
    }


# -------------------------------------------------- FreeCAD .FCMat importer

_UNIT_FACTORS: dict[str, float] = {
    # Pressure / stress / modulus -> Pa
    "pa": 1.0,
    "kpa": 1e3,
    "mpa": 1e6,
    "gpa": 1e9,
    "n/m^2": 1.0,
    "n/mm^2": 1e6,
    # Density -> kg/m^3
    "kg/m^3": 1.0,
    "kg/m3": 1.0,
    "g/cm^3": 1e3,
    "g/cm3": 1e3,
    "kg/mm^3": 1e9,
    "t/mm^3": 1e12,
    # Conductivity -> W/(m*K)
    "w/m/k": 1.0,
    "w/(m*k)": 1.0,
    "w/m*k": 1.0,
    # Specific heat -> J/(kg*K)
    "j/kg/k": 1.0,
    "j/(kg*k)": 1.0,
    "kj/kg/k": 1e3,
    "kj/(kg*k)": 1e3,
    # Thermal expansion -> 1/K
    "1/k": 1.0,
    "um/m/k": 1e-6,
    "µm/m/k": 1e-6,
    "mm/mm/k": 1.0,
    # Viscosity -> Pa*s or m^2/s
    "pa*s": 1.0,
    "pa·s": 1.0,
    "mpa*s": 1e-3,
    "cp": 1e-3,
    "m^2/s": 1.0,
    "mm^2/s": 1e-6,
    "cst": 1e-6,
}

_QTY_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*?)\s*$")


def _parse_quantity(raw: str) -> tuple[float, str]:
    m = _QTY_RE.match(raw.strip())
    if not m:
        raise ValueError(f"Cannot parse numeric quantity: {raw!r}")
    val = float(m.group(1))
    unit = m.group(2).strip()
    if not unit:
        return val, ""
    key = unit.lower().replace(" ", "")
    factor = _UNIT_FACTORS.get(key)
    if factor is None:
        return val, unit
    return val * factor, unit


_FCMAT_MAP: dict[str, str] = {
    "youngsmodulus": "YOUNG_MODULUS",
    "poissonratio": "POISSON_RATIO",
    "density": "DENSITY",
    "thermalconductivity": "CONDUCTIVITY",
    "specificheat": "SPECIFIC_HEAT",
    "thermalexpansioncoefficient": "THERMAL_EXPANSION_COEFFICIENT",
    "yieldstrength": "YIELD_STRESS",
    "dynamicviscosity": "DYNAMIC_VISCOSITY",
}


def parse_freecad_material_card(text: str) -> dict[str, Any]:
    """Parse a FreeCAD .FCMat card into Kratos SI material variables + provenance."""
    cp = configparser.ConfigParser(interpolation=None)
    cp.read_string(text)
    flat: dict[str, str] = {}
    for section in cp.sections():
        for k, v in cp.items(section):
            flat[k.lower()] = v.strip()

    variables: dict[str, float] = {}
    conversions: list[str] = []
    for fc_key, kratos_var in _FCMAT_MAP.items():
        if fc_key in flat and flat[fc_key]:
            val, unit = _parse_quantity(flat[fc_key])
            variables[kratos_var] = val
            if unit:
                conversions.append(f"{kratos_var}: {flat[fc_key]} -> {val} (SI)")

    # Derive DYNAMIC_VISCOSITY = DENSITY * KINEMATIC_VISCOSITY if needed
    if "DYNAMIC_VISCOSITY" not in variables and "kinematicviscosity" in flat and "DENSITY" in variables:
        nu, unit = _parse_quantity(flat["kinematicviscosity"])
        mu = variables["DENSITY"] * nu
        variables["DYNAMIC_VISCOSITY"] = mu
        conversions.append(f"DYNAMIC_VISCOSITY derived as rho*nu = {variables['DENSITY']}*{nu} = {mu} Pa*s")

    if not variables:
        raise ValueError("No recognized material properties found in FreeCAD .FCMat card")

    return {
        "name": flat.get("name", "FreeCADMaterial"),
        "source": flat.get("reference", flat.get("sourcereference", "FreeCAD .FCMat")),
        "description": flat.get("description", ""),
        "variables": variables,
        "conversions": conversions,
    }


# ---------------------------------------------- CFL time-step estimator

def estimate_timestep(
    mesh: mdpa_mod.Mdpa,
    velocity: float,
    courant: float = 0.5,
    safety: float = 0.8,
    end_time: float | None = None,
    output_interval: int = 1,
    num_fields: int = 2,
) -> dict[str, Any]:
    """Estimate convective time step dt = safety * courant * h / |U| from an MDPA mesh."""
    if velocity <= 0:
        raise ValueError("velocity must be positive")
    if courant <= 0 or safety <= 0:
        raise ValueError("courant and safety must be positive")
    if not mesh.nodes:
        raise ValueError("Mesh has no nodes")

    min_edge = float("inf")
    edge_count = 0
    for by_id in mesh.elements.values():
        for _pid, nids in by_id.values():
            n = len(nids)
            if n < 2:
                continue
            pts = np.array([mesh.nodes[nid] for nid in nids if nid in mesh.nodes], dtype=float)
            if len(pts) < 2:
                continue
            # Check perimeter/adjacent edges (fast and accurate for all cell shapes)
            for i in range(len(pts)):
                for j in range(i + 1, min(len(pts), i + 4)):
                    length = float(np.linalg.norm(pts[j] - pts[i]))
                    if length > 1e-15:
                        if length < min_edge:
                            min_edge = length
                        edge_count += 1

    bbox = mesh.bounding_box()
    assert bbox is not None
    dims = [bbox["max"][i] - bbox["min"][i] for i in range(3)]
    diag = float(math.sqrt(sum(d * d for d in dims)))

    if math.isfinite(min_edge) and edge_count > 0:
        h = min_edge
        basis = "shortest_element_edge"
    else:
        h = diag / max(1.0, len(mesh.nodes) ** (1.0 / 3.0))
        basis = "bounding_box_fallback"

    dt = safety * courant * h / velocity
    flow_through = diag / velocity if diag > 0 else None
    out: dict[str, Any] = {
        "h_min": float(h),
        "h_basis": basis,
        "domain_diagonal": float(diag),
        "velocity": float(velocity),
        "courant": float(courant),
        "safety": float(safety),
        "recommended_dt": float(dt),
        "flow_through_time": float(flow_through) if flow_through is not None else None,
    }
    if end_time is not None and end_time > 0:
        steps = int(math.ceil(end_time / dt))
        frames = max(1, steps // max(1, int(output_interval)))
        # Rough ASCII VTK storage estimate: ~64 bytes/node/field + ~40 bytes/node coords
        bytes_per_frame = len(mesh.nodes) * (40 + 64 * max(1, num_fields))
        out["end_time"] = float(end_time)
        out["estimated_steps"] = steps
        out["estimated_frames"] = frames
        out["estimated_storage_mb"] = round(frames * bytes_per_frame / (1024 * 1024), 3)
    return out


# --------------------------------------------------------- solver advisor

def advise_solver(
    num_nodes: int,
    domain_size: int = 2,
    physics: str = "structural",
    mpi_ranks: int = 1,
    has_mkl: bool = False,
) -> dict[str, Any]:
    """Recommend a linear solver preset from mesh size, physics, and parallelism."""
    if num_nodes <= 0:
        raise ValueError("num_nodes must be positive")
    if mpi_ranks < 1:
        raise ValueError("mpi_ranks must be >= 1")
    p = physics.strip().lower()
    dofs_per_node = {
        "thermal": 1,
        "potential_flow": 1,
        "structural": 3 if domain_size == 3 else 2,
        "shell": 6,
        "beam": 6 if domain_size == 3 else 3,
        "fluid": 4 if domain_size == 3 else 3,
        "geomechanics": (4 if domain_size == 3 else 3),
    }.get(p, domain_size)
    est_dofs = num_nodes * dofs_per_node

    warnings: list[str] = []
    if mpi_ranks > 1:
        if est_dofs < 50_000:
            preset = "klu"
            rationale = "Small/medium MPI problem: Trilinos KLU direct solver is robust without tuning."
        elif p in ("thermal", "potential_flow"):
            preset = "ml"
            rationale = "Large symmetric MPI problem: Trilinos ML algebraic multigrid scales well."
        else:
            preset = "amgcl_mpi"
            rationale = "Large MPI problem: distributed AMGCL scales across ranks."
        warnings.append(
            "Serial-only solvers (LinearSolversApplication.sparse_lu, skyline_lu_factorization) "
            "are invalid when mpi_ranks > 1."
        )
    else:
        if est_dofs <= 30_000:
            preset = "pardiso_lu" if has_mkl else "sparse_lu"
            rationale = (
                "Small/medium serial problem: direct sparse LU is fast and requires no convergence tuning."
            )
        elif p in ("thermal", "potential_flow"):
            preset = "cg"
            rationale = "Large symmetric positive-definite serial system: Conjugate Gradient with diagonal/ILU0 preconditioner."
        elif p in ("structural", "shell", "beam") and domain_size == 3:
            preset = "amgcl_rigid_body"
            rationale = "Large 3D structural/shell problem: AMGCL with nodal coordinates handles rigid-body near-nullspace modes."
        elif p == "fluid":
            preset = "amgcl"
            rationale = "Large serial CFD problem: AMGCL with ILU0 smoother and GMRES/BiCGSTAB."
        else:
            preset = "amgcl"
            rationale = "Large serial problem: AMGCL algebraic multigrid scales better than direct factorization."

    return {
        "estimated_dofs": est_dofs,
        "physics": p,
        "domain_size": domain_size,
        "mpi_ranks": mpi_ranks,
        "recommended_preset": preset,
        "rationale": rationale,
        "warnings": warnings,
    }
