"""Project scaffolding tools: ProjectParameters.json, Materials.json, cases.

Templates live in kratos_mcp/templates/<name>/ as JSON with {{placeholder}}
markers; templates/registry.json holds per-template metadata and defaults.
Substitution rules: a quoted "{{key}}" is replaced by the JSON encoding of
the value (so numbers/arrays stay typed); a bare {{key}} inside a longer
string is replaced textually."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import anyio

from .. import bridge, cosim, fsi, mdpa as mdpa_mod, optimization, process_catalog, project_edit, remesh, rom
from .environment import KNOWN_SOLVERS

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


def load_registry() -> dict[str, Any]:
    return json.loads((TEMPLATES_DIR / "registry.json").read_text())


def load_material_presets() -> dict[str, Any]:
    return json.loads((TEMPLATES_DIR / "material_presets.json").read_text())


def load_linear_solver_presets() -> dict[str, Any]:
    return json.loads((TEMPLATES_DIR / "linear_solvers.json").read_text())


def render(text: str, values: dict[str, Any]) -> str:
    def quoted(m: re.Match) -> str:
        key = m.group(1)
        if key not in values:
            raise KeyError(f"Missing template placeholder '{key}'")
        return json.dumps(values[key])

    def bare(m: re.Match) -> str:
        key = m.group(1)
        if key not in values:
            raise KeyError(f"Missing template placeholder '{key}'")
        return str(values[key])

    text = re.sub(r'"\{\{(\w+)\}\}"', quoted, text)
    return re.sub(r"\{\{(\w+)\}\}", bare, text)


def render_template_file(template: str, filename: str, values: dict[str, Any]) -> str:
    tpl_path = TEMPLATES_DIR / template / f"{filename}.tpl"
    if not tpl_path.is_file():
        raise FileNotFoundError(f"Template '{template}' has no {filename}")
    return render(tpl_path.read_text(), values)


def _resolve_values(template: str, overrides: dict[str, Any] | None) -> dict[str, Any]:
    registry = load_registry()
    if template not in registry:
        raise KeyError(f"Unknown template '{template}'. Available: {sorted(registry)}")
    values = dict(registry[template]["placeholders"])
    for key, val in (overrides or {}).items():
        if key not in values:
            raise KeyError(
                f"Template '{template}' has no placeholder '{key}'. "
                f"Available: {sorted(values)}")
        values[key] = val
    return values


# --------------------------------------------------- process block builders

def _vector_process(model_part: str, variable: str, value: list,
                    constrained: bool | list[bool], interval: list) -> dict[str, Any]:
    c = list(constrained) if isinstance(constrained, (list, tuple)) else [bool(constrained)] * 3
    if len(c) != 3:
        raise ValueError(f"constrained list must have 3 booleans, got {c!r}")
    return {
        "python_module": "assign_vector_variable_process",
        "kratos_module": "KratosMultiphysics",
        "process_name": "AssignVectorVariableProcess",
        "Parameters": {
            "model_part_name": model_part,
            "variable_name": variable,
            "interval": interval,
            "constrained": c,
            "value": value,
        },
    }


def _scalar_process(model_part: str, variable: str, value: float,
                    constrained: bool, interval: list) -> dict[str, Any]:
    return {
        "python_module": "assign_scalar_variable_process",
        "kratos_module": "KratosMultiphysics",
        "process_name": "AssignScalarVariableProcess",
        "Parameters": {
            "model_part_name": model_part,
            "variable_name": variable,
            "interval": interval,
            "constrained": constrained,
            "value": value,
        },
    }


def _direction_to_conditions_process(model_part: str, variable: str, modulus: float,
                                     direction: list, interval: list) -> dict[str, Any]:
    return {
        "python_module": "assign_vector_by_direction_to_condition_process",
        "kratos_module": "KratosMultiphysics",
        "check": "DirectorVectorNonZero direction",
        "process_name": "AssignVectorByDirectionToConditionProcess",
        "Parameters": {
            "model_part_name": model_part,
            "variable_name": variable,
            "interval": interval,
            "modulus": modulus,
            "direction": direction,
        },
    }


def _scalar_to_conditions_process(model_part: str, variable: str, value: float,
                                  interval: list) -> dict[str, Any]:
    return {
        "python_module": "assign_scalar_variable_to_conditions_process",
        "kratos_module": "KratosMultiphysics",
        "process_name": "AssignScalarVariableToConditionsProcess",
        "Parameters": {
            "model_part_name": model_part,
            "variable_name": variable,
            "interval": interval,
            "value": value,
        },
    }


def _direction_process(model_part: str, variable: str, modulus: float,
                       direction: list, interval: list) -> dict[str, Any]:
    return {
        "python_module": "assign_vector_by_direction_process",
        "kratos_module": "KratosMultiphysics",
        "check": "DirectorVectorNonZero direction",
        "process_name": "AssignVectorByDirectionProcess",
        "Parameters": {
            "model_part_name": model_part,
            "variable_name": variable,
            "interval": interval,
            "constrained": False,
            "modulus": modulus,
            "direction": direction,
        },
    }


# kind -> (builder id, default variable, default process list)
BC_KINDS: dict[str, tuple[str, str, str]] = {
    "fix_displacement":   ("vector", "DISPLACEMENT", "constraints_process_list"),
    "prescribed_displacement": ("vector", "DISPLACEMENT", "constraints_process_list"),
    "fix_rotation":       ("vector", "ROTATION", "constraints_process_list"),
    "prescribed_rotation": ("vector", "ROTATION", "constraints_process_list"),
    "fix_velocity":       ("vector", "VELOCITY", "boundary_conditions_process_list"),
    "inlet_velocity":     ("vector", "VELOCITY", "boundary_conditions_process_list"),
    "outlet_pressure":    ("scalar", "PRESSURE", "boundary_conditions_process_list"),
    "no_slip":            ("noslip", "VELOCITY", "boundary_conditions_process_list"),
    "slip":               ("slip", "VELOCITY", "boundary_conditions_process_list"),
    "wall_law":           ("wall_law", "VELOCITY", "boundary_conditions_process_list"),
    "fix_temperature":    ("scalar", "TEMPERATURE", "constraints_process_list"),
    "thermal_face":       ("thermal_face", "TEMPERATURE", "constraints_process_list"),
    "point_load":         ("direction_to_conditions", "POINT_LOAD", "loads_process_list"),
    "line_load":          ("direction_to_conditions", "LINE_LOAD", "loads_process_list"),
    "surface_load":       ("direction_to_conditions", "SURFACE_LOAD", "loads_process_list"),
    "moment_load":        ("direction_to_conditions", "POINT_MOMENT", "loads_process_list"),
    "pressure_load":      ("scalar_to_conditions", "POSITIVE_FACE_PRESSURE", "loads_process_list"),
    "surface_heat_flux":  ("scalar_to_conditions", "FACE_HEAT_FLUX", "fluxes_process_list"),
    "volume_heat_source": ("scalar", "HEAT_FLUX", "fluxes_process_list"),
    "self_weight":        ("direction", "VOLUME_ACCELERATION", "loads_process_list"),
    "initial_state":      ("initial_state", "INITIAL_STRESS", "initial_conditions_process_list"),
    "local_axes_cartesian": ("local_axes_cartesian", "", "list_other_processes"),
    "local_axes_cylindrical": ("local_axes_cylindrical", "", "list_other_processes"),
    "rbe2":               ("rbe2", "DISPLACEMENT", "constraints_process_list"),
    "rbe3":               ("rbe3", "DISPLACEMENT", "constraints_process_list"),
    # generic: any variable (pass `variable`); fix_* constrains the DOFs, assign_* only sets values
    "fix_scalar":         ("scalar", "", "constraints_process_list"),
    "assign_scalar":      ("scalar", "", "list_other_processes"),
    "fix_vector":         ("vector", "", "constraints_process_list"),
    "assign_vector":      ("vector", "", "list_other_processes"),
}


def _direction_from_mesh_part(parameters_file: Path, model_part: str, mode: str) -> list[float]:
    """Derive a unit normal or tangent vector from a SubModelPart's conditions or elements."""
    import numpy as np

    params = project_edit.load_json(parameters_file)
    solver = params.get("solver_settings", {})
    mis = solver.get("model_import_settings", {})
    name = mis.get("input_filename")
    if not name:
        raise ValueError("Cannot derive direction_from_part: ProjectParameters has no mdpa input_filename")
    mdpa_path = parameters_file.parent / (name if name.endswith(".mdpa") else f"{name}.mdpa")
    mesh = mdpa_mod.read(mdpa_path)
    root = solver.get("model_part_name", "")
    local = model_part[len(root) + 1:] if root and model_part.startswith(root + ".") else model_part
    part = mdpa_mod.find_part(mesh, local)
    if part is None:
        raise ValueError(f"SubModelPart '{local}' not found in {mdpa_path.name}")

    # Collect condition or element node lists belonging to this part
    node_lists: list[list[int]] = []
    if part.conditions:
        by_id = {cid: nids for ents in mesh.conditions.values() for cid, (_pid, nids) in ents.items()}
        node_lists = [by_id[i] for i in part.conditions if i in by_id]
    elif part.elements:
        by_id = {eid: nids for ents in mesh.elements.values() for eid, (_pid, nids) in ents.items()}
        node_lists = [by_id[i] for i in part.elements if i in by_id]
    if not node_lists:
        raise ValueError(f"SubModelPart '{local}' has no conditions or elements to derive a {mode}")

    vec_sum = np.zeros(3, dtype=float)
    for nids in node_lists:
        if len(nids) == 2:
            p0 = np.array(mesh.nodes[nids[0]], dtype=float)
            p1 = np.array(mesh.nodes[nids[1]], dtype=float)
            t = p1 - p0
            if mode == "tangent":
                vec_sum += t
            else:  # 2D outward/right-hand normal in XY plane
                vec_sum += np.array([t[1], -t[0], 0.0])
        elif len(nids) >= 3:
            p0 = np.array(mesh.nodes[nids[0]], dtype=float)
            p1 = np.array(mesh.nodes[nids[1]], dtype=float)
            p2 = np.array(mesh.nodes[nids[2]], dtype=float)
            e1, e2 = p1 - p0, p2 - p0
            if mode == "tangent":
                vec_sum += e1
            else:
                vec_sum += np.cross(e1, e2)
    norm = float(np.linalg.norm(vec_sum))
    if norm <= 1e-15:
        raise ValueError(f"Could not compute non-zero {mode} vector for SubModelPart '{local}'")
    return [float(v / norm) for v in vec_sum]


