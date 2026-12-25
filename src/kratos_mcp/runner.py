"""Simulation runner: executes one Kratos case to completion.

Runs INSIDE the Kratos environment as `python -m kratos_mcp.runner
--case-dir DIR --parameters ProjectParameters.json`, spawned detached by
jobs.JobManager. All output goes to stdout/stderr (redirected to the job
log by the manager). The exit code is the job result."""

from __future__ import annotations

import argparse
import importlib
import os
import sys


# analysis_type (as used by our templates and tools) -> (module, class)
ANALYSIS_CLASSES: dict[str, tuple[str, str]] = {
    "structural": (
        "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_analysis",
        "StructuralMechanicsAnalysis",
    ),
    "structural_load_stepping": (
        "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_load_stepping_analysis",
        "StructuralMechanicsLoadSteppingAnalysis",
    ),
    "structural_prebuckling": (
        "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_prebuckling_analysis",
        "StructuralMechanicsPrebucklingAnalysis",
    ),
    "structural_adaptive": (
        "KratosMultiphysics.StructuralMechanicsApplication.adaptative_remeshing_structural_mechanics_analysis",
        "AdaptativeRemeshingStructuralMechanicsAnalysis",
    ),
    "fluid": (
        "KratosMultiphysics.FluidDynamicsApplication.fluid_dynamics_analysis",
        "FluidDynamicsAnalysis",
    ),
    "thermal": (
        "KratosMultiphysics.ConvectionDiffusionApplication.convection_diffusion_analysis",
        "ConvectionDiffusionAnalysis",
    ),
    "potential_flow": (
        "KratosMultiphysics.CompressiblePotentialFlowApplication.potential_flow_analysis",
        "PotentialFlowAnalysis",
    ),
    "fsi": (
        "KratosMultiphysics.FSIApplication.fsi_analysis",
        "FsiAnalysis",
    ),
    "geomechanics": (
        "KratosMultiphysics.GeoMechanicsApplication.geomechanics_analysis",
        "GeoMechanicsAnalysis",
    ),
    "rans": (
        "KratosMultiphysics.RANSApplication.rans_analysis",
        "RANSAnalysis",
    ),
    "shallow_water": (
        "KratosMultiphysics.ShallowWaterApplication.shallow_water_analysis",
        "ShallowWaterAnalysis",
    ),
    "dem": (
        "KratosMultiphysics.DEMApplication.DEM_analysis_stage",
        "DEMAnalysisStage",
    ),
    "mpm": (
        "KratosMultiphysics.MPMApplication.mpm_analysis",
        "MPMAnalysis",
    ),
    "optimization": (
        "KratosMultiphysics.OptimizationApplication.optimization_analysis",
        "OptimizationAnalysis",
    ),
}

# Heuristics mapping ProjectParameters solver_type prefixes to analysis types,
# used when --analysis-type is not given explicitly.
_SOLVER_TYPE_HINTS = [
    (("prebuckling",), "structural_prebuckling"),
    (("static", "dynamic", "eigen_value", "harmonic", "formfinding", "contact_"), "structural"),
    (("monolithic", "fractional_step", "embedded", "compressible", "two_fluids", "low_mach", "stokes", "ale"), "fluid"),
    (("transient", "stationary", "conjugate", "thermal", "coupled_fluid_thermal", "coupled_structural_thermal"), "thermal"),
    (("potential_flow", "ale_potential_flow"), "potential_flow"),
    (("partitioned",), "fsi"),
    (("geomechanics", "u_pw", "pw_"), "geomechanics"),
    (("rans",), "rans"),
    (("shallow_water", "stabilized_shallow_water", "monolithic_shallow_water"), "shallow_water"),
    (("mpm",), "mpm"),
]


# Deprecated backwards-compatibility shims: subclasses named like the class
# they forward to, with a longer MRO and an __init__ that does not initialise
# the stage. FSIApplication's FSIAnalysis(FsiAnalysis) is the known case.
_DEPRECATED_ANALYSIS_SHIMS = {"FSIAnalysis"}


def _expected_analysis_class_name(module_path: str) -> str:
    """The class name a 'module.path' convention implies: title-case each
    underscore segment ('fsi_analysis' -> 'FsiAnalysis'), with acronym
    stages spelled as Kratos spells them ('rans_analysis' -> 'RANSAnalysis').
    This is the same derivation the generated MainKratos.py drivers use."""
    tail = module_path.rsplit(".", 1)[-1]
    return {"rans_analysis": "RANSAnalysis"}.get(
        tail, "".join(part.title() for part in tail.split("_")))


