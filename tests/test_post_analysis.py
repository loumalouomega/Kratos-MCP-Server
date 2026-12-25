from __future__ import annotations

import math

import meshio
import numpy as np
import pytest

from kratos_mcp import post_analysis
from kratos_mcp.tools import postprocess


def _unit_square_vtu(path, point_data):
    pts = np.array([
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [1.0, 1.0, 0.0],
        [0.0, 1.0, 0.0],
    ], dtype=float)
    cells = [("quad", np.array([[0, 1, 2, 3]], dtype=int))]
    meshio.Mesh(points=pts, cells=cells, point_data=point_data).write(str(path))


def test_hotspots_and_spatial_separation(tmp_path):
    p = tmp_path / "res.vtu"
    _unit_square_vtu(p, {"TEMP": np.array([10.0, 100.0, 95.0, 50.0])})
    mesh = meshio.read(str(p))

    hs = post_analysis.ranked_hotspots(mesh, "TEMP", top_k=2, mode="max")
    assert hs["hotspots"][0]["node_index"] == 1
    assert hs["hotspots"][1]["node_index"] == 2

    # Separation 1.2 skips node 2 (dist 1.0 from node 1) and picks node 3 (dist sqrt(2))
    hs_sep = post_analysis.ranked_hotspots(mesh, "TEMP", top_k=2, mode="max", min_separation=1.2)
    assert [h["node_index"] for h in hs_sep["hotspots"]] == [1, 3]


def test_integrate_and_flow_balance(tmp_path):
    p = tmp_path / "surf.vtu"
    _unit_square_vtu(p, {
        "PRESSURE": np.array([10.0, 10.0, 10.0, 10.0]),
        "VELOCITY": np.array([[0.0, 0.0, 2.0]] * 4),
    })
    mesh = meshio.read(str(p))
    ip = post_analysis.integrate_field(mesh, "PRESSURE")
    assert math.isclose(ip["total_measure"], 1.0)
    assert math.isclose(ip["integral"], 10.0)
    assert math.isclose(ip["normal_resultant"][2], 10.0)

    iv = post_analysis.integrate_field(mesh, "VELOCITY")
    assert math.isclose(iv["surface_flux"], 2.0)

    bal = post_analysis.flow_balance(
        [{"name": "inlet", "file": str(p), "sign": -1.0}, {"name": "outlet", "file": str(p), "sign": 1.0}],
        density=1000.0,
    )
    assert math.isclose(bal["net_mass_imbalance"], 0.0, abs_tol=1e-12)


def test_combine_load_cases_and_merge_partitions(tmp_path):
    f1, f2 = tmp_path / "c1.vtu", tmp_path / "c2.vtu"
    _unit_square_vtu(f1, {"DISP": np.array([1.0, 2.0, -5.0, 0.0])})
    _unit_square_vtu(f2, {"DISP": np.array([3.0, -4.0, 1.0, 2.0])})

    out_vtu = tmp_path / "combined.vtu"
    lin = post_analysis.combine_load_cases(
        [{"file": str(f1), "factor": 1.2}, {"file": str(f2), "factor": 1.5}],
        mode="linear", output_file=str(out_vtu),
    )
    assert out_vtu.is_file()
    assert math.isclose(lin["summary"]["DISP"]["max"], 1.2 * 1.0 + 1.5 * 3.0)

    env = post_analysis.combine_load_cases(
        [{"file": str(f1)}, {"file": str(f2)}], mode="abs_max",
    )
    assert math.isclose(env["summary"]["DISP"]["abs_max"], 5.0)

    merged_out = tmp_path / "merged.vtu"
    mres = post_analysis.merge_vtk_partitions([str(f1), str(f2)], str(merged_out))
    assert mres["partitions_merged"] == 2
    assert mres["total_points"] == 8
    assert mres["total_cells"] == 2


def test_limit_checks(tmp_path):
    p = tmp_path / "stress.vtu"
    # Pure uniaxial tension sigma_xx = 100 MPa -> VM = 100 MPa, Tresca = 100 MPa, triaxiality = 1/3
    stress = np.array([[100e6, 0.0, 0.0, 0.0, 0.0, 0.0]] * 4)
    _unit_square_vtu(p, {"CAUCHY_STRESS_VECTOR": stress})
    mesh = meshio.read(str(p))

    vm = post_analysis.limit_check(mesh, "CAUCHY_STRESS_VECTOR", criterion="von_mises", limit=250e6)
    assert math.isclose(vm["max"], 100e6, rel_tol=1e-6)
    assert vm["passed"] is True
    assert math.isclose(vm["safety_factor"], 2.5, rel_tol=1e-6)

    tri = post_analysis.limit_check(mesh, "CAUCHY_STRESS_VECTOR", criterion="triaxiality")
    assert math.isclose(tri["max"], 1.0 / 3.0, rel_tol=1e-6)

    mc = post_analysis.limit_check(mesh, "CAUCHY_STRESS_VECTOR", criterion="mohr_coulomb", cohesion=10e6, friction_angle_deg=30.0)
    assert mc["passed"] is False

    rf = post_analysis.limit_check(mesh, "CAUCHY_STRESS_VECTOR", criterion="reinforcement_demand")
    assert math.isclose(rf["max"], 100e6, rel_tol=1e-6)


def test_results_list_discovers_ensight_and_pvtu(tmp_path):
    (tmp_path / "run.case").write_text("FORMAT\n")
    (tmp_path / "run.pvtu").write_text("<VTKFile/>")
    tools = {}

    class FakeMCP:
        def tool(self, *a, **k):
            def deco(fn):
                tools[fn.__name__] = fn
                return fn
            return deco

    postprocess.register(FakeMCP())
    listed = tools["results_list"](str(tmp_path))
    assert "ensight" in listed["results"]
    assert "vtk" in listed["results"]