def _merge_process_defaults(block: dict[str, Any]) -> dict[str, Any]:
    """Fill a process block's Parameters with the module's real Kratos
    default_settings for any key the caller did not already set (existing
    values win). Keeps hand-authored blocks complete and correct even when
    Kratos changes a default. No-op when the source tree / parsed defaults are
    unavailable (e.g. a pip-only install), so blocks still work as before."""
    module = block.get("python_module")
    if not module:
        return block
    info = process_catalog.get_process_defaults(module)
    if not info:
        return block
    params = block.setdefault("Parameters", {})
    for key, value in info["default_settings"].items():
        if key == "help":
            continue
        params.setdefault(key, value)
    return block


def infer_solver_module(parameters: dict[str, Any]) -> str | None:
    """Best-effort mapping from solver_settings.solver_type to the solver module."""
    solver_type = str(parameters.get("solver_settings", {}).get("solver_type", ""))
    for solvers in KNOWN_SOLVERS.values():
        if solver_type in solvers:
            return solvers[solver_type]
    return None


def _submodelpart_paths(m: mdpa_mod.Mdpa) -> set[str]:
    return set(mdpa_mod.part_paths(m))


def _case_model_parts(params_path: Path) -> tuple[str, set[str]] | None:
    """(root model part name, SubModelPart paths) of the mesh a single-stage
    parameters file imports, or None when it cannot be read (the regular
    validation reports that)."""
    try:
        solver = json.loads(params_path.read_text()).get("solver_settings", {})
        import_settings = solver.get("model_import_settings", {})
        name = import_settings.get("input_filename")
        if import_settings.get("input_type", "mdpa") != "mdpa" or not name:
            return None
        mesh = mdpa_mod.read(params_path.parent / (name if name.endswith(".mdpa") else f"{name}.mdpa"))
    except (ValueError, OSError, AttributeError):
        return None
    return solver.get("model_part_name", ""), _submodelpart_paths(mesh)


def _collect_model_part_refs(node: Any) -> set[str]:
    refs: set[str] = set()
    if isinstance(node, dict):
        for key, val in node.items():
            if key == "model_part_name" and isinstance(val, str):
                refs.add(val)
            else:
                refs |= _collect_model_part_refs(val)
    elif isinstance(node, list):
        for item in node:
            refs |= _collect_model_part_refs(item)
    return refs


def _validate_multistage(case: Path, params: dict[str, Any]) -> dict[str, Any]:
    """Static validation of an orchestrator/stages multi-stage case: stage
    structure, execution_list consistency, per-stage mesh/material refs, and
    model-part references cross-checked against the shared/imported mesh."""
    issues: list[str] = []
    warnings: list[str] = []

    settings = params["orchestrator"].get("settings", {})
    execution_list = settings.get("execution_list", [])
    stages = params["stages"]
    for stage_name in execution_list:
        if stage_name not in stages:
            issues.append(f"execution_list references unknown stage '{stage_name}'")
    for stage_name in stages:
        if stage_name not in execution_list:
            warnings.append(f"stage '{stage_name}' is not in execution_list "
                            "(it will not run)")

    # Track meshes imported by earlier stages so use_input_model_part stages
    # can be cross-checked against the model part they reuse.
    meshes_by_model_part: dict[str, Any] = {}
    for stage_name in execution_list:
        stage = stages.get(stage_name, {})
        stage_settings = stage.get("stage_settings", {})
        solver = stage_settings.get("solver_settings", {})
        if not solver:
            issues.append(f"stage '{stage_name}' has no solver_settings")
            continue
        model_part = solver.get("model_part_name", "")
        mis = solver.get("model_import_settings", {})
        input_type = mis.get("input_type", "mdpa")
        mesh = None
        if input_type == "mdpa":
            input_filename = mis.get("input_filename")
            if not input_filename:
                issues.append(f"stage '{stage_name}': model_import_settings.input_filename missing")
            else:
                mdpa_path = case / (input_filename if input_filename.endswith(".mdpa") else f"{input_filename}.mdpa")
                if not mdpa_path.is_file():
                    issues.append(f"stage '{stage_name}': mesh file {mdpa_path.name} not found")
                else:
                    try:
                        mesh = mdpa_mod.read(mdpa_path)
                        issues.extend(f"stage '{stage_name}': {e}" for e in mesh.validate())
                        meshes_by_model_part[model_part] = mesh
                    except (ValueError, OSError) as exc:
                        issues.append(f"stage '{stage_name}': could not parse {mdpa_path.name}: {exc}")
        else:  # use_input_model_part -> reuse an earlier stage's mesh
            mesh = meshes_by_model_part.get(model_part)
            if mesh is None:
                warnings.append(f"stage '{stage_name}' reuses model part '{model_part}' "
                                "but no earlier stage imported it")

        mats_name = solver.get("material_import_settings", {}).get("materials_filename")
        materials = None
        if mats_name:
            mfile = case / mats_name
            if not mfile.is_file():
                issues.append(f"stage '{stage_name}': materials file {mats_name} not found")
            else:
                try:
                    materials = json.loads(mfile.read_text())
                except json.JSONDecodeError as exc:
                    issues.append(f"stage '{stage_name}': invalid JSON in {mats_name}: {exc}")

        if mesh is not None:
            available = _submodelpart_paths(mesh)
            refs = _collect_model_part_refs(stage_settings.get("processes", {}))
            refs |= _collect_model_part_refs(stage_settings.get("output_processes", {}))
            if materials:
                refs |= _collect_model_part_refs(materials)
            for ref in sorted(refs):
                local = ref[len(model_part) + 1:] if model_part and ref.startswith(model_part + ".") else ref
                if local == model_part or ref == model_part:
                    continue
                if local not in available:
                    issues.append(
                        f"stage '{stage_name}': model_part_name '{ref}' does not match any "
                        f"SubModelPart in the mesh (available: {sorted(available)})")

    return {"valid": not issues, "issues": issues, "warnings": warnings,
            "deep_validated": False}


