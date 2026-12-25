from __future__ import annotations

import json

import pytest

from kratos_mcp.tools import scaffold


def test_registry_templates_render_to_valid_json():
    registry = scaffold.load_registry()
    assert registry, "registry must not be empty"
    for name, meta in registry.items():
        values = meta["placeholders"]
        pp = json.loads(scaffold.render_template_file(name, "ProjectParameters.json", values))
        assert "problem_data" in pp and "solver_settings" in pp, name
        mats = json.loads(scaffold.render_template_file(name, "Materials.json", values))
        assert "properties" in mats, name


def test_material_presets_load_and_shape():
    presets = scaffold.load_material_presets()
    assert "linear_elastic_3d" in presets
    for name, preset in presets.items():
        assert "constitutive_law" in preset, name
        assert isinstance(preset.get("variables"), dict) and preset["variables"], name


def test_linear_solver_presets_load_and_shape():
    presets = scaffold.load_linear_solver_presets()
    assert {"sparse_lu", "amgcl", "cg", "bicgstab"} <= set(presets)
    for name, preset in presets.items():
        assert "solver_type" in preset.get("settings", {}), name


def test_create_materials_with_preset(tmp_path):
    tools = {}

    class FakeMCP:
        def tool(self, *a, **k):
            def deco(fn):
                tools[fn.__name__] = fn
                return fn
            return deco

    scaffold.register(FakeMCP())
    out = tools["create_materials"](
        str(tmp_path / "Materials.json"),
        [{"model_part_name": "Structure.domain", "preset": "linear_elastic_3d",
          "variables": {"DENSITY": 2700.0}}])
    mat = out["materials"]["properties"][0]["Material"]
    assert mat["constitutive_law"]["name"] == "LinearElastic3DLaw"
    assert mat["Variables"]["DENSITY"] == 2700.0        # caller override wins
    assert mat["Variables"]["YOUNG_MODULUS"] == 210000000000.0  # from preset


def test_create_materials_unknown_preset(tmp_path):
    tools = {}

    class FakeMCP:
        def tool(self, *a, **k):
            def deco(fn):
                tools[fn.__name__] = fn
                return fn
            return deco

    scaffold.register(FakeMCP())
    out = tools["create_materials"](
        str(tmp_path / "Materials.json"),
        [{"model_part_name": "Structure.domain", "preset": "nope"}])
    assert "error" in out


def test_render_typed_substitution():
    out = scaffold.render(
        '{"a": "{{num}}", "b": "{{arr}}", "c": "pre-{{word}}-post"}',
        {"num": 1.5, "arr": [1, 2], "word": "x"})
    assert json.loads(out) == {"a": 1.5, "b": [1, 2], "c": "pre-x-post"}


def test_render_missing_placeholder_raises():
    with pytest.raises(KeyError):
        scaffold.render('{"a": "{{missing}}"}', {})


def test_resolve_values_rejects_unknown_override():
    with pytest.raises(KeyError):
        scaffold._resolve_values("structural_static", {"not_a_placeholder": 1})


def test_infer_solver_module():
    params = {"solver_settings": {"solver_type": "Static"}}
    assert "structural_mechanics_static_solver" in scaffold.infer_solver_module(params)
    params = {"solver_settings": {"solver_type": "stationary"}}
    assert "convection_diffusion_stationary_solver" in scaffold.infer_solver_module(params)
    assert scaffold.infer_solver_module({"solver_settings": {"solver_type": "nope"}}) is None


def test_validate_case_files_static_checks(tmp_path):
    # missing parameters file
    result = scaffold.validate_case_files(tmp_path, deep=False)
    assert not result["valid"]

    # scaffold a full case without mesh -> mesh missing error
    values = scaffold._resolve_values("structural_static", None)
    (tmp_path / "ProjectParameters.json").write_text(
        scaffold.render_template_file("structural_static", "ProjectParameters.json", values))
    (tmp_path / "Materials.json").write_text(
        scaffold.render_template_file("structural_static", "Materials.json", values))
    result = scaffold.validate_case_files(tmp_path, deep=False)
    assert not result["valid"]
    assert any("mesh.mdpa" in i for i in result["issues"])

    # add the mesh -> static checks pass
    from kratos_mcp import mdpa
    mdpa.create_rectangle_mesh(1.0, 0.2, 4, 2).write(tmp_path / "mesh.mdpa")
    result = scaffold.validate_case_files(tmp_path, deep=False)
    assert result["valid"], result["issues"]


