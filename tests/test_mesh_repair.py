from __future__ import annotations

import json

from kratos_mcp import mdpa, mesh_repair as mr
from kratos_mcp.tools import mesh_edit as mesh_edit_tools, scaffold


def _tools():
    tools = {}

    class FakeMCP:
        def tool(self, *a, **k):
            def deco(fn):
                tools[fn.__name__] = fn
                return fn
            return deco

    mesh_edit_tools.register(FakeMCP())
    return tools


def test_mdpa_constraints_roundtrip():
    text = """
Begin Nodes
  1 0.0 0.0 0.0
  2 1.0 0.0 0.0
End Nodes

Begin Elements SmallDisplacementElement2D2N
  1 1 1 2
End Elements

Begin Constraints LinearMasterSlaveConstraint
  1 1 DISPLACEMENT_X 2 DISPLACEMENT_X 1.0 0.0
End Constraints

Begin SubModelPart mpc_group
  Begin SubModelPartNodes
    1
    2
  End SubModelPartNodes
  Begin SubModelPartConstraints
    1
  End SubModelPartConstraints
End SubModelPart
"""
    m = mdpa.parse(text)
    assert not m.skipped_blocks
    assert len(m.constraints) == 1
    assert m.constraints[0][0] == "LinearMasterSlaveConstraint"
    assert m.sub_model_parts["mpc_group"].constraints == [1]
    assert m.inspect()["num_constraint_blocks"] == 1

    m2 = mdpa.parse(m.dumps())
    assert m2.constraints == m.constraints
    assert m2.sub_model_parts["mpc_group"].constraints == [1]


def test_merge_nodes_and_remove_orphans(tmp_path):
    m = mdpa.create_rectangle_mesh(1.0, 1.0, 2, 2)
    # Add a coincident duplicate of node 1 and an orphan node
    next_id = max(m.nodes) + 1
    m.nodes[next_id] = m.nodes[1]
    m.nodes[next_id + 1] = (10.0, 10.0, 0.0)
    p = tmp_path / "mesh.mdpa"
    m.write(p)

    tools = _tools()
    res = tools["mdpa_merge_nodes"](str(p), tolerance=1e-6)
    assert "error" not in res
    assert res["result"]["merged_nodes"] == 1

    dry = tools["mdpa_remove_orphans"](str(p), dry_run=True)
    assert dry["orphan_count"] == 1
    rem = tools["mdpa_remove_orphans"](str(p), dry_run=False)
    assert rem["result"]["removed"] == 1


def test_fix_orientation_region_algebra_rename_smooth_islands(tmp_path):
    m = mdpa.create_rectangle_mesh(2.0, 1.0, 4, 2, triangles=True)
    # Invert element 1
    tname = next(iter(m.elements))
    pid, nids = m.elements[tname][1]
    m.elements[tname][1] = (pid, [nids[0], nids[2], nids[1]])

    # Add a disconnected single-element island
    base = max(m.nodes) + 1
    m.nodes[base] = (10.0, 0.0, 0.0)
    m.nodes[base + 1] = (11.0, 0.0, 0.0)
    m.nodes[base + 2] = (10.0, 1.0, 0.0)
    m.elements[tname][999] = (1, [base, base + 1, base + 2])

    p = tmp_path / "mesh.mdpa"
    m.write(p)
    tools = _tools()

    # Preflight detects inverted cell and 2 components
    pf = tools["case_preflight"](str(p))
    assert not pf["ok"]
    assert pf["summary"]["components"] == 2

    # Fix orientation
    fx = tools["mdpa_fix_orientation"](str(p))
    assert fx["result"]["flipped_count"] == 1

    # Remove 1-cell island
    isl = tools["mdpa_remove_islands"](str(p), min_cells=2)
    assert isl["result"]["islands_removed"] == 1

    # Region algebra union(left, right) -> ends
    alg = tools["mdpa_region_algebra"](str(p), "union", ["left", "right"], "ends")
    assert alg["result"]["nodes"] > 0

    # Rename ends -> boundaries
    ren = tools["mdpa_rename_sub_model_part"](str(p), "ends", "boundaries")
    assert ren["result"]["new_name"] == "boundaries"

    # Smooth interior
    sm = tools["mdpa_smooth"](str(p), method="taubin", iterations=3)
    assert sm["result"]["moved_nodes"] > 0


def test_preflight_detects_dummy_load_condition(tmp_path):
    m = mdpa.create_rectangle_mesh(1.0, 0.2, 4, 2, condition_name="LineCondition2D2N")
    mp = tmp_path / "mesh.mdpa"
    m.write(mp)

    values = scaffold._resolve_values("structural_static", None)
    pp = json.loads(scaffold.render_template_file("structural_static", "ProjectParameters.json", values))
    pp["processes"]["loads_process_list"].append({
        "python_module": "assign_vector_by_direction_to_condition_process",
        "Parameters": {"model_part_name": "Structure.right", "variable_name": "LINE_LOAD"},
    })
    pp_file = tmp_path / "ProjectParameters.json"
    pp_file.write_text(json.dumps(pp))

    pf = _tools()["case_preflight"](str(mp), str(pp_file))
    assert not pf["ok"]
    assert any("LoadCondition" in i for i in pf["issues"])