def _validate_solver_settings(pfile: Path, params: dict[str, Any],
                              result: dict[str, Any], stage_name: str | None = None) -> bool:
    prefix = f"stages.{stage_name}.stage_settings." if stage_name is not None else ""
    module = infer_solver_module(params)
    if module is None:
        result["warnings"].append(prefix + "solver_settings: could not infer solver module; skipped Kratos-side validation")
        return False
    args = {"parameters_file": str(pfile), "solver_module": module}
    if stage_name is not None:
        args["stage_name"] = stage_name
    try:
        checked = bridge.run_op("validate_parameters", args)
    except bridge.BridgeError as exc:
        result["warnings"].append(prefix + f"solver_settings: Kratos-side validation unavailable: {exc}")
        return False
    result["issues"].extend(prefix + issue for issue in checked.get("issues", []))
    result["warnings"].extend(prefix + "solver_settings: " + warning for warning in checked.get("warnings", []))
    result["valid"] = result["valid"] and checked.get("valid", not checked.get("issues"))
    return checked.get("deep_validated", False)


def validate_case_files(case_dir: str | Path, parameters_file: str = "ProjectParameters.json",
                        deep: bool = True) -> dict[str, Any]:
    """Static + (optionally) Kratos-backed validation of a case directory.

    Shared by the validate_project_parameters and validate_case tools.
    """
    case = Path(case_dir).expanduser().resolve()
    issues: list[str] = []
    warnings: list[str] = []

    pfile = case / parameters_file
    if not pfile.is_file():
        return {"valid": False, "issues": [f"{pfile} does not exist"], "warnings": [], "deep_validated": False}
    try:
        params = json.loads(pfile.read_text())
    except json.JSONDecodeError as exc:
        return {"valid": False, "issues": [f"Invalid JSON in {pfile.name}: {exc}"], "warnings": [], "deep_validated": False}

    if cosim.is_cosim(params):
        sub_deep: list[bool] = []

        def validate_kratos_solver(_name: str, path: Path, _solver: dict[str, Any]) -> dict[str, Any]:
            sub = validate_case_files(case, path.name, deep)
            sub_deep.append(sub["deep_validated"])
            return sub

        result = cosim.validate(case, params, validate_kratos_solver, _case_model_parts)
        # Only Kratos-wrapped sub-solvers have a Kratos-side check to run.
        result["deep_validated"] = bool(sub_deep) and all(sub_deep)
        return result

    if fsi.is_fsi(params):
        result = fsi.validate(case, params, _submodelpart_paths)
        if deep:
            try:
                compiled = set(bridge.run_op("list_applications", {}))
            except bridge.BridgeError as exc:
                result["warnings"].append(f"required applications not checked: {exc}")
            else:
                missing = [a for a in fsi.REQUIRED_APPLICATIONS if a not in compiled]
                if missing:
                    result["valid"] = False
                    result["issues"].append(
                        f"required applications not available in this Kratos build: {missing}")
                else:
                    result["deep_validated"] = True
        return result

    if "orchestrator" in params and "stages" in params:
        result = _validate_multistage(case, params)
        if deep and result["valid"]:
            names = params["orchestrator"].get("settings", {}).get("execution_list", [])
            checks = [_validate_solver_settings(pfile, params["stages"][name]["stage_settings"], result, name)
                      for name in names]
            result["deep_validated"] = bool(checks) and all(checks)
        return result

    for key in ("problem_data", "solver_settings"):
        if key not in params:
            issues.append(f"Missing required top-level key '{key}'")

    solver = params.get("solver_settings", {})
    mesh = None
    if solver.get("model_import_settings", {}).get("input_type") == "rest":
        from ..checkpoints import restart_file
        try:
            restart = restart_file(solver["model_import_settings"], case)
            if not restart.is_file():
                issues.append(f"Restart file not found: {restart}")
        except (KeyError, ValueError, TypeError) as exc:
            issues.append(f"Invalid restart settings: {exc}")
    input_filename = solver.get("model_import_settings", {}).get("input_filename")
    if solver.get("model_import_settings", {}).get("input_type", "mdpa") == "mdpa":
        if not input_filename:
            issues.append("solver_settings.model_import_settings.input_filename is missing")
        else:
            mdpa_path = case / (input_filename if input_filename.endswith(".mdpa") else f"{input_filename}.mdpa")
            if not mdpa_path.is_file():
                issues.append(f"Mesh file {mdpa_path.name} not found in {case}")
            else:
                try:
                    mesh = mdpa_mod.read(mdpa_path)
                    issues.extend(mesh.validate())
                except (ValueError, OSError) as exc:
                    issues.append(f"Could not parse {mdpa_path.name}: {exc}")

    materials_filename = solver.get("material_import_settings", {}).get("materials_filename")
    materials = None
    if materials_filename:
        mfile = case / materials_filename
        if not mfile.is_file():
            issues.append(f"Materials file {materials_filename} not found in {case}")
        else:
            try:
                materials = json.loads(mfile.read_text())
            except json.JSONDecodeError as exc:
                issues.append(f"Invalid JSON in {materials_filename}: {exc}")

    # Cross-check model part references against the mesh submodelparts.
    if mesh is not None:
        available = _submodelpart_paths(mesh)
        root = solver.get("model_part_name", "")
        refs = _collect_model_part_refs(params.get("processes", {}))
        refs |= _collect_model_part_refs(params.get("output_processes", {}))
        if materials:
            refs |= _collect_model_part_refs(materials)
        for ref in sorted(refs):
            local = ref[len(root) + 1:] if root and ref.startswith(root + ".") else ref
            if local == root or ref == root:
                continue
            if local not in available:
                issues.append(
                    f"model_part_name '{ref}' does not match any SubModelPart in the mesh "
                    f"(available: {sorted(available)})")

    if remesh.has_remeshing(params):
        meshing_available = None
        if deep:
            try:
                meshing_available = bool(bridge.run_op("meshing_support").get("mmg"))
            except bridge.BridgeError as exc:
                warnings.append(f"MMG availability not checked: {exc}")
        remesh_issues, remesh_warnings = remesh.validate(params, solver.get("model_part_name"),
                                                         meshing_available)
        issues.extend(remesh_issues)
        warnings.extend(remesh_warnings)

    result: dict[str, Any] = {"valid": not issues, "issues": issues, "warnings": warnings,
                              "deep_validated": False}

    if deep and not issues:
        result["deep_validated"] = _validate_solver_settings(pfile, params, result)
    return result


# ------------------------------------------------------------------ register

