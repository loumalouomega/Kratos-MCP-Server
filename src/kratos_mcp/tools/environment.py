"""Introspection tools: what does this Kratos installation provide?"""

from __future__ import annotations

import importlib.metadata
from typing import Any

import anyio

from .. import bridge, kratos_env, mpi_launch, process_catalog, source_catalog

# Curated map of solver_type values per analysis type. Grounded in the
# python_solvers_wrapper_* factories of each application; extended
# dynamically with the *_solver.py modules found in the source tree.
KNOWN_SOLVERS: dict[str, dict[str, str]] = {
    "structural": {
        "Static": "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_static_solver",
        "Dynamic": "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_implicit_dynamic_solver",
        "explicit_dynamic": "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_explicit_dynamic_solver",
        "eigen_value": "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_eigensolver",
        "harmonic_analysis": "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_harmonic_analysis_solver",
        "prebuckling": "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_prebuckling_solver",
        "formfinding": "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_formfinding_solver",
        "contact_static": "KratosMultiphysics.ContactStructuralMechanicsApplication.contact_structural_mechanics_static_solver",
        "contact_dynamic": "KratosMultiphysics.ContactStructuralMechanicsApplication.contact_structural_mechanics_implicit_dynamic_solver",
    },
    "thermal": {
        "transient": "KratosMultiphysics.ConvectionDiffusionApplication.convection_diffusion_transient_solver",
        "stationary": "KratosMultiphysics.ConvectionDiffusionApplication.convection_diffusion_stationary_solver",
        "conjugate_heat_transfer": "KratosMultiphysics.ConvectionDiffusionApplication.conjugate_heat_transfer_solver",
        "coupled_fluid_thermal": "KratosMultiphysics.ConvectionDiffusionApplication.coupled_fluid_thermal_solver",
        "coupled_structural_thermal": "KratosMultiphysics.ConvectionDiffusionApplication.coupled_structural_thermal_solver",
    },
    "fluid": {
        "Monolithic": "KratosMultiphysics.FluidDynamicsApplication.navier_stokes_monolithic_solver",
        "FractionalStep": "KratosMultiphysics.FluidDynamicsApplication.navier_stokes_solver_fractionalstep",
        "Embedded": "KratosMultiphysics.FluidDynamicsApplication.navier_stokes_embedded_solver",
        "CompressibleExplicit": "KratosMultiphysics.FluidDynamicsApplication.navier_stokes_compressible_explicit_solver",
        "LowMach": "KratosMultiphysics.FluidDynamicsApplication.navier_stokes_low_mach_solver",
        "TwoFluids": "KratosMultiphysics.FluidDynamicsApplication.navier_stokes_two_fluids_solver",
        "Stokes": "KratosMultiphysics.FluidDynamicsApplication.stokes_solver_monolithic",
        "ALE": "KratosMultiphysics.FluidDynamicsApplication.navier_stokes_ale_fluid_solver",
    },
    "potential_flow": {
        "potential_flow": "KratosMultiphysics.CompressiblePotentialFlowApplication.potential_flow_solver",
    },
    "geomechanics": {
        "U_Pw": "KratosMultiphysics.GeoMechanicsApplication.geomechanics_U_Pw_solver",
        "Pw": "KratosMultiphysics.GeoMechanicsApplication.geomechanics_Pw_solver",
    },
    "shallow_water": {
        "shallow_water": "KratosMultiphysics.ShallowWaterApplication.shallow_water_base_solver",
    },
    "rans": {
        "rans": "KratosMultiphysics.RANSApplication.rans_monolithic_solver",
    },
    "mpm": {
        "mpm": "KratosMultiphysics.MPMApplication.mpm_implicit_dynamic_solver",
    },
}