def test_validate_case_files_detects_bad_model_part(tmp_path):
    from kratos_mcp import mdpa

    values = scaffold._resolve_values(
        "structural_static", {"fix_model_part": "Structure.nonexistent"})
    (tmp_path / "ProjectParameters.json").write_text(
        scaffold.render_template_file("structural_static", "ProjectParameters.json", values))
    (tmp_path / "Materials.json").write_text(
        scaffold.render_template_file("structural_static", "Materials.json", values))
    mdpa.create_rectangle_mesh(1.0, 0.2, 4, 2).write(tmp_path / "mesh.mdpa")
    result = scaffold.validate_case_files(tmp_path, deep=False)
    assert not result["valid"]
    assert any("nonexistent" in i for i in result["issues"])


def _scaffold_tools():
    tools = {}

    class FakeMCP:
        def tool(self, *a, **k):
            def deco(fn):
                tools[fn.__name__] = fn
                return fn
            return deco

    scaffold.register(FakeMCP())
    return tools


def test_phase1_new_bc_kinds_and_per_component_constraints(tmp_path):
    from kratos_mcp import mdpa

    tools = _scaffold_tools()
    pp = tmp_path / "ProjectParameters.json"
    values = scaffold._resolve_values("structural_static", None)
    pp.write_text(scaffold.render_template_file("structural_static", "ProjectParameters.json", values))
    mdpa.create_rectangle_mesh(1.0, 0.2, 4, 2).write(tmp_path / "mesh.mdpa")

    # Roller support: constrain Y only
    out = tools["add_boundary_condition"](
        str(pp), "fix_displacement", "Structure.bottom",
        value=[0.0, 0.0, 0.0], constrained=[False, True, False],
    )
    assert "error" not in out
    assert out["added"]["Parameters"]["constrained"] == [False, True, False]

    # Load direction derived from mesh SubModelPart normal
    out2 = tools["add_boundary_condition"](
        str(pp), "line_load", "Structure.right",
        modulus=1000.0, direction_from_part="normal",
    )
    assert "error" not in out2
    d = out2["added"]["Parameters"]["direction"]
    assert abs(abs(d[0]) - 1.0) < 1e-9 and abs(d[1]) < 1e-9

    # Rotation, thermal face, no_slip, rbe2
    for kind, mp in (
        ("fix_rotation", "Structure.left"),
        ("thermal_face", "Structure.top"),
        ("no_slip", "Structure.top"),
        ("rbe2", "Structure.right"),
    ):
        r = tools["add_boundary_condition"](str(pp), kind, mp)
        assert "error" not in r, (kind, r)


def test_phase1_new_output_formats(tmp_path):
    tools = _scaffold_tools()
    pp = tmp_path / "ProjectParameters.json"
    values = scaffold._resolve_values("structural_static", None)
    pp.write_text(scaffold.render_template_file("structural_static", "ProjectParameters.json", values))

    for fmt, extra in (
        ("vtu", {"file_format": "ascii", "output_path": "vtu_out"}),
        ("ensight", {"file_format": "ascii", "output_path": "ensight_out"}),
        ("gid", {"file_format": "GiD_PostAscii", "output_file": "gid_res"}),
        ("line", {"position": [0, 0, 0], "end_position": [1, 0, 0], "sampling_points": 10}),
        ("multiple_points", {"positions": [[0, 0, 0], [1, 0, 0]]}),
        ("csv_points", {"positions": [[0, 0, 0], [1, 0, 0]]}),
    ):
        r = tools["add_output_process"](str(pp), format=fmt, variables=["DISPLACEMENT"], **extra)
        assert "error" not in r, (fmt, r)

    loaded = json.loads(pp.read_text())
    assert "vtu_output" in loaded["output_processes"]
    assert "ensight_output" in loaded["output_processes"]
    assert "gid_output" in loaded["output_processes"]


def test_phase1_runner_analysis_classes():
    from kratos_mcp import runner

    for key in (
        "structural_load_stepping", "structural_prebuckling", "structural_adaptive",
        "geomechanics", "rans", "shallow_water", "dem", "mpm", "optimization",
    ):
        assert key in runner.ANALYSIS_CLASSES

