"""Case-driver runs (use_case_driver): the runner executes the case's own
MainKratos*.py as __main__ instead of instantiating an analysis class, so
standalone-launch behaviour (convergence monitors, cooperative stop) also
happens for background jobs. No Kratos needed except where marked."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from kratos_mcp import jobs, kratos_env, runner


@pytest.fixture(autouse=True)
def isolated_jobs_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KRATOS_MCP_HOME", str(tmp_path / "state"))
    yield


@pytest.fixture
def snapshot_environment(monkeypatch):
    """Let job-start tests run without a Kratos build (as in test_jobs.py)."""
    env = kratos_env.KratosEnv(
        root=None, pythonpath=None, libs=None, source=None,
        pip_installed=True, python=sys.executable)
    monkeypatch.setattr(jobs.kratos_env, "resolve", lambda: env)
    return env


def _case(tmp_path: Path, *extra_files: str) -> Path:
    case = tmp_path / "case"
    case.mkdir()
    (case / "ProjectParameters.json").write_text('{"problem_data": {}, "solver_settings": {}}')
    for name in extra_files:
        (case / name).write_text("# driver\n")
    return case


# --- driver resolution -------------------------------------------------------

def test_find_case_driver_single_match(tmp_path):
    case = _case(tmp_path, "MainKratos.py")
    assert jobs.find_case_driver(case) == "MainKratos.py"


def test_find_case_driver_prefers_exact_name(tmp_path):
    case = _case(tmp_path, "MainKratosCoupled.py", "MainKratos.py")
    assert jobs.find_case_driver(case) == "MainKratos.py"


def test_find_case_driver_lone_variant(tmp_path):
    case = _case(tmp_path, "MainKratosCoupled.py")
    assert jobs.find_case_driver(case) == "MainKratosCoupled.py"


def test_find_case_driver_none_refused(tmp_path):
    case = _case(tmp_path)
    with pytest.raises(ValueError, match="no MainKratos"):
        jobs.find_case_driver(case)


def test_find_case_driver_ambiguous_refused(tmp_path):
    case = _case(tmp_path, "MainKratosCoupled.py", "MainKratosDem.py")
    with pytest.raises(ValueError, match="several driver scripts"):
        jobs.find_case_driver(case)


# --- start() validation happens before any job exists ------------------------

def test_start_driver_without_script_creates_no_job(tmp_path, snapshot_environment):
    case = _case(tmp_path)
    with pytest.raises(ValueError, match="no MainKratos"):
        jobs.start(str(case), use_case_driver=True)
    root = jobs.jobs_root()
    assert not root.exists() or list(root.iterdir()) == []


def test_start_driver_rejects_analysis_overrides(tmp_path, snapshot_environment):
    case = _case(tmp_path, "MainKratos.py")
    with pytest.raises(ValueError, match="cannot be combined"):
        jobs.start(str(case), use_case_driver=True, analysis_type="structural")


def test_start_driver_rejects_custom_parameters_file(tmp_path, snapshot_environment):
    case = _case(tmp_path, "MainKratos.py")
    (case / "Custom.json").write_text("{}")
    with pytest.raises(ValueError, match="default ProjectParameters"):
        jobs.start(str(case), parameters_file="Custom.json", use_case_driver=True)


def test_start_driver_records_manifest_and_command(tmp_path, snapshot_environment):
    case = _case(tmp_path, "MainKratos.py")
    meta = jobs.start(str(case), isolate=True, use_case_driver=True, _defer_launch=True)
    manifest = json.loads((jobs.jobs_root() / meta.job_id / "manifest.json").read_text())
    assert manifest["driver"] == "MainKratos.py"
    assert manifest["analysis_overrides"]["use_case_driver"] is True
    assert manifest["analysis_overrides"]["driver"] == "MainKratos.py"
    command = manifest["command"]
    assert "--driver" in command and command[command.index("--driver") + 1] == "MainKratos.py"
    assert meta.extra["driver"] == "MainKratos.py"
    assert (jobs.jobs_root() / meta.job_id / "snapshot" / "MainKratos.py").is_file()


# --- runner: driver execution ------------------------------------------------

def test_run_driver_executes_main_block(tmp_path, monkeypatch):
    driver = tmp_path / "MainKratos.py"
    driver.write_text(
        "import json, sys\n"
        "if __name__ == '__main__':\n"
        "    open('kkss-convergence-v2.jsonl', 'a').write('{\"step\": 1}\\n')\n"
        "    json.dump(sys.argv, open('argv.json', 'w'))\n"
    )
    monkeypatch.chdir(tmp_path)
    assert runner.run_driver(driver, "ProjectParameters.json") == 0
    assert (tmp_path / "kkss-convergence-v2.jsonl").read_text() == '{"step": 1}\n'
    assert json.loads((tmp_path / "argv.json").read_text()) == [str(driver), "ProjectParameters.json"]


def test_run_driver_system_exit_codes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ok = tmp_path / "Ok.py"
    ok.write_text("raise SystemExit(3)\n")
    assert runner.run_driver(ok, "ProjectParameters.json") == 3
    bare = tmp_path / "Bare.py"
    bare.write_text("raise SystemExit\n")
    assert runner.run_driver(bare, "ProjectParameters.json") == 0
    msg = tmp_path / "Msg.py"
    msg.write_text("raise SystemExit('boom')\n")
    assert runner.run_driver(msg, "ProjectParameters.json") == 1


# --- analysis-stage discovery -------------------------------------------------

def _fake_module(name: str, **classes) -> types.ModuleType:
    module = types.ModuleType(name)
    for class_name, cls in classes.items():
        cls.__module__ = name
        setattr(module, class_name, cls)
    sys.modules[name] = module
    return module


def test_discovery_prefers_expected_name_over_deprecated_stub():
    class FsiAnalysis:
        pass

    class FSIAnalysis(FsiAnalysis):  # the deprecated shim: longer MRO, no init
        pass

    name = "KratosMultiphysics.FSIApplication.fsi_analysis"
    _fake_module(name, FsiAnalysis=FsiAnalysis, FSIAnalysis=FSIAnalysis)
    try:
        assert runner.find_analysis_class_in_module(name) is FsiAnalysis
    finally:
        sys.modules.pop(name, None)


def test_discovery_rans_acronym_name():
    class RANSAnalysis:
        pass

    class RansAnalysis:
        pass

    name = "KratosMultiphysics.FluidDynamicsApplication.rans_analysis"
    _fake_module(name, RANSAnalysis=RANSAnalysis, RansAnalysis=RansAnalysis)
    try:
        assert runner.find_analysis_class_in_module(name) is RANSAnalysis
    finally:
        sys.modules.pop(name, None)


def test_discovery_falls_back_to_longest_mro_without_expected_name():
    class DeepAnalysis:
        pass

    class DeeperAnalysis(DeepAnalysis):
        pass

    name = "somewhere.else_entirely"
    _fake_module(name, DeepAnalysis=DeepAnalysis, DeeperAnalysis=DeeperAnalysis)
    try:
        assert runner.find_analysis_class_in_module(name) is DeeperAnalysis
    finally:
        sys.modules.pop(name, None)