_ANALYSIS_APPS = {
    "structural": "StructuralMechanicsApplication",
    "thermal": "ConvectionDiffusionApplication",
    "fluid": "FluidDynamicsApplication",
    "potential_flow": "CompressiblePotentialFlowApplication",
    "geomechanics": "GeoMechanicsApplication",
    "shallow_water": "ShallowWaterApplication",
    "rans": "RANSApplication",
    "mpm": "MPMApplication",
    "dem": "DEMApplication",
    "fsi": "FSIApplication",
    "optimization": "OptimizationApplication",
}


async def _bridge_op(op: str, args: dict[str, Any] | None = None, timeout: float = 120.0) -> Any:
    try:
        return await anyio.to_thread.run_sync(
            lambda: bridge.run_op(op, args, timeout=timeout))
    except bridge.BridgeError as exc:
        return {"error": exc.details()}


def _compiled_apps() -> list[str] | None:
    """Compiled application list, or None when Kratos is unavailable."""
    try:
        return bridge.run_op("list_applications")
    except bridge.BridgeError:
        return None


async def _check_installation() -> dict[str, Any]:
    """Shared by the kratos_check_installation and kratos_install tools."""
    env = kratos_env.resolve()
    info: dict[str, Any] = {
        "kratos_root": str(env.root) if env.root else None,
        "pythonpath": str(env.pythonpath) if env.pythonpath else None,
        "ld_library_path": str(env.libs) if env.libs else None,
        "source_tree": str(env.source) if env.source else None,
        "pip_installed": env.pip_installed,
    }
    try:
        info["pyvista_version"] = importlib.metadata.version("pyvista")
    except importlib.metadata.PackageNotFoundError:
        info["pyvista_version"] = None  # results_render/animate unavailable
    if not kratos_env.is_available(env):
        info["importable"] = False
        info["hint"] = (
            "No local build found and nothing pip-installed. Either set KRATOS_ROOT "
            "to a Kratos checkout containing a compiled build (bin/Release), or call "
            "kratos_install to pip-install Kratos into this server's own environment "
            "(Linux/Windows x86_64 only -- macOS has no Kratos wheels).")
        return info
    result = await _bridge_op("check")
    if isinstance(result, dict):
        info.update(result)
    mpi_support = await _bridge_op("mpi_support")
    if isinstance(mpi_support, dict) and "error" not in mpi_support:
        info["mpi"] = {
            "launcher": mpi_launch.find_launcher(),
            "kratos_mpi_module": mpi_support.get("mpi_module", False),
            "trilinos": mpi_support.get("trilinos", False),
        }
    return info


