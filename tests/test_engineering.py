from __future__ import annotations

import json
import math

import pytest

from kratos_mcp import engineering, mdpa
from kratos_mcp.tools import project as project_tools, scaffold


def _project_tools():
    tools = {}

    class FakeMCP:
        def tool(self, *a, **k):
            def deco(fn):
                tools[fn.__name__] = fn
                return fn
            return deco

    project_tools.register(FakeMCP())
    return tools


def test_beam_sections():
    rect = engineering.compute_beam_section("rectangular", {"b": 0.1, "h": 0.2})
    assert math.isclose(rect["variables"]["CROSS_AREA"], 0.02)
    assert math.isclose(rect["variables"]["I33"], 0.1 * 0.2**3 / 12.0)
    assert math.isclose(rect["variables"]["I22"], 0.2 * 0.1**3 / 12.0)

    circ = engineering.compute_beam_section("circular", {"d": 0.2})
    assert math.isclose(circ["variables"]["CROSS_AREA"], math.pi * 0.01)

    for shape, dims in (
        ("box", {"b": 0.2, "h": 0.3, "t": 0.01}),
        ("pipe", {"d_outer": 0.2, "t": 0.01}),
        ("i_beam", {"b": 0.15, "h": 0.3, "tw": 0.008, "tf": 0.012}),
        ("t_section", {"b": 0.15, "h": 0.2, "tw": 0.01, "tf": 0.015}),
        ("l_angle", {"b": 0.1, "h": 0.1, "t": 0.01}),
        ("c_channel", {"b": 0.1, "h": 0.2, "tw": 0.008, "tf": 0.012}),
    ):
        res = engineering.compute_beam_section(shape, dims)
        assert res["variables"]["CROSS_AREA"] > 0
        assert res["variables"]["I33"] > 0
        assert res["variables"]["TORSIONAL_INERTIA"] > 0


def test_rayleigh_damping_recovers_ratios():
    res = engineering.compute_rayleigh_damping(f1=2.0, f2=10.0, zeta1=0.05, zeta2=0.05)
    alpha = res["variables"]["RAYLEIGH_ALPHA"]
    beta = res["variables"]["RAYLEIGH_BETA"]
    for f in (2.0, 10.0):
        w = 2 * math.pi * f
        zeta = 0.5 * (alpha / w + beta * w)
        assert math.isclose(zeta, 0.05, rel_tol=1e-9)


def test_shell_laminate():
    sym = engineering.build_shell_laminate([
        {"thickness": 0.001, "angle_deg": 0},
        {"thickness": 0.002, "angle_deg": 90},
        {"thickness": 0.001, "angle_deg": 0},
    ])
    assert sym["symmetric"] is True
    assert math.isclose(sym["total_thickness"], 0.004)
    asym = engineering.build_shell_laminate([
        {"thickness": 0.001, "angle_deg": 0},
        {"thickness": 0.001, "angle_deg": 45},
    ])
    assert asym["symmetric"] is False


def test_freecad_material_card_import(tmp_path):
    card = tmp_path / "Steel.FCMat"
    card.write_text(
        "[General]\n"
        "Name = Structural Steel\n"
        "Reference = EN 10025\n"
        "[Mechanical]\n"
        "YoungsModulus = 210 GPa\n"
        "PoissonRatio = 0.3\n"
        "Density = 7.85 g/cm^3\n"
        "YieldStrength = 250 MPa\n"
        "[Thermal]\n"
        "ThermalConductivity = 50 W/m/K\n"
        "SpecificHeat = 0.49 kJ/kg/K\n"
        "ThermalExpansionCoefficient = 12 um/m/K\n"
        "[Fluid]\n"
        "KinematicViscosity = 1e-6 m^2/s\n"
    )
    tools = _project_tools()
    mats = tmp_path / "Materials.json"
    out = tools["materials_import_freecad"](
        str(card), materials_file=str(mats), model_part_name="Structure.domain",
        constitutive_law="LinearElastic3DLaw",
    )
    assert "error" not in out
    v = out["variables"]
    assert math.isclose(v["YOUNG_MODULUS"], 210e9)
    assert math.isclose(v["DENSITY"], 7850.0)
    assert math.isclose(v["YIELD_STRESS"], 250e6)
    assert math.isclose(v["SPECIFIC_HEAT"], 490.0)
    assert math.isclose(v["THERMAL_EXPANSION_COEFFICIENT"], 12e-6)
    assert math.isclose(v["DYNAMIC_VISCOSITY"], 7850.0 * 1e-6)
    assert mats.is_file()


def test_estimate_timestep_and_advise_solver(tmp_path):
    mesh_path = tmp_path / "mesh.mdpa"
    mdpa.create_rectangle_mesh(1.0, 0.2, 10, 2).write(mesh_path)
    tools = _project_tools()
    dt_out = tools["case_estimate_timestep"](
        str(mesh_path), velocity=2.0, courant=0.5, safety=0.8, end_time=1.0,
    )
    assert "error" not in dt_out
    assert dt_out["h_basis"] == "shortest_element_edge"
    assert math.isclose(dt_out["h_min"], 0.1, rel_tol=1e-6)
    assert math.isclose(dt_out["recommended_dt"], 0.8 * 0.5 * 0.1 / 2.0, rel_tol=1e-6)
    assert dt_out["estimated_steps"] >= 50

    adv_serial = tools["case_advise_solver"](num_nodes=1000, domain_size=2, physics="structural")
    assert adv_serial["recommended_preset"] == "sparse_lu"
    adv_mpi = tools["case_advise_solver"](num_nodes=50000, domain_size=3, physics="fluid", mpi_ranks=4)
    assert adv_mpi["recommended_preset"] == "amgcl_mpi"
    assert adv_mpi["warnings"]


def test_project_toggle_process(tmp_path):
    tools = _project_tools()
    pp = tmp_path / "ProjectParameters.json"
    values = scaffold._resolve_values("structural_static", None)
    pp.write_text(scaffold.render_template_file("structural_static", "ProjectParameters.json", values))

    n0 = len(json.loads(pp.read_text())["processes"]["constraints_process_list"])
    assert n0 >= 1

    off = tools["project_toggle_process"](str(pp), "constraints_process_list", 0, enabled=False)
    assert off["action"] == "disabled"
    assert off["active_count"] == n0 - 1
    assert off["disabled_count"] == 1

    on = tools["project_toggle_process"](str(pp), "constraints_process_list", 0, enabled=True)
    assert on["action"] == "enabled"
    assert on["active_count"] == n0
    assert on["disabled_count"] == 0
    assert "_disabled_processes" not in json.loads(pp.read_text())
