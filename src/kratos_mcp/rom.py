"""Pure-Python scaffolding, parameter sampling, and validation for Kratos RomApplication.

Supports the ``RomManager`` training / HROM / online lifecycle without importing
Kratos in the MCP server process.
"""

from __future__ import annotations

import itertools
from typing import Any

import numpy as np

REQUIRED_APPLICATIONS: tuple[str, ...] = (
    "RomApplication",
    "LinearSolversApplication",
)

SUPPORTED_STAGES: frozenset[str] = frozenset({
    "FOM",
    "ROM",
    "HROM",
    "run_HROM",
})


def sample_parameters(
    axes: dict[str, list[float] | dict[str, float]],
    method: str = "latin_hypercube",
    num_samples: int = 8,
    seed: int = 42,
) -> list[dict[str, float]]:
    """Sample a multi-dimensional parameter space for ROM training/validation.

    Each axis value is either:
    - a ``{"min": a, "max": b}`` range dict (for latin_hypercube or grid), or
    - an explicit list of discrete values (for grid).
    """
    if not axes:
        raise ValueError("axes must not be empty")
    m = method.strip().lower()
    if m not in ("latin_hypercube", "grid"):
        raise ValueError("method must be 'latin_hypercube' or 'grid'")

    names = sorted(axes)
    if m == "grid":
        grids: list[list[float]] = []
        for k in names:
            spec = axes[k]
            if isinstance(spec, dict):
                lo, hi = float(spec["min"]), float(spec["max"])
                n = int(spec.get("count", max(2, round(num_samples ** (1.0 / len(names))))))
                grids.append([float(v) for v in np.linspace(lo, hi, n)])
            else:
                grids.append([float(v) for v in spec])
        return [dict(zip(names, combo)) for combo in itertools.product(*grids)]

    if num_samples < 1:
        raise ValueError("num_samples must be >= 1")
    rng = np.random.default_rng(seed)
    cols: dict[str, np.ndarray] = {}
    for k in names:
        spec = axes[k]
        if isinstance(spec, dict):
            lo, hi = float(spec["min"]), float(spec["max"])
        else:
            lo, hi = float(min(spec)), float(max(spec))
        # Stratified 1D Latin Hypercube permutation
        u = (np.arange(num_samples) + rng.random(num_samples)) / num_samples
        rng.shuffle(u)
        cols[k] = lo + u * (hi - lo)
    return [{k: float(cols[k][i]) for k in names} for i in range(num_samples)]


def build_rom_parameters(
    project_parameters_file: str = "ProjectParameters.json",
    train_samples: list[dict[str, float]] | None = None,
    validation_samples: list[dict[str, float]] | None = None,
    stages: list[str] | None = None,
    svd_truncation_tolerance: float = 1e-6,
    nodal_unknowns: list[str] | None = None,
    number_of_rom_dofs: int | None = None,
) -> dict[str, Any]:
    """Build a RomManager-compatible RomParameters.json configuration."""
    stage_list = stages or ["FOM", "ROM"]
    bad = [s for s in stage_list if s not in SUPPORTED_STAGES]
    if bad:
        raise ValueError(f"Unsupported ROM stage(s) {bad}. Supported: {sorted(SUPPORTED_STAGES)}")
    if not (0 < svd_truncation_tolerance < 1):
        raise ValueError("svd_truncation_tolerance must be in (0, 1)")

    return {
        "general_rom_manager_parameters": {
            "project_parameters_name": project_parameters_file,
            "ROM": {
                "svd_truncation_tolerance": float(svd_truncation_tolerance),
                "nodal_unknowns": nodal_unknowns or ["DISPLACEMENT_X", "DISPLACEMENT_Y"],
                "number_of_rom_dofs": number_of_rom_dofs,
                "rom_bns_settings": {
                    "monotonicity_preserving": False,
                },
            },
            "HROM": {
                "element_selection_type": "empirical_cubature",
                "element_selection_svd_truncation_tolerance": float(svd_truncation_tolerance),
                "include_conditions_model_parts_list": [],
                "include_elements_model_parts_list": [],
            },
            "stages": stage_list,
            "training_parameters": train_samples or [],
            "validation_parameters": validation_samples or [],
        }
    }


def validate_rom_parameters(params: dict[str, Any]) -> dict[str, Any]:
    """Static validation of a RomParameters.json dict."""
    issues: list[str] = []
    root = params.get("general_rom_manager_parameters")
    if not isinstance(root, dict):
        return {"valid": False, "issues": ["Missing 'general_rom_manager_parameters' object"]}
    if not root.get("project_parameters_name"):
        issues.append("Missing 'project_parameters_name'")
    rom = root.get("ROM", {})
    if not rom.get("nodal_unknowns"):
        issues.append("ROM.nodal_unknowns must be a non-empty list of DOF variable names")
    tol = rom.get("svd_truncation_tolerance")
    if tol is not None and not (0 < float(tol) < 1):
        issues.append(f"ROM.svd_truncation_tolerance must be in (0, 1), got {tol!r}")
    return {"valid": not issues, "issues": issues}
