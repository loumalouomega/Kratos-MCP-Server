"""Post-processing tools: discover and read simulation results.

VTK/VTU files (the default output of our templates) are read with meshio;
statistics use numpy. Convergence information is parsed from job logs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio

from .. import jobs, logparse, post_analysis

_RESULT_PATTERNS = {
    "vtk": ("*.vtk", "*.vtu", "*.pvtu"),
    "ensight": ("*.case",),
    "xdmf": ("*.xdmf", "*.xmf"),
    "gid": ("*.post.bin", "*.post.res", "*.post.msh"),
    "hdf5": ("*.h5", "*.hdf5"),
    "json": ("*results*.json", "*output*.json"),
    "dat": ("*.dat", "*.csv"),
}


def _read_mesh(file: str):
    import meshio

    return meshio.read(file)


def _vector_stats(arr) -> dict[str, Any]:
    import numpy as np

    a = np.asarray(arr, dtype=float)
    stats: dict[str, Any] = {"shape": list(a.shape)}
    if a.ndim == 1:
        stats.update(min=float(a.min()), max=float(a.max()), mean=float(a.mean()))
        stats["abs_max"] = float(np.abs(a).max())
    else:
        mag = np.linalg.norm(a, axis=1)
        stats.update(
            min_magnitude=float(mag.min()), max_magnitude=float(mag.max()),
            mean_magnitude=float(mag.mean()),
            component_min=[float(v) for v in a.min(axis=0)],
            component_max=[float(v) for v in a.max(axis=0)],
        )
    return stats


def register(mcp) -> None:

    @mcp.tool()
    def results_list(case_dir: str) -> dict[str, Any]:
        """Discover result artifacts in a case directory (recursively):
        VTK/VTU files, GiD post files, HDF5, JSON results and point-output
        .dat/.csv files, sorted lexically by name (not physical time)."""
        case = Path(case_dir).expanduser().resolve()
        if not case.is_dir():
            return {"error": f"{case} is not a directory"}
        out: dict[str, list[str]] = {}
        for kind, patterns in _RESULT_PATTERNS.items():
            files: list[str] = []
            for pattern in patterns:
                files += [str(p.relative_to(case)) for p in case.rglob(pattern)]
            if files:
                out[kind] = sorted(set(files))
        return {"case_dir": str(case), "results": out}

    @mcp.tool()
    async def results_summary(file: str, variable: str | None = None) -> dict[str, Any]:
        """Summarise a VTK/VTU result file: number of points/cells, the
        variables present, and per-variable statistics (min/max/mean, or
        magnitude stats for vector fields). Optionally restrict to one
        variable."""
        p = Path(file).expanduser().resolve()
        if not p.is_file():
            return {"error": f"{p} does not exist"}
        try:
            mesh = await anyio.to_thread.run_sync(_read_mesh, str(p))
        except Exception as exc:
            return {"error": f"Could not read {p.name}: {exc}"}
        out: dict[str, Any] = {
            "file": str(p),
            "num_points": len(mesh.points),
            "num_cells": int(sum(len(block.data) for block in mesh.cells)),
            "point_variables": sorted(mesh.point_data),
            "cell_variables": sorted(mesh.cell_data),
        }
        stats: dict[str, Any] = {}
        for name, arr in mesh.point_data.items():
            if variable and name != variable:
                continue
            stats[name] = _vector_stats(arr)
        out["statistics"] = stats
        if variable and variable not in stats:
            out["warning"] = (f"Variable '{variable}' not found; available: "
                              f"{sorted(mesh.point_data)}")
        return out

    @mcp.tool()
    async def results_probe(
        file: str,
        variable: str,
        point: list[float] | None = None,
        node_index: int | None = None,
    ) -> dict[str, Any]:
        """Read the value of a variable at one location of a VTK/VTU result:
        either the mesh point nearest to 'point' [x, y, z], or the point at
        0-based index 'node_index'. Returns the value and the actual
        coordinates used."""
        import numpy as np

        p = Path(file).expanduser().resolve()
        if not p.is_file():
            return {"error": f"{p} does not exist"}
        try:
            mesh = await anyio.to_thread.run_sync(_read_mesh, str(p))
        except Exception as exc:
            return {"error": f"Could not read {p.name}: {exc}"}
        if variable not in mesh.point_data:
            return {"error": f"Variable '{variable}' not in file; available: "
                             f"{sorted(mesh.point_data)}"}
        pts = np.asarray(mesh.points, dtype=float)
        if node_index is not None:
            if not 0 <= node_index < len(pts):
                return {"error": f"node_index {node_index} out of range 0..{len(pts)-1}"}
            idx = node_index
            distance = 0.0
        elif point is not None:
            target = np.zeros(3)
            target[: len(point)] = point
            dists = np.linalg.norm(pts - target, axis=1)
            idx = int(dists.argmin())
            distance = float(dists[idx])
        else:
            return {"error": "Provide either 'point' [x, y, z] or 'node_index'"}
        value = np.asarray(mesh.point_data[variable])[idx]
        return {
            "variable": variable,
            "node_index": int(idx),
            "coordinates": [float(v) for v in pts[idx]],
            "distance_from_query": distance,
            "value": value.tolist() if hasattr(value, "tolist") else float(value),
        }

    @mcp.tool()
    def results_convergence(
        job_id: str | None = None, log_file: str | None = None
    ) -> dict[str, Any]:
        """Extract convergence information from a simulation log (by job_id
        or explicit log file path): per-step nonlinear (or CoSimulation coupling) iteration counts,
        residual ratios, and which steps converged."""
        if job_id:
            try:
                text = jobs.log_path(job_id).read_text(errors="replace")
            except (KeyError, OSError) as exc:
                return {"error": str(exc)}
        elif log_file:
            p = Path(log_file).expanduser().resolve()
            if not p.is_file():
                return {"error": f"{p} does not exist"}
            text = p.read_text(errors="replace")
        else:
            return {"error": "Provide either job_id or log_file"}
        result = logparse.convergence(text)
        result.update(logparse.progress(text))
        return result

    @mcp.tool()
    async def results_time_history(source: str | list[dict[str, Any]], variable: str,
                                   association: str = "point", point: list[float] | None = None,
                                   entity_index: int | None = None, series: str | None = None,
                                   csv_file: str | None = None) -> dict[str, Any]:
        """Probe a physical-time series from an index path or explicit file/time records; optionally export CSV."""
        from .. import result_series
        try:
            return await anyio.to_thread.run_sync(lambda: result_series.history(
                source, variable, association, point, entity_index, series, csv_file))
        except Exception as exc:
            return {"error": str(exc)}

    @mcp.tool()
    async def results_compare(reference: str | list[dict[str, Any]], candidate: str | list[dict[str, Any]],
                              variable: str, mode: str = "field", association: str = "point",
                              reference_series: str | None = None, candidate_series: str | None = None,
                              point: list[float] | None = None, entity_index: int | None = None,
                              atol: float = 1e-8, rtol: float = 1e-5, time_atol: float = 1e-12,
                              csv_file: str | None = None) -> dict[str, Any]:
        """Compare histories or matching-mesh fields at matching physical times without interpolation."""
        from .. import result_series
        try:
            return await anyio.to_thread.run_sync(lambda: result_series.compare(
                reference, candidate, variable, mode, association, reference_series, candidate_series,
                point, entity_index, atol, rtol, time_atol, csv_file))
        except Exception as exc:
            return {"error": str(exc)}

    @mcp.tool()
    async def results_hotspots(
        file: str,
        variable: str,
        top_k: int = 10,
        mode: str = "abs_max",
        component: str | int | None = None,
        min_separation: float = 0.0,
    ) -> dict[str, Any]:
        """Return top-k ranked nodal extrema (max, min, or abs_max) of a scalar,
        vector magnitude, or component in a VTK/VTU result file, with optional
        minimum spatial separation between reported hot spots."""
        p = Path(file).expanduser().resolve()
        if not p.is_file():
            return {"error": f"{p} does not exist"}
        try:
            mesh = await anyio.to_thread.run_sync(_read_mesh, str(p))
            return await anyio.to_thread.run_sync(
                lambda: post_analysis.ranked_hotspots(
                    mesh, variable, top_k=top_k, mode=mode,
                    component=component, min_separation=min_separation,
                )
            )
        except Exception as exc:
            return {"error": str(exc)}

    @mcp.tool()
    async def results_integrate(file: str, variable: str) -> dict[str, Any]:
        """Integrate a nodal scalar or vector field over all cells of a VTK/VTU
        result file: returns total_measure (length/area/volume), integral,
        average, and (on lines/surfaces) surface_flux or normal_resultant."""
        p = Path(file).expanduser().resolve()
        if not p.is_file():
            return {"error": f"{p} does not exist"}
        try:
            mesh = await anyio.to_thread.run_sync(_read_mesh, str(p))
            return await anyio.to_thread.run_sync(lambda: post_analysis.integrate_field(mesh, variable))
        except Exception as exc:
            return {"error": str(exc)}

    @mcp.tool()
    async def results_flow_balance(
        boundaries: list[dict[str, Any]],
        velocity_variable: str = "VELOCITY",
        density: float = 1.0,
    ) -> dict[str, Any]:
        """Compute volumetric and mass flow rates across named boundary VTK/VTU
        files (each entry: {'name', 'file', optional 'sign': 1.0|-1.0}) and
        report net mass/volumetric imbalance."""
        try:
            return await anyio.to_thread.run_sync(
                lambda: post_analysis.flow_balance(
                    boundaries, velocity_variable=velocity_variable, density=density,
                )
            )
        except Exception as exc:
            return {"error": str(exc)}

    @mcp.tool()
    async def results_combine_load_cases(
        cases: list[dict[str, Any]],
        mode: str = "linear",
        variables: list[str] | None = None,
        output_file: str | None = None,
    ) -> dict[str, Any]:
        """Combine multiple VTK/VTU results on identical meshes: each entry is
        {'file', optional 'factor': 1.0}; mode is 'linear' (weighted sum),
        'max', 'min', or 'abs_max' envelope. Optionally writes combined VTU/VTK."""
        try:
            return await anyio.to_thread.run_sync(
                lambda: post_analysis.combine_load_cases(
                    cases, mode=mode, variables=variables, output_file=output_file,
                )
            )
        except Exception as exc:
            return {"error": str(exc)}

    @mcp.tool()
    async def results_limit_check(
        file: str,
        variable: str,
        criterion: str = "threshold",
        limit: float | None = None,
        cohesion: float | None = None,
        friction_angle_deg: float = 30.0,
    ) -> dict[str, Any]:
        """Evaluate engineering criteria and safety factors on a VTK/VTU result:
        criterion is 'threshold' (any scalar/vector vs limit), 'von_mises',
        'tresca', 'triaxiality', 'mohr_coulomb' (needs cohesion &
        friction_angle_deg), or 'reinforcement_demand' (principal tensile stress)."""
        p = Path(file).expanduser().resolve()
        if not p.is_file():
            return {"error": f"{p} does not exist"}
        try:
            mesh = await anyio.to_thread.run_sync(_read_mesh, str(p))
            return await anyio.to_thread.run_sync(
                lambda: post_analysis.limit_check(
                    mesh, variable, criterion=criterion, limit=limit,
                    cohesion=cohesion, friction_angle_deg=friction_angle_deg,
                )
            )
        except Exception as exc:
            return {"error": str(exc)}

    @mcp.tool()
    async def results_merge_partitions(
        files: list[str],
        output_file: str,
    ) -> dict[str, Any]:
        """Merge per-rank MPI VTK/VTU partition files into one unified VTU/VTK
        file for single-file summary, probing, and rendering."""
        try:
            return await anyio.to_thread.run_sync(
                lambda: post_analysis.merge_vtk_partitions(files, output_file)
            )
        except Exception as exc:
            return {"error": str(exc)}
