from __future__ import annotations

import json

import pytest

from kratos_mcp import mpi_launch, optimization, rom
from kratos_mcp.tools import project as project_tools, scaffold


def _tools(mod):
    tools = {}

    class FakeMCP:
        def tool(self, *a, **k):
            def deco(fn):
                tools[fn.__name__] = fn
                return fn
            return deco

    mod.register(FakeMCP())
    return tools


def test_mpi_rejects_serial_only_solver_and_srun_command():
    params = {
        "problem_data": {"parallel_type": "MPI"},
        "solver_settings": {
            "linear_solver_settings": {"solver_type": "LinearSolversApplication.sparse_lu"}
        },
    }
    with pytest.raises(ValueError, match="Serial-only linear solver"):
        mpi_launch.validate_request(params, ranks=2, threads=None)

    cmd_srun = mpi_launch.build_command("/usr/bin/srun", 4, ["python3", "run.py"])
    assert "--ntasks" in cmd_srun and "4" in cmd_srun
    cmd_mpi = mpi_launch.build_command("/usr/bin/mpiexec", 4, ["python3", "run.py"])
    assert "-n" in cmd_mpi and "4" in cmd_mpi


def test_project_configure_mpi(tmp_path):
    pp = tmp_path / "ProjectParameters.json"
    values = scaffold._resolve_values("structural_static", None)
    pp.write_text(scaffold.render_template_file("structural_static", "ProjectParameters.json", values))

    tools = _tools(project_tools)
    bad = tools["project_configure_mpi"](str(pp), solver_preset="sparse_lu")
    assert "error" in bad

    ok = tools["project_configure_mpi"](str(pp), solver_preset="amgcl_mpi", partition_in_memory=True)
    assert "error" not in ok
    loaded = json.loads(pp.read_text())
    assert loaded["problem_data"]["parallel_type"] == "MPI"
    assert loaded["solver_settings"]["model_import_settings"]["partition_in_memory"] is True
    assert loaded["solver_settings"]["linear_solver_settings"]["solver_type"] == "amgcl"
    # Now passes mpi_launch.validate_request for 4 ranks
    mpi_launch.validate_request(loaded, ranks=4, threads=None)


def test_optimization_scaffolding_and_thermal_diagnostic(tmp_path):
    tools = _tools(scaffold)
    out = tools["create_optimization_project"](
        str(tmp_path), objective_response="linear_strain_energy", constraint_response="mass",
        max_iterations=15,
    )
    assert "error" not in out
    assert out["validation"]["valid"]
    assert (tmp_path / "optimization_parameters.json").is_file()

    # Upstream Kratos 10.4.4 has no thermal primal BaseResponseFunction
    bad = tools["create_optimization_project"](str(tmp_path), objective_response="point_temperature")
    assert "error" in bad
    assert "ConvectionDiffusion" in bad["error"]


def test_rom_scaffolding_and_sampling(tmp_path):
    tools = _tools(scaffold)
    out = tools["create_rom_project"](
        str(tmp_path),
        parameter_axes={"young_modulus": {"min": 1e10, "max": 3e11}, "load": {"min": 1e3, "max": 1e5}},
        sampling_method="latin_hypercube",
        num_train_samples=6,
        num_validation_samples=2,
        stages=["FOM", "ROM", "HROM"],
    )
    assert "error" not in out
    assert out["validation"]["valid"]
    assert out["num_train_samples"] == 6
    assert out["num_validation_samples"] == 2
    assert (tmp_path / "RomParameters.json").is_file()