def register(mcp) -> None:

    @mcp.tool()
    async def kratos_check_installation() -> dict[str, Any]:
        """Check that Kratos Multiphysics is available and report version,
        paths, thread count and the list of compiled applications."""
        return await _check_installation()

    @mcp.tool()
    async def kratos_install(
        applications: list[str] | None = None,
        all: bool = False,
        upgrade: bool = False,
    ) -> dict[str, Any]:
        """Install Kratos Multiphysics via pip into this server's own Python
        environment -- a local compiled build (KRATOS_ROOT) is not required.
        Installs the 'KratosMultiphysics' core plus any named applications
        (e.g. ["StructuralMechanicsApplication", "ConvectionDiffusionApplication",
        "LinearSolversApplication"]); pass all=true instead for the
        'KratosMultiphysics-all' omnibus package covering essentially every
        application. Official wheels are only published for Linux and
        Windows x86_64 -- there is no Kratos wheel for macOS, where a local
        KRATOS_ROOT build is still required. This can take several minutes
        and download hundreds of MB (KratosMultiphysics-all is the largest);
        prefer naming only the applications you need. Once it returns ok,
        Kratos is importable immediately -- no server restart needed."""
        packages = [kratos_env.PYPI_ALL_PACKAGE] if all else (
            [kratos_env.PYPI_CORE_PACKAGE]
            + [kratos_env.pypi_package_name(a) for a in (applications or [])]
        )
        try:
            result = await anyio.to_thread.run_sync(
                lambda: kratos_env.pip_install(packages, upgrade=upgrade))
        except Exception as exc:
            return {"ok": False, "packages": packages, "error": str(exc)}

        out: dict[str, Any] = {
            "packages": packages,
            "returncode": result.returncode,
            "ok": result.returncode == 0,
        }
        if result.returncode != 0:
            out["stderr_tail"] = result.stderr[-2000:]
            out["hint"] = (
                "pip install failed. Kratos wheels only exist for Linux/Windows "
                "x86_64 -- on macOS or other unsupported platforms, build Kratos "
                "from source and point KRATOS_ROOT at it instead.")
        else:
            out["check"] = await _check_installation()
        return out

    @mcp.tool()
    async def kratos_list_applications() -> dict[str, Any]:
        """List all Kratos applications found in the source tree, flagging
        which ones are compiled (importable) in the current build."""
        source_apps = source_catalog.list_source_applications()
        compiled = await _bridge_op("list_applications")
        compiled_set = set(compiled) if isinstance(compiled, list) else set()
        return {
            "applications": [
                {"name": app, "compiled": app in compiled_set} for app in source_apps
            ],
            "num_compiled": len(compiled_set),
            "num_source": len(source_apps),
        }

    @mcp.tool()
    def kratos_list_elements(
        application: str | None = None, name_filter: str | None = None
    ) -> list[dict[str, Any]]:
        """List element type names registered in Kratos (parsed from
        KRATOS_REGISTER_ELEMENT macros in the C++ sources). Optionally filter
        by application name (e.g. 'StructuralMechanicsApplication') or by a
        substring of the element name (e.g. 'SmallDisplacement')."""
        return source_catalog.list_entities(
            "elements", application, name_filter, _compiled_apps())

    @mcp.tool()
    def kratos_list_conditions(
        application: str | None = None, name_filter: str | None = None
    ) -> list[dict[str, Any]]:
        """List condition type names registered in Kratos (surface/line/point
        conditions used for loads and boundary terms), with optional filters
        as in kratos_list_elements."""
        return source_catalog.list_entities(
            "conditions", application, name_filter, _compiled_apps())

    @mcp.tool()
    def kratos_list_constitutive_laws(
        application: str | None = None, name_filter: str | None = None
    ) -> list[dict[str, Any]]:
        """List constitutive law names registered in Kratos (material models
        such as LinearElastic3DLaw or Newtonian2DLaw), with optional filters
        as in kratos_list_elements."""
        return source_catalog.list_entities(
            "constitutive_laws", application, name_filter, _compiled_apps())

    @mcp.tool()
    async def kratos_list_variables(
        type_filter: str | None = None, name_filter: str | None = None
    ) -> dict[str, Any]:
        """List Kratos variables (DISPLACEMENT, TEMPERATURE, ...) grouped by
        type (double, array_1d_3, bool, ...), introspected from the live
        build. type_filter selects one group; name_filter is a substring."""
        result = await _bridge_op("list_variables")
        if not isinstance(result, dict) or "error" in result:
            return result
        out: dict[str, list[str]] = {}
        for type_name, names in result.items():
            if type_filter and type_name != type_filter:
                continue
            if name_filter:
                names = [n for n in names if name_filter.lower() in n.lower()]
            if names:
                out[type_name] = names
        return out

    @mcp.tool()
    async def kratos_get_variable_info(names: list[str]) -> dict[str, Any]:
        """Look up specific Kratos variables by name in the live build: whether
        each exists and its type (double, array_1d_3, bool, int, vector, matrix,
        string, flags ...). Vector components such as DISPLACEMENT_X resolve to
        their array variable ('component_of'). Use it to check names before
        putting them in ProjectParameters (variable_name, output variables,
        nodal_solution_step_data_variables)."""
        listed = await _bridge_op("list_variables")
        if not isinstance(listed, dict) or "error" in listed:
            return listed
        where = {name: type_name for type_name, group in listed.items() for name in group}
        out: dict[str, Any] = {}
        for name in names:
            if name in where:
                out[name] = {"exists": True, "type": where[name]}
            elif name[-2:] in ("_X", "_Y", "_Z") and where.get(name[:-2]) == "array_1d_3":
                out[name] = {"exists": True, "type": "double", "component_of": name[:-2]}
            else:
                near = [v for v in where if name.lower() in v.lower()][:8]
                out[name] = {"exists": False, "similar": near}
        return out

    @mcp.tool()
    def kratos_list_solvers(analysis_type: str | None = None) -> dict[str, Any]:
        """List the known solver_type values per analysis type (structural,
        thermal, fluid, potential_flow) together with the Python solver
        module implementing each, plus all *_solver.py modules found in the
        application source tree."""
        out: dict[str, Any] = {}
        for atype, solvers in KNOWN_SOLVERS.items():
            if analysis_type and atype != analysis_type:
                continue
            out[atype] = {
                "solver_types": solvers,
                "all_solver_modules_in_source": source_catalog.list_solver_modules(
                    _ANALYSIS_APPS[atype]),
            }
        return out

    @mcp.tool()
    def kratos_list_processes(
        application: str | None = None,
        name_filter: str | None = None,
        with_defaults: bool = False,
    ) -> list[dict[str, Any]]:
        """List Python process modules (boundary conditions, loads, output,
        utilities) discoverable in the Kratos source tree. These are the
        values usable as 'python_module' in ProjectParameters process lists.
        With with_defaults=true, each entry also carries the process'
        default_settings and param_types parsed from its source (best effort;
        modules whose defaults cannot be parsed are still listed without
        them). Use kratos_get_process_defaults for a single module's full
        schema."""
        procs = source_catalog.list_python_processes()
        if application:
            procs = [p for p in procs if p["application"].lower() == application.lower()]
        if name_filter:
            procs = [p for p in procs if name_filter.lower() in p["module"].lower()]
        if with_defaults:
            enriched: list[dict[str, Any]] = []
            for p in procs:
                info = process_catalog.get_process_defaults(p["module"])
                entry = dict(p)
                if info is not None:
                    entry["default_settings"] = info["default_settings"]
                    entry["param_types"] = info["param_types"]
                enriched.append(entry)
            return enriched
        return procs

    @mcp.tool()
    def kratos_get_process_defaults(python_module: str) -> dict[str, Any]:
        """Return a Kratos process' default settings -- parameter names,
        default values, coarse types (bool/number/string/array/json/null) and
        which parameters are model-part references -- parsed from its Python
        source' ValidateAndAssignDefaults block. This is the schema you need to
        author a process block in a ProjectParameters process list.
        python_module is a value from kratos_list_processes (e.g.
        'assign_scalar_variable_process', 'vtk_output_process'). Returns
        {"error": ...} when the Kratos source is unavailable, the module is not
        found, or its defaults use a non-standard declaration."""
        info = process_catalog.get_process_defaults(python_module)
        if info is None:
            return {"error": f"No parseable default settings for process module "
                             f"'{python_module}'. The Kratos source tree may be "
                             f"unavailable, the module name may be wrong (see "
                             f"kratos_list_processes), or it declares defaults "
                             f"in a non-standard way."}
        return info

    @mcp.tool()
    async def kratos_get_solver_defaults(
        analysis_type: str, solver_type: str
    ) -> dict[str, Any]:
        """Return the complete default solver_settings parameters for a solver,
        as reported by its GetDefaultParameters(). analysis_type is one of
        structural/thermal/fluid/potential_flow; solver_type one of the values
        from kratos_list_solvers (e.g. 'Static', 'transient', 'Monolithic')."""
        solvers = KNOWN_SOLVERS.get(analysis_type)
        if solvers is None:
            return {"error": f"Unknown analysis_type '{analysis_type}'. "
                             f"Choose from {sorted(KNOWN_SOLVERS)}"}
        module = solvers.get(solver_type)
        if module is None:
            return {"error": f"Unknown solver_type '{solver_type}' for {analysis_type}. "
                             f"Choose from {sorted(solvers)}"}
        return await _bridge_op("get_solver_defaults", {"module": module})