def find_analysis_class_in_module(module_path: str):
    """Locate the AnalysisStage subclass defined in a module.

    ProjectParameters.json may carry an 'analysis_stage' key naming the
    module (the convention used by Kratos tests and our templates).
    """
    import inspect

    module = importlib.import_module(module_path)
    candidates = [
        obj for name, obj in inspect.getmembers(module, inspect.isclass)
        if obj.__module__ == module.__name__ and name.endswith("Analysis")
    ]
    if not candidates:
        raise RuntimeError(f"No *Analysis class found in module '{module_path}'")
    expected = _expected_analysis_class_name(module_path)
    for candidate in candidates:
        if candidate.__name__ == expected:
            return candidate
    pool = [c for c in candidates if c.__name__ not in _DEPRECATED_ANALYSIS_SHIMS] or candidates
    pool.sort(key=lambda c: len(c.__mro__), reverse=True)
    return pool[0]


def run_driver(driver_path, parameters_file: str) -> int:
    """Execute a case's own driver script as __main__ and return its exit code.

    The driver's top level and __main__ block do whatever a standalone
    launch would do first — application checks, convergence-monitor
    installation, cooperative-stop handling — none of which a runner that
    instantiates the analysis class directly can reproduce. sys.argv is
    [driver, parameters_file]: KKSS drivers ignore argv and read the fixed
    ProjectParameters.json, while Kratos test-style drivers accept an
    optional parameters-file argument.
    """
    import runpy

    argv = sys.argv
    sys.argv = [str(driver_path), parameters_file]
    try:
        runpy.run_path(str(driver_path), run_name="__main__")
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(code, file=sys.stderr)
        return 1
    finally:
        sys.argv = argv
    return 0


def detect_analysis_type(parameters) -> str:
    solver_type = ""
    if parameters.Has("solver_settings") and parameters["solver_settings"].Has("solver_type"):
        solver_type = parameters["solver_settings"]["solver_type"].GetString().lower()
    for prefixes, analysis in _SOLVER_TYPE_HINTS:
        if any(solver_type.startswith(p) for p in prefixes):
            return analysis
    raise RuntimeError(
        f"Cannot infer analysis type from solver_type '{solver_type}'. "
        "Pass --analysis-type or --analysis-class explicitly."
    )


def install_output_indexes(KM):
    """Observe completed native output calls; never publish in-progress files."""
    import hashlib
    import json
    from pathlib import Path
    from KratosMultiphysics.save_restart_process import SaveRestartProcess
    from KratosMultiphysics.vtk_output_process import VtkOutputProcess

    def instrument(cls, checkpoint=False, pattern=None):
        original_init, original_print = cls.__init__, cls.PrintOutput
        glob_pattern = pattern or ('*.rest' if checkpoint else '*.vtk')

        def init(self, model, settings):
            original_init(self, model, settings)
            if checkpoint:
                self._index_model = self.restart_utility.model_part
                self._index_root = Path(self.restart_utility.raw_path)
                if self.restart_utility.save_restart_files_in_folder:
                    self._index_root /= self.restart_utility.input_output_path
            else:
                self._index_model = self.model_part
                self._index_root = Path(settings["output_path"].GetString()) if settings["save_output_files_in_folder"].GetBool() else Path('.')

        def output(self):
            root = self._index_root
            def inventory():
                return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob(glob_pattern)}
            before = inventory()
            original_print(self)
            after = inventory()
            index = Path('checkpoint-index.json' if checkpoint else 'result-index.json')
            records = json.loads(index.read_text())['records'] if index.exists() else []
            info = self._index_model.ProcessInfo
            for path, stat in after.items():
                if before.get(path) == stat:
                    continue
                relative = os.path.relpath(path.resolve(), Path.cwd())
                record = dict(file=relative, series=self._index_model.FullName() + ':' + str(path.parent) + ':' + path.stem.rsplit('_', 1)[0],
                              time=float(info[KM.TIME]), step=int(info[KM.STEP]))
                if checkpoint:
                    digest = hashlib.sha256()
                    with path.open('rb') as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                            digest.update(chunk)
                    record.update(model_part=self._index_model.FullName(), label=path.stem.rsplit('_', 1)[1], size=stat[1], sha256=digest.hexdigest())
                records = [r for r in records if r['file'] != relative]
                records.append(record)
            temporary = index.with_suffix('.tmp')
            temporary.write_text(json.dumps({'version': 1, 'records': records}, indent=2) + '\n')
            temporary.replace(index)

        cls.__init__, cls.PrintOutput = init, output

    instrument(SaveRestartProcess, True)
    instrument(VtkOutputProcess, False, '*.vtk')
    try:
        from KratosMultiphysics.vtu_output_process import VtuOutputProcess
        instrument(VtuOutputProcess, False, '*.vtu')
    except ImportError:
        pass


def is_serial_openmp(parameters) -> bool:
    """Output indexing only applies to OpenMP (non-MPI) runs."""
    return (not parameters.Has("problem_data") or not parameters["problem_data"].Has("parallel_type")
            or parameters["problem_data"]["parallel_type"].GetString() == "OpenMP")


def reset_output_indexes() -> None:
    """Drop indexes left by an earlier run in the same case directory."""
    from pathlib import Path
    for index_name in ("checkpoint-index.json", "result-index.json"):
        Path(index_name).unlink(missing_ok=True)