def register(mcp) -> None:

    @mcp.tool()
    def list_templates() -> dict[str, Any]:
        """List the available case templates (structural_static,
        thermal_transient, fluid_transient, ...) with their descriptions,
        required applications and placeholder defaults."""
        return load_registry()

    @mcp.tool()
    def create_project_parameters(
        template: str,
        output_file: str | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Generate a ProjectParameters.json from a template (see
        list_templates). overrides replaces placeholder defaults, e.g.
        {"end_time": 2.0, "fix_model_part": "Structure.left"}. When
        output_file is given the JSON is written there; the content is
        always returned."""
        values = _resolve_values(template, overrides)
        content = render_template_file(template, "ProjectParameters.json", values)
        parsed = json.loads(content)  # guarantee valid JSON
        out: dict[str, Any] = {"parameters": parsed}
        if output_file:
            path = Path(output_file).expanduser().resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
            out["written_to"] = str(path)
        return out

    @mcp.tool()
    def list_material_presets() -> dict[str, Any]:
        """List the curated material presets usable as 'preset' in
        create_materials. Each carries a constitutive_law name and default
        Variables for a physical material model (linear elastic, Von Mises
        plasticity, isotropic damage, Newtonian fluid). Cross-check law names
        with kratos_list_constitutive_laws for your compiled build."""
        return load_material_presets()

    @mcp.tool()
    def list_linear_solver_presets() -> dict[str, Any]:
        """List curated linear_solver_settings presets (serial: sparse_lu,
        skyline_lu, amgcl, cg, bicgstab; MPI/Trilinos: amgcl_mpi, amesos,
        aztec, ml). Each 'settings' block is a drop-in for
        solver_settings.linear_solver_settings in a ProjectParameters."""
        return load_linear_solver_presets()

    @mcp.tool()
    def create_materials(
        output_file: str,
        materials: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Write a Kratos Materials.json. Each entry needs 'model_part_name'
        (e.g. 'Structure.domain'). Provide either a 'preset' (a name from
        list_material_presets, which fills constitutive_law + default
        variables) or an explicit 'constitutive_law' (e.g.
        'LinearElasticPlaneStrain2DLaw') plus 'variables' (e.g.
        {"YOUNG_MODULUS": 2.1e11}). With a preset, any 'variables' you pass
        override the preset's defaults; 'constitutive_law' is optional
        (thermal problems have none)."""
        presets = load_material_presets()
        props = []
        for i, mat in enumerate(materials, start=1):
            if "model_part_name" not in mat:
                return {"error": f"materials[{i-1}] is missing 'model_part_name'"}
            law = mat.get("constitutive_law")
            variables = dict(mat.get("variables", {}))
            preset_name = mat.get("preset")
            if preset_name is not None:
                preset = presets.get(preset_name)
                if preset is None:
                    return {"error": f"materials[{i-1}] has unknown preset "
                                     f"'{preset_name}'. Available: {sorted(presets)}"}
                law = law or preset.get("constitutive_law")
                merged = dict(preset.get("variables", {}))
                merged.update(variables)  # caller overrides preset defaults
                variables = merged
            entry: dict[str, Any] = {
                "model_part_name": mat["model_part_name"],
                "properties_id": mat.get("properties_id", i),
                "Material": {
                    "Variables": variables,
                    "Tables": {},
                },
            }
            if law:
                entry["Material"]["constitutive_law"] = {"name": law}
            props.append(entry)
        content = {"properties": props}
        path = Path(output_file).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(content, indent=4))
        return {"written_to": str(path), "materials": content}

    @mcp.tool()
    def create_project(
        directory: str,
        template: str,
        name: str = "case",
        overrides: dict[str, Any] | None = None,
        create_demo_mesh: bool = False,
    ) -> dict[str, Any]:
        """Scaffold a complete Kratos case directory from a template:
        ProjectParameters.json + Materials.json (+ optionally a small demo
        rectangle mesh wired to the template defaults, so the case runs out
        of the box). Returns the created file paths and next steps."""
        registry = load_registry()
        if template not in registry:
            return {"error": f"Unknown template '{template}'. Available: {sorted(registry)}"}
        meta = registry[template]
        values = _resolve_values(template, {"problem_name": name, **(overrides or {})})

        case = Path(directory).expanduser().resolve()
        case.mkdir(parents=True, exist_ok=True)

        pp = render_template_file(template, "ProjectParameters.json", values)
        json.loads(pp)
        (case / "ProjectParameters.json").write_text(pp)

        mats = render_template_file(template, "Materials.json", values)
        json.loads(mats)
        (case / values["materials_filename"]).write_text(mats)

        created = [str(case / "ProjectParameters.json"), str(case / values["materials_filename"])]
        next_steps = []
        mdpa_path = case / f"{values['mdpa_basename']}.mdpa"
        if create_demo_mesh:
            mesh = mdpa_mod.create_rectangle_mesh(
                width=1.0, height=0.2, nx=10, ny=2,
                element_name=meta["default_element"],
                condition_name=meta["default_condition"],
                triangles=meta["default_element"].endswith("3N"),
            )
            mesh.write(mdpa_path)
            created.append(str(mdpa_path))
        else:
            next_steps.append(
                f"Create the mesh at {mdpa_path} (e.g. with mdpa_create_structured_mesh, "
                f"element_name='{meta['default_element']}')")
        next_steps.append(f"Validate with validate_case('{case}')")
        next_steps.append(f"Run with run_simulation('{case}')")
        return {"case_dir": str(case), "created": created,
                "required_applications": meta["required_applications"],
                "next_steps": next_steps}

    @mcp.tool()
    def create_multistage_project(
        directory: str,
        stages: list[dict[str, Any]],
        name: str = "case",
        stage_checkpoints: bool = False,
        create_demo_mesh: bool = False,
    ) -> dict[str, Any]:
        """Scaffold a Kratos multi-stage (orchestrated) case that chains
        several analyses in sequence, e.g. a continuation run or a coupled
        workflow where a later physics reads fields the earlier one wrote on
        the same mesh. Each element of 'stages' is
        {"name": "<stage_id>", "template": "<template>", "overrides": {...}}
        (overrides optional). Stages are composed via Kratos'
        SequentialOrchestrator (orchestrator + stages + execution_list) and run
        with run_simulation like any case.

        Mesh sharing: the first stage imports its mesh (mdpa); a later stage
        whose solver model_part_name matches an earlier stage's REUSES that
        already-populated model part (input_type 'use_input_model_part'),
        which is how state flows between stages. A later stage with a distinct
        model_part_name imports its own mesh instead."""
        registry = load_registry()
        if not stages:
            return {"error": "Provide at least one stage."}

        case = Path(directory).expanduser().resolve()
        case.mkdir(parents=True, exist_ok=True)

        stage_bodies: dict[str, Any] = {}
        execution_list: list[str] = []
        materials_written: dict[str, str] = {}
        seen_model_parts: set[str] = set()
        first_meta: dict[str, Any] | None = None
        stage_keys = ("problem_data", "solver_settings", "processes",
                      "output_processes", "analysis_stage")

        for i, spec in enumerate(stages):
            stage_name = spec.get("name") or f"stage_{i + 1}"
            template = spec.get("template")
            if template not in registry:
                return {"error": f"stages[{i}] has unknown template '{template}'. "
                                 f"Available: {sorted(registry)}"}
            if stage_name in stage_bodies:
                return {"error": f"Duplicate stage name '{stage_name}'."}
            meta = registry[template]
            if first_meta is None:
                first_meta = meta
            values = _resolve_values(
                template, {"problem_name": f"{name}_{stage_name}", **(spec.get("overrides") or {})})

            pp = json.loads(render_template_file(template, "ProjectParameters.json", values))
            settings = {k: pp[k] for k in stage_keys if k in pp}

            # Share the mesh across stages that target the same model part.
            solver = settings.get("solver_settings", {})
            model_part = solver.get("model_part_name", "")
            if model_part in seen_model_parts:
                solver["model_import_settings"] = {"input_type": "use_input_model_part"}
            else:
                seen_model_parts.add(model_part)

            stage_bodies[stage_name] = {"stage_settings": settings}
            execution_list.append(stage_name)

            # Render this stage's materials once per distinct filename.
            mats_name = values.get("materials_filename", "Materials.json")
            if mats_name not in materials_written:
                mats = render_template_file(template, "Materials.json", values)
                json.loads(mats)
                (case / mats_name).write_text(mats)
                materials_written[mats_name] = str(case / mats_name)

        project = {
            "orchestrator": {
                "name": "Orchestrators.KratosMultiphysics.SequentialOrchestrator",
                "settings": {
                    "echo_level": 0,
                    "execution_list": execution_list,
                    "load_from_checkpoint": None,
                    "stage_checkpoints": stage_checkpoints,
                },
            },
            "stages": stage_bodies,
        }

        pp_path = case / "ProjectParameters.json"
        pp_path.write_text(json.dumps(project, indent=4))
        created = [str(pp_path), *materials_written.values()]

        next_steps: list[str] = []
        # The first stage's mesh basename drives the shared mesh file.
        first_values = _resolve_values(stages[0]["template"],
                                       {"problem_name": name, **(stages[0].get("overrides") or {})})
        mdpa_path = case / f"{first_values['mdpa_basename']}.mdpa"
        if create_demo_mesh and first_meta is not None:
            mesh = mdpa_mod.create_rectangle_mesh(
                width=1.0, height=0.2, nx=10, ny=2,
                element_name=first_meta["default_element"],
                condition_name=first_meta["default_condition"],
                triangles=first_meta["default_element"].endswith("3N"),
            )
            mesh.write(mdpa_path)
            created.append(str(mdpa_path))
        else:
            next_steps.append(f"Create the shared mesh at {mdpa_path} "
                              f"(e.g. with mdpa_create_structured_mesh)")
        next_steps.append(f"Validate with validate_case('{case}')")
        next_steps.append(f"Run with run_simulation('{case}')")
        return {
            "case_dir": str(case),
            "created": created,
            "execution_list": execution_list,
            "next_steps": next_steps,
        }

    @mcp.tool()
    def create_cosim_project(
        directory: str,
        solvers: list[dict[str, Any]],
        couplings: list[dict[str, Any]],
        order: list[str] | None = None,
        coupled_solver: str = "gauss_seidel_weak",
        start_time: float = 0.0,
        end_time: float = 1.0,
        num_coupling_iterations: int = 10,
        convergence_criteria: list[dict[str, Any]] | None = None,
        convergence_accelerators: list[dict[str, Any]] | None = None,
        data_transfer_operators: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Scaffold a CoSimulation (coupled-solver) case: several solvers
        exchanging interface data inside every time step, run with
        run_simulation like any case (the runner drives it through
        CoSimulationAnalysis). Needs KratosCoSimulationApplication.

        'solvers' is a list of {"name", "type", "data", "parameters"?,
        "input_file"?}. 'type' is a CoSimulation wrapper module
        ('solver_wrappers.kratos.structural_mechanics_wrapper', ...) or the
        shorthands 'sdof' / 'sdof_static' (Python-only single-degree-of-freedom
        solvers: no mesh, ideal for learning/testing couplings). 'data' maps an
        interface-data name to {"model_part_name", "variable_name", "location"?}
        ('sdof' data gets "location": "model_part" automatically). Give
        'parameters' to have the solver's own parameter file written to
        <name>.json, or 'input_file' to reference one already in the directory.

        'couplings' is a list of {"from_solver", "from_data", "to_solver",
        "to_data", "operator"='copy', "options"=[]} (options e.g. 'swap_sign').
        'order' is the coupling sequence (default: solver order); a coupling
        whose producer comes first is exchanged right after the producer
        solves, otherwise right before the consumer solves (previous
        iteration's value). 'coupled_solver' is 'gauss_seidel_weak' (one pass
        per step) or a strong variant ('gauss_seidel_strong', 'jacobi_strong')
        that iterates until every entry of 'convergence_criteria' (e.g.
        {"type": "relative_norm_initial_residual", "solver": s, "data_name": d,
        "abs_tolerance": 1e-10, "rel_tolerance": 1e-8}) holds, optionally
        accelerated by 'convergence_accelerators' (e.g. {"type": "aitken",
        "solver": s, "data_name": d}). The result is statically validated."""
        if not solvers:
            return {"error": "Provide at least one solver."}
        if not couplings:
            return {"error": "Provide at least one coupling."}

        case = Path(directory).expanduser().resolve()
        shorthand = {"sdof": cosim.SDOF_WRAPPER, "sdof_static": cosim.SDOF_STATIC_WRAPPER}
        resolved: dict[str, dict[str, Any]] = {}
        files: dict[str, Any] = {}
        for i, spec in enumerate(solvers):
            sname = spec.get("name")
            if not sname or not isinstance(sname, str) or "." in sname:
                return {"error": f"solvers[{i}] needs a 'name' without dots."}
            if sname in resolved:
                return {"error": f"Duplicate solver name '{sname}'."}
            stype = spec.get("type")
            if not stype:
                return {"error": f"solvers[{i}] ('{sname}') needs a 'type'."}
            stype = shorthand.get(stype, stype)
            data = {k: dict(v) for k, v in (spec.get("data") or {}).items()}
            if stype in shorthand.values():
                for body in data.values():
                    body.setdefault("model_part_name", "Sdof_Static" if stype == cosim.SDOF_STATIC_WRAPPER else "Sdof")
                    body.setdefault("location", "model_part")
            input_file = spec.get("input_file")
            if spec.get("parameters") is not None:
                input_file = input_file or sname
                files[input_file if input_file.endswith(".json") else f"{input_file}.json"] = spec["parameters"]
            if not input_file:
                return {"error": f"solvers[{i}] ('{sname}') needs 'parameters' or 'input_file'."}
            resolved[sname] = {"type": stype, "input_file": input_file, "data": data}

        try:
            project = cosim.compose(
                resolved, couplings, order=order, coupled_solver=coupled_solver,
                start_time=start_time, end_time=end_time,
                num_coupling_iterations=num_coupling_iterations,
                convergence_criteria=convergence_criteria,
                convergence_accelerators=convergence_accelerators,
                data_transfer_operators=data_transfer_operators)
        except (KeyError, ValueError) as exc:
            return {"error": f"Invalid coupling specification: {exc}"}

        case.mkdir(parents=True, exist_ok=True)
        created: list[str] = []
        for filename, body in files.items():
            (case / filename).write_text(json.dumps(body, indent=4))
            created.append(str(case / filename))
        pp_path = case / "ProjectParameters.json"
        pp_path.write_text(json.dumps(project, indent=4))
        created.insert(0, str(pp_path))

        check = validate_case_files(case, deep=False)
        next_steps = []
        if not check["valid"]:
            next_steps.append("Fix the reported issues, then re-run validate_case")
        next_steps += [f"Validate with validate_case('{case}')", f"Run with run_simulation('{case}')"]
        return {"case_dir": str(case), "created": created,
                "required_applications": ["CoSimulationApplication"],
                "coupling_order": [e["name"] for e in project["solver_settings"]["coupling_sequence"]],
                "validation": check, "next_steps": next_steps}

    @mcp.tool()
    def create_fsi_project(
        directory: str,
        length: float = 2.0,
        fluid_height: float = 1.0,
        wall_thickness: float = 0.4,
        fluid_divisions: list[int] | None = None,
        wall_divisions: list[int] | None = None,
        inlet_velocity: float = 1.0,
        ramp_time: float = 1.0,
        end_time: float = 2.0,
        time_step: float = 0.1,
        fluid_density: float = 1.0,
        fluid_viscosity: float = 1.0,
        young_modulus: float = 200.0,
        poisson_ratio: float = 0.3,
        dynamic_structure: bool = False,
        wall_density: float = 1.0,
        accelerator: str = "MVQN_recursive",
        coupling_tolerance: float = 1e-6,
        max_coupling_iterations: int = 25,
        output_interval: int = 5,
    ) -> dict[str, Any]:
        """Scaffold a partitioned fluid-structure interaction (FSI) case with
        Kratos' FSIApplication: a 2D channel [0,length]x[0,fluid_height] whose
        floor is an elastic block [0,length]x[-wall_thickness,0]. The fluid
        (monolithic Navier-Stokes, inlet velocity ramped over 'ramp_time',
        outlet pressure 0) loads the wall through the shared 'Interface'; the
        deformed wall moves the fluid mesh (ALE, mesh_solver_structural_similarity).
        Fluid and wall meshes are generated with DIFFERENT interface
        discretizations ('fluid_divisions' [nx, ny] triangles, 'wall_divisions'
        [nx, ny] quads), so the interface mapper does real work. Dirichlet-
        Neumann coupling is iterated each step until 'coupling_tolerance' using
        the convergence 'accelerator' (MVQN_recursive, MVQN, Relaxation = Aitken,
        constant_relaxation, ...). Writes ProjectParameters.json, fluid.mdpa,
        structure.mdpa, MaterialsFluid.json, MaterialsStructure.json and runs
        with run_simulation like any case. Needs FSIApplication,
        FluidDynamicsApplication, StructuralMechanicsApplication,
        MeshMovingApplication and MappingApplication.
        The defaults are a verified Stokes-like regime; the wall must be stiff
        enough relative to the fluid's added damping (roughly
        wall_thickness*viscosity*length^2/(E*fluid_height^3*time_step) << 1) or
        the Dirichlet-Neumann iteration diverges. The result is statically
        validated."""
        fluid_div = tuple(fluid_divisions or (30, 12))
        wall_div = tuple(wall_divisions or (20, 4))
        if len(fluid_div) != 2 or len(wall_div) != 2 or min(fluid_div + wall_div) < 1:
            return {"error": "fluid_divisions and wall_divisions must be [nx, ny] with positive integers."}
        for name, value in (("length", length), ("fluid_height", fluid_height),
                            ("wall_thickness", wall_thickness), ("time_step", time_step),
                            ("young_modulus", young_modulus), ("fluid_density", fluid_density),
                            ("fluid_viscosity", fluid_viscosity)):
            if not value > 0:
                return {"error": f"{name} must be positive, got {value!r}."}
        if not 0 <= poisson_ratio < 0.5:
            return {"error": f"poisson_ratio must be in [0, 0.5), got {poisson_ratio!r}."}
        if end_time <= 0 or ramp_time <= 0:
            return {"error": "end_time and ramp_time must be positive."}
        if accelerator not in fsi.ACCELERATORS:
            return {"error": f"Unknown accelerator '{accelerator}'. Available: {list(fsi.ACCELERATORS)}"}

        fluid_mesh, wall_mesh = fsi.flexible_wall_meshes(
            length, fluid_height, wall_thickness, fluid_div, wall_div)
        project = fsi.flexible_wall_parameters(
            length=length, fluid_height=fluid_height, inlet_velocity=inlet_velocity,
            ramp_time=ramp_time, start_time=0.0, end_time=end_time, time_step=time_step,
            structure_static=not dynamic_structure, nl_tol=coupling_tolerance,
            nl_max_it=max_coupling_iterations, accelerator=accelerator,
            output_interval=output_interval)
        fluid_mats, wall_mats = fsi.flexible_wall_materials(
            fluid_density=fluid_density, fluid_viscosity=fluid_viscosity,
            young_modulus=young_modulus, poisson_ratio=poisson_ratio, wall_density=wall_density)

        case = Path(directory).expanduser().resolve()
        case.mkdir(parents=True, exist_ok=True)
        created: list[str] = []
        for filename, body in (("ProjectParameters.json", project),
                               ("MaterialsFluid.json", fluid_mats),
                               ("MaterialsStructure.json", wall_mats)):
            (case / filename).write_text(json.dumps(body, indent=4))
            created.append(str(case / filename))
        created.append(str(fluid_mesh.write(case / "fluid.mdpa")))
        created.append(str(wall_mesh.write(case / "structure.mdpa")))

        check = validate_case_files(case, deep=False)
        next_steps = []
        if not check["valid"]:
            next_steps.append("Fix the reported issues, then re-run validate_case")
        next_steps += [f"Validate with validate_case('{case}')", f"Run with run_simulation('{case}')",
                       "Inspect coupling convergence with results_convergence(job_id)"]
        return {"case_dir": str(case), "created": created,
                "required_applications": list(fsi.REQUIRED_APPLICATIONS),
                "interface": {"fluid": fsi.FLUID_INTERFACE, "structure": fsi.STRUCTURE_INTERFACE},
                "validation": check, "next_steps": next_steps}

    @mcp.tool()
    def add_boundary_condition(
        parameters_file: str,
        kind: str,
        model_part: str,
        value: list[float] | float | None = None,
        modulus: float | None = None,
        direction: list[float] | None = None,
        interval: list | None = None,
        process_list: str | None = None,
        variable: str | None = None,
        stage: str | None = None,
        constrained: list[bool] | bool | None = None,
        direction_from_part: str | None = None,
        extra_parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Insert a boundary condition / load process block into an existing
        ProjectParameters.json. kind is one of: fix_displacement,
        prescribed_displacement, fix_rotation, prescribed_rotation,
        fix_velocity, inlet_velocity, outlet_pressure, no_slip, slip, wall_law,
        fix_temperature, thermal_face, point_load, line_load, surface_load,
        moment_load, pressure_load, surface_heat_flux, volume_heat_source,
        self_weight, initial_state, local_axes_cartesian, local_axes_cylindrical,
        rbe2, rbe3, or generic fix_scalar / assign_scalar / fix_vector /
        assign_vector (which need 'variable'). Pass constrained=[true,false,true]
        for per-component constraints (roller supports). For directional loads,
        pass direction_from_part='normal'|'tangent' to derive the unit vector
        from the SubModelPart geometry in the case mesh. Pass extra_parameters
        for process-specific fields (e.g. ambient_temperature, convection_coefficient,
        master_node_id). For multi-stage files pass 'stage'."""
        if kind not in BC_KINDS:
            return {"error": f"Unknown kind '{kind}'. Available: {sorted(BC_KINDS)}"}
        builder, default_variable, default_list = BC_KINDS[kind]
        variable = variable or default_variable
        if not variable and builder in ("vector", "scalar", "scalar_to_conditions", "direction_to_conditions", "direction"):
            return {"error": f"kind '{kind}' needs 'variable' (e.g. 'DISTANCE')"}
        interval = interval if interval is not None else [0.0, "End"]
        path = Path(parameters_file).expanduser().resolve()

        if direction_from_part is not None:
            if direction_from_part not in ("normal", "tangent"):
                return {"error": "direction_from_part must be 'normal' or 'tangent'"}
            try:
                direction = _direction_from_mesh_part(path, model_part, direction_from_part)
            except (ValueError, OSError) as exc:
                return {"error": str(exc)}

        try:
            if builder == "vector":
                vec = value if isinstance(value, list) else [0.0, 0.0, 0.0]
                default_c = kind in ("fix_displacement", "prescribed_displacement",
                                     "fix_rotation", "prescribed_rotation",
                                     "fix_velocity", "inlet_velocity", "fix_vector")
                c_val = default_c if constrained is None else constrained
                block = _vector_process(model_part, variable, vec, c_val, interval)
            elif builder == "scalar":
                scalar = float(value) if value is not None else 0.0
                default_c = kind in ("fix_temperature", "outlet_pressure", "fix_scalar")
                c_val = default_c if constrained is None else bool(constrained)
                block = _scalar_process(model_part, variable, scalar, c_val, interval)
            elif builder == "scalar_to_conditions":
                scalar = float(value) if value is not None else 0.0
                block = _scalar_to_conditions_process(model_part, variable, scalar, interval)
            elif builder == "direction_to_conditions":
                if modulus is None or direction is None:
                    return {"error": f"kind '{kind}' requires 'modulus' and 'direction' (or direction_from_part)"}
                block = _direction_to_conditions_process(model_part, variable, modulus,
                                                         direction, interval)
            elif builder == "direction":
                block = _direction_process(model_part, variable,
                                           modulus if modulus is not None else 9.81,
                                           direction or [0.0, -1.0, 0.0], interval)
            elif builder == "noslip":
                block = {
                    "python_module": "apply_noslip_process",
                    "kratos_module": "KratosMultiphysics.FluidDynamicsApplication",
                    "process_name": "ApplyNoSlipProcess",
                    "Parameters": {"model_part_name": model_part},
                }
            elif builder == "slip":
                block = {
                    "python_module": "apply_slip_process",
                    "kratos_module": "KratosMultiphysics.FluidDynamicsApplication",
                    "process_name": "ApplySlipProcess",
                    "Parameters": {"model_part_name": model_part},
                }
            elif builder == "wall_law":
                block = {
                    "python_module": "apply_wall_law_process",
                    "kratos_module": "KratosMultiphysics.FluidDynamicsApplication",
                    "process_name": "ApplyWallLawProcess",
                    "Parameters": {"model_part_name": model_part, "wall_model_name": "linear_log"},
                }
            elif builder == "thermal_face":
                block = {
                    "python_module": "apply_thermal_face_process",
                    "kratos_module": "KratosMultiphysics.ConvectionDiffusionApplication",
                    "process_name": "ApplyThermalFaceProcess",
                    "Parameters": {
                        "model_part_name": model_part,
                        "ambient_temperature": float(value) if isinstance(value, (int, float)) else 293.15,
                        "add_ambient_radiation": False,
                        "emissivity": 0.0,
                        "add_ambient_convection": True,
                        "convection_coefficient": 10.0,
                    },
                }
            elif builder == "initial_state":
                block = {
                    "python_module": "set_initial_state_process",
                    "kratos_module": "KratosMultiphysics",
                    "process_name": "SetInitialStateProcess",
                    "Parameters": {
                        "model_part_name": model_part,
                        "imposed_direction": [0, 1, 2],
                        "initial_stress_value": value if isinstance(value, list) else [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                    },
                }
            elif builder == "local_axes_cartesian":
                block = {
                    "python_module": "set_cartesian_local_axes_process",
                    "kratos_module": "KratosMultiphysics.StructuralMechanicsApplication",
                    "process_name": "SetCartesianLocalAxesProcess",
                    "Parameters": {
                        "model_part_name": model_part,
                        "cartesian_local_axis": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
                    },
                }
            elif builder == "local_axes_cylindrical":
                block = {
                    "python_module": "set_cylindrical_local_axes_process",
                    "kratos_module": "KratosMultiphysics.StructuralMechanicsApplication",
                    "process_name": "SetCylindricalLocalAxesProcess",
                    "Parameters": {
                        "model_part_name": model_part,
                        "cylindrical_axis": [0.0, 0.0, 1.0],
                        "cylindrical_origin": [0.0, 0.0, 0.0],
                    },
                }
            elif builder in ("rbe2", "rbe3"):
                mod = "RBE2_process" if builder == "rbe2" else "RBE3_process"
                cls = "RBE2Process" if builder == "rbe2" else "RBE3Process"
                block = {
                    "python_module": mod,
                    "kratos_module": "KratosMultiphysics.StructuralMechanicsApplication",
                    "process_name": cls,
                    "Parameters": {"model_part_name": model_part},
                }
            else:
                return {"error": f"Unsupported builder '{builder}'"}
        except ValueError as exc:
            return {"error": str(exc)}

        if extra_parameters:
            block.setdefault("Parameters", {}).update(extra_parameters)

        _merge_process_defaults(block)
        try:
            params = project_edit.load_json(path)
            processes = project_edit.scope(params, stage).setdefault("processes", {})
        except ValueError as exc:
            return {"error": str(exc)}
        list_name = process_list or default_list
        processes.setdefault(list_name, []).append(block)
        project_edit.save_json(path, params)
        return {"written_to": str(path), "process_list": list_name, "added": block}

    @mcp.tool()
    def add_output_process(
        parameters_file: str,
        format: str = "vtk",
        variables: list[str] | None = None,
        model_part: str | None = None,
        output_path: str | None = None,
        output_file: str | None = None,
        position: list[float] | None = None,
        end_position: list[float] | None = None,
        sampling_points: int = 20,
        positions: list[list[float]] | None = None,
        output_control_type: str = "step",
        output_interval: float | int = 1,
        file_format: str | None = None,
        element_variables: list[str] | None = None,
        gauss_point_variables: list[str] | None = None,
        extrapolated_gauss_variables: list[str] | None = None,
        stage: str | None = None,
    ) -> dict[str, Any]:
        """Add an output process to a ProjectParameters.json.
        Supported formats:
        - 'vtk': VtkOutputProcess (output_processes.vtk_output, ascii/binary)
        - 'vtu': VtuOutputProcess (output_processes.vtu_output, ascii/binary/raw/compressed_raw)
        - 'ensight': EnSightOutputProcess (Kratos 10.4.4+ PR #13787, EnSight Gold/6/5)
        - 'gid': GiDOutputProcess (output_processes.gid_output, GiD_PostBinary/GiD_PostAscii)
        - 'json': JsonOutputProcess (time series of variables to JSON)
        - 'point': PointOutputProcess (probe variables at 'position' [x,y,z])
        - 'line': LineOutputProcess (sample along 'position'..'end_position' with 'sampling_points')
        - 'multiple_points': MultiplePointsOutputProcess (probe at 'positions' list)
        - 'csv_points': CsvPointsOutputProcess (write CSV at 'positions' list)
        Supports stage=... for multi-stage (orchestrator) files."""
        path = Path(parameters_file).expanduser().resolve()
        try:
            params = project_edit.load_json(path)
            scoped = project_edit.scope(params, stage)
        except (ValueError, OSError) as exc:
            return {"error": str(exc)}
        root_mp = scoped.get("solver_settings", {}).get("model_part_name", "Structure")
        model_part = model_part or root_mp
        variables = variables or ["DISPLACEMENT"]
        elem_vars = element_variables or []
        gp_vars = gauss_point_variables or []
        extrap_vars = extrapolated_gauss_variables or []

        if format == "vtk":
            block = {
                "python_module": "vtk_output_process",
                "kratos_module": "KratosMultiphysics",
                "process_name": "VtkOutputProcess",
                "Parameters": {
                    "model_part_name": model_part,
                    "output_control_type": output_control_type,
                    "output_interval": output_interval,
                    "file_format": file_format or "ascii",
                    "output_precision": 7,
                    "output_path": output_path or "vtk_output",
                    "save_output_files_in_folder": True,
                    "nodal_solution_step_data_variables": variables,
                    "element_data_value_variables": elem_vars,
                    "gauss_point_variables_in_elements": gp_vars,
                    "gauss_point_variables_extrapolated_to_nodes": extrap_vars,
                },
            }
            target = scoped.setdefault("output_processes", {}).setdefault("vtk_output", [])
        elif format == "vtu":
            fmt = file_format or "ascii"
            if fmt not in ("ascii", "binary", "raw", "compressed_raw"):
                return {"error": f"Invalid VTU file_format '{fmt}'. Use ascii, binary, raw or compressed_raw."}
            block = {
                "python_module": "vtu_output_process",
                "kratos_module": "KratosMultiphysics",
                "process_name": "VtuOutputProcess",
                "Parameters": {
                    "model_part_name": model_part,
                    "file_format": fmt,
                    "echo_level": 0,
                    "output_precision": 7,
                    "output_control_type": output_control_type,
                    "output_interval": float(output_interval),
                    "output_sub_model_parts": False,
                    "output_path": output_path or "vtu_output",
                    "save_output_files_in_folder": True,
                    "write_deformed_configuration": False,
                    "write_ids": False,
                    "nodal_solution_step_data_variables": variables,
                    "nodal_data_value_variables": [],
                    "element_data_value_variables": elem_vars,
                    "condition_data_value_variables": [],
                },
            }
            target = scoped.setdefault("output_processes", {}).setdefault("vtu_output", [])
        elif format == "ensight":
            fmt = file_format or "ascii"
            if fmt not in ("ascii", "binary"):
                return {"error": f"Invalid EnSight file_format '{fmt}'. Use ascii or binary."}
            block = {
                "python_module": "ensight_output_process",
                "kratos_module": "KratosMultiphysics",
                "process_name": "EnSightOutputProcess",
                "Parameters": {
                    "model_part_name": model_part,
                    "ensight_file_format": "gold",
                    "file_format": fmt,
                    "output_precision": 6,
                    "output_control_type": output_control_type,
                    "output_interval": float(output_interval),
                    "output_sub_model_parts": False,
                    "output_path": output_path or "EnSight_Output",
                    "save_output_files_in_folder": True,
                    "evolving_geometry": True,
                    "use_local_ids": False,
                    "nodal_solution_step_data_variables": variables,
                    "element_data_value_variables": elem_vars,
                    "gauss_point_variables_in_elements": gp_vars,
                    "gauss_point_variables_extrapolated_to_nodes": extrap_vars,
                },
            }
            target = scoped.setdefault("output_processes", {}).setdefault("ensight_output", [])
        elif format == "gid":
            gid_mode = file_format or "GiD_PostBinary"
            if gid_mode not in ("GiD_PostBinary", "GiD_PostAscii", "GiD_PostAsciiZipped"):
                return {"error": f"Invalid GiD file_format '{gid_mode}'. Use GiD_PostBinary, GiD_PostAscii or GiD_PostAsciiZipped."}
            block = {
                "python_module": "gid_output_process",
                "kratos_module": "KratosMultiphysics",
                "process_name": "GiDOutputProcess",
                "Parameters": {
                    "model_part_name": model_part,
                    "output_name": output_file or "gid_output",
                    "postprocess_parameters": {
                        "result_file_configuration": {
                            "gidpost_flags": {
                                "GiDPostMode": gid_mode,
                                "WriteDeformedMeshFlag": "WriteDeformed",
                                "WriteConditionsFlag": "WriteConditions",
                                "MultiFileFlag": "SingleFile",
                            },
                            "file_label": output_control_type,
                            "output_control_type": output_control_type,
                            "output_interval": output_interval,
                            "body_output": True,
                            "node_output": False,
                            "skin_output": False,
                            "plane_output": [],
                            "nodal_results": variables,
                            "gauss_point_results": gp_vars,
                        },
                        "point_data_configuration": [],
                    },
                },
            }
            target = scoped.setdefault("output_processes", {}).setdefault("gid_output", [])
        elif format == "json":
            block = {
                "python_module": "json_output_process",
                "kratos_module": "KratosMultiphysics",
                "process_name": "JsonOutputProcess",
                "Parameters": {
                    "model_part_name": model_part,
                    "output_variables": variables,
                    "output_file_name": output_file or "results.json",
                    "time_frequency": 0.0,
                },
            }
            target = scoped.setdefault("processes", {}).setdefault("list_other_processes", [])
        elif format == "point":
            if position is None:
                return {"error": "format 'point' requires 'position' [x, y, z]"}
            block = {
                "python_module": "point_output_process",
                "kratos_module": "KratosMultiphysics",
                "process_name": "PointOutputProcess",
                "Parameters": {
                    "model_part_name": model_part,
                    "position": position,
                    "output_variables": variables,
                    "output_file_settings": {
                        "file_name": output_file or "point_output.dat",
                    },
                },
            }
            target = scoped.setdefault("processes", {}).setdefault("list_other_processes", [])
        elif format == "line":
            if position is None or end_position is None:
                return {"error": "format 'line' requires 'position' [x, y, z] and 'end_position' [x, y, z]"}
            block = {
                "python_module": "line_output_process",
                "kratos_module": "KratosMultiphysics",
                "process_name": "LineOutputProcess",
                "Parameters": {
                    "model_part_name": model_part,
                    "start_point": position,
                    "end_point": end_position,
                    "sampling_points": int(sampling_points),
                    "output_variables": variables,
                    "output_file_settings": {
                        "file_name": output_file or "line_output.dat",
                    },
                },
            }
            target = scoped.setdefault("processes", {}).setdefault("list_other_processes", [])
        elif format in ("multiple_points", "csv_points"):
            if not positions:
                return {"error": f"format '{format}' requires non-empty 'positions' list of [x, y, z] points"}
            mod = "multiple_points_output_process" if format == "multiple_points" else "csv_points_output_process"
            cls = "MultiplePointsOutputProcess" if format == "multiple_points" else "CsvPointsOutputProcess"
            block = {
                "python_module": mod,
                "kratos_module": "KratosMultiphysics",
                "process_name": cls,
                "Parameters": {
                    "model_part_name": model_part,
                    "positions": positions,
                    "output_variables": variables,
                    "output_file_settings": {
                        "file_name": output_file or (f"{format}.csv" if format == "csv_points" else f"{format}.dat"),
                    },
                },
            }
            target = scoped.setdefault("processes", {}).setdefault("list_other_processes", [])
        else:
            return {"error": f"Unknown format '{format}'. Use vtk, vtu, ensight, gid, json, point, line, multiple_points or csv_points."}

        _merge_process_defaults(block)
        target.append(block)
        project_edit.save_json(path, params)
        return {"written_to": str(path), "added": block}

    @mcp.tool()
    def add_remeshing_process(
        parameters_file: str,
        strategy: str = "hessian",
        variable: str | None = None,
        model_part: str | None = None,
        min_size: float | None = None,
        max_size: float | None = None,
        freeze_sub_model_parts: list[str] | None = None,
    ) -> dict[str, Any]:
        """Add an MMG remeshing process (MeshingApplication's mmg_process) to a
        ProjectParameters.json so the mesh is adapted while the case runs.
        strategy 'hessian' adapts to the second derivatives of the nodal scalar
        solution variable 'variable' (e.g. TEMPERATURE); 'levelset' refines around
        the zero of the signed-distance variable 'variable' (its GRADIENT variable
        must exist in the model part, e.g. via the solver's
        auxiliary_variables_list). Without min_size/max_size the sizes are derived
        from the current mesh. The mesh is remeshed ONCE at setup, before the solver
        initializes (initial_remeshing); the field driving the metric must already
        be on the nodes then (an mdpa NodalData block): processes that assign
        values run later. Remeshing inside the solution loop crashes standard Kratos
        solvers and is not offered. Remeshing renumbers nodes and elements, so such
        cases are refused by studies, checkpoints/resume, MPI launch and interactive
        sessions. Use mesh_remesh to refine an .mdpa offline instead - same result,
        inspectable mesh."""
        path = Path(parameters_file).expanduser().resolve()
        if not path.is_file():
            return {"error": f"{path} does not exist"}
        params = json.loads(path.read_text())
        if cosim.is_cosim(params) or fsi.is_fsi(params) or "stages" in params:
            return {"error": "add_remeshing_process supports single-stage, single-solver "
                             "cases (not CoSimulation, FSI or multi-stage)"}
        root = params.get("solver_settings", {}).get("model_part_name")
        model_part = model_part or root
        try:
            block = remesh.process_block(
                model_part or "", strategy=strategy, variable=variable, min_size=min_size,
                max_size=max_size, initial_remeshing=True,
                freeze_sub_model_parts=freeze_sub_model_parts)
        except ValueError as exc:
            return {"error": str(exc)}
        processes = params.setdefault("processes", {})
        processes.setdefault("list_other_processes", []).append(block)
        issues, warnings = remesh.validate({"processes": {"x": [block]}}, root, None)
        path.write_text(json.dumps(params, indent=4))
        return {"written_to": str(path), "process_list": "list_other_processes",
                "added": block, "warnings": warnings + issues,
                "required_applications": list(remesh.REQUIRED_APPLICATIONS),
                "next_steps": [f"Validate with validate_case('{path.parent}') (deep checks MMG "
                               "availability)", "Remeshed runs are single-job only: no studies, "
                               "checkpoints, MPI or sessions"]}

    @mcp.tool()
    async def validate_project_parameters(
        parameters_file: str, deep: bool = True
    ) -> dict[str, Any]:
        """Validate a ProjectParameters.json: JSON syntax, required keys,
        referenced files (mesh, materials) exist, model part names match the
        mesh submodelparts, and (deep=true, needs Kratos) the solver_settings
        against the solver's GetDefaultParameters()."""
        pfile = Path(parameters_file).expanduser().resolve()
        return await anyio.to_thread.run_sync(
            lambda: validate_case_files(pfile.parent, pfile.name, deep=deep))

    @mcp.tool()
    def create_optimization_project(
        directory: str,
        primal_parameters_file: str = "ProjectParameters.json",
        model_part_name: str = "Structure",
        evaluated_model_part: str = "Structure.domain",
        objective_response: str = "linear_strain_energy",
        objective_type: str = "minimization",
        constraint_response: str | None = "mass",
        constraint_type: str = "<=",
        constraint_reference_value: float | None = None,
        algorithm: str = "algorithm_steepest_descent",
        control_type: str = "material_properties_control",
        control_variable: str = "YOUNG_MODULUS",
        max_iterations: int = 20,
        step_size: float = 0.05,
    ) -> dict[str, Any]:
        """Scaffold an OptimizationApplication parameters file
        (optimization_parameters.json) wrapping an existing structural primal
        case. Validates against Kratos 10.4.4's supported structural responses
        (linear_strain_energy, mass, stress, partition_interface_stress,
        eigenfrequency, etc.)."""
        try:
            opt_params = optimization.build_optimization_parameters(
                primal_parameters_file=primal_parameters_file,
                model_part_name=model_part_name,
                evaluated_model_part=evaluated_model_part,
                objective_response=objective_response,
                objective_type=objective_type,
                constraint_response=constraint_response,
                constraint_type=constraint_type,
                constraint_reference_value=constraint_reference_value,
                algorithm=algorithm,
                control_type=control_type,
                control_variable=control_variable,
                max_iterations=max_iterations,
                step_size=step_size,
            )
        except ValueError as exc:
            return {"error": str(exc)}
        check = optimization.validate_optimization_parameters(opt_params)
        case = Path(directory).expanduser().resolve()
        case.mkdir(parents=True, exist_ok=True)
        out_path = case / "optimization_parameters.json"
        out_path.write_text(json.dumps(opt_params, indent=4) + "\n")
        return {
            "written_to": str(out_path),
            "required_applications": list(optimization.REQUIRED_APPLICATIONS),
            "validation": check,
            "parameters": opt_params,
        }

    @mcp.tool()
    def create_rom_project(
        directory: str,
        project_parameters_file: str = "ProjectParameters.json",
        parameter_axes: dict[str, list[float] | dict[str, float]] | None = None,
        sampling_method: str = "latin_hypercube",
        num_train_samples: int = 8,
        num_validation_samples: int = 2,
        stages: list[str] | None = None,
        svd_truncation_tolerance: float = 1e-6,
        nodal_unknowns: list[str] | None = None,
        number_of_rom_dofs: int | None = None,
        seed: int = 42,
    ) -> dict[str, Any]:
        """Scaffold a RomApplication configuration (RomParameters.json) with
        stratified Latin-Hypercube or grid parameter samples for training and
        held-out validation of reduced-order / hyper-reduced-order models."""
        try:
            train = (
                rom.sample_parameters(parameter_axes, method=sampling_method,
                                      num_samples=num_train_samples, seed=seed)
                if parameter_axes else []
            )
            val = (
                rom.sample_parameters(parameter_axes, method=sampling_method,
                                      num_samples=num_validation_samples, seed=seed + 1)
                if parameter_axes and num_validation_samples > 0 else []
            )
            rom_params = rom.build_rom_parameters(
                project_parameters_file=project_parameters_file,
                train_samples=train,
                validation_samples=val,
                stages=stages,
                svd_truncation_tolerance=svd_truncation_tolerance,
                nodal_unknowns=nodal_unknowns,
                number_of_rom_dofs=number_of_rom_dofs,
            )
        except ValueError as exc:
            return {"error": str(exc)}
        check = rom.validate_rom_parameters(rom_params)
        case = Path(directory).expanduser().resolve()
        case.mkdir(parents=True, exist_ok=True)
        out_path = case / "RomParameters.json"
        out_path.write_text(json.dumps(rom_params, indent=4) + "\n")
        return {
            "written_to": str(out_path),
            "required_applications": list(rom.REQUIRED_APPLICATIONS),
            "num_train_samples": len(train),
            "num_validation_samples": len(val),
            "validation": check,
            "parameters": rom_params,
        }