def redirect_rank_output(log_dir: str | None, environ=None) -> int | None:
    """Send stdout/stderr of MPI ranks > 0 to <log_dir>/rank-<N>.log.

    Rank 0 keeps the inherited stdout (the job's stdout.log), so log parsing
    and progress reporting see exactly what a serial run prints. Must run
    before Kratos is imported so nothing from other ranks reaches the
    launcher's stream. Returns the detected rank (None when not under MPI).
    """
    from kratos_mcp import mpi_launch

    rank = mpi_launch.rank_from_environ(environ)
    if not log_dir or rank is None or rank == 0:
        return rank
    os.makedirs(log_dir, exist_ok=True)
    sys.stdout.flush()
    sys.stderr.flush()
    fd = os.open(mpi_launch.rank_log_path(log_dir, rank),
                 os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    os.close(fd)
    return rank


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case-dir", required=True)
    parser.add_argument("--rank-log-dir", default=None,
                        help="Directory for per-rank logs of MPI ranks > 0")
    parser.add_argument("--parameters", default="ProjectParameters.json")
    parser.add_argument("--analysis-type", default=None, choices=sorted(ANALYSIS_CLASSES))
    parser.add_argument(
        "--analysis-class", default=None,
        help="Fully qualified 'module:Class' overriding the built-in dispatch map",
    )
    parser.add_argument(
        "--driver", default=None,
        help="Case driver script (e.g. MainKratos.py) to execute as __main__ "
             "instead of dispatching to an analysis class directly",
    )
    ns = parser.parse_args()

    redirect_rank_output(ns.rank_log_dir)
    os.chdir(ns.case_dir)  # Kratos resolves mdpa/materials paths relative to cwd

    import KratosMultiphysics as KM

    with open(ns.parameters) as f:
        parameters = KM.Parameters(f.read())

    # Case-driver mode: the script owns dispatch (single-stage, orchestrator
    # or coupled), so none of the built-in dispatch below applies. Output
    # indexing is a pure observer of the process classes, so it still runs.
    if ns.driver:
        if is_serial_openmp(parameters):
            reset_output_indexes()
            install_output_indexes(KM)
        driver_path = os.path.abspath(ns.driver)
        print(f"Running case driver: {ns.driver}", flush=True)
        return run_driver(driver_path, ns.parameters)

    # Multi-stage case: an 'orchestrator' + 'stages' pair is driven by Kratos'
    # native orchestrator (Project + registry-resolved orchestrator class),
    # not by a single AnalysisStage. This is the entry point Kratos' own
    # sequential-orchestrator test uses.
    if parameters.Has("orchestrator") and parameters.Has("stages"):
        from KratosMultiphysics.project import Project
        project = Project(parameters)
        reg_entry = KM.Registry[project.GetSettings()["orchestrator"]["name"].GetString()]
        orch_module = importlib.import_module(reg_entry["ModuleName"])
        orch_class = getattr(orch_module, reg_entry["ClassName"])
        orch_class(project).Run()
        return 0

    # CoSimulation case: the top-level solver_settings is a coupled solver
    # (type 'coupled_solvers.*' with a coupling_sequence and sub-solvers),
    # driven by CoSimulationAnalysis(cosim_settings) rather than the
    # (model, parameters) constructor used below. The sub-solvers create and
    # own their Models; the output-index instrumentation patches the process
    # classes, so Kratos-wrapped sub-solvers' VTK output is indexed too (one
    # series per sub-solver model part).
    if parameters.Has("solver_settings") and (
            parameters["solver_settings"].Has("coupling_sequence")
            or (parameters["solver_settings"].Has("type")
                and parameters["solver_settings"]["type"].GetString().startswith("coupled_solvers."))):
        from KratosMultiphysics.CoSimulationApplication.co_simulation_analysis import CoSimulationAnalysis
        if is_serial_openmp(parameters):
            reset_output_indexes()
            install_output_indexes(KM)
        CoSimulationAnalysis(parameters).Run()
        # CoSimulationAnalysis overrides Initialize/Finalize without printing the
        # AnalysisStage banners; emit the end marker jobs._log_indicates_success
        # relies on to classify a finished job after a server restart.
        print("CoSimulationAnalysis: Analysis -END-", flush=True)
        return 0

    if ns.analysis_class:
        module_path, _, class_name = ns.analysis_class.partition(":")
        if not class_name:
            raise SystemExit("--analysis-class must be 'module.path:ClassName'")
        analysis_cls = getattr(importlib.import_module(module_path), class_name)
    elif ns.analysis_type is None and parameters.Has("analysis_stage"):
        analysis_cls = find_analysis_class_in_module(parameters["analysis_stage"].GetString())
    else:
        analysis_type = ns.analysis_type or detect_analysis_type(parameters)
        module_path, class_name = ANALYSIS_CLASSES[analysis_type]
        analysis_cls = getattr(importlib.import_module(module_path), class_name)

    if is_serial_openmp(parameters):
        reset_output_indexes()
        install_output_indexes(KM)
    model = KM.Model()
    simulation = analysis_cls(model, parameters)
    simulation.Run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
