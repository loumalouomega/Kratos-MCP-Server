"""Pure-Python scaffolding and static validation for Kratos OptimizationApplication.

Grounded in Kratos 10.4.4's OptimizationApplication (``OptimizationAnalysis``
and ``ResponsesController``). Note that Kratos 10.4.4 provides structural and
geometric responses (``linear_strain_energy``, ``mass``, ``stress``,
``partition_interface_stress``, ``geom_mass``, etc.) and does NOT expose a
ConvectionDiffusion thermal primal ``BaseResponseFunction``; thermal response
requests are rejected explicitly with that upstream diagnostic.
"""

from __future__ import annotations

from typing import Any

REQUIRED_APPLICATIONS: tuple[str, ...] = (
    "OptimizationApplication",
    "StructuralMechanicsApplication",
    "LinearSolversApplication",
)

SUPPORTED_RESPONSES: frozenset[str] = frozenset({
    "linear_strain_energy",
    "mass",
    "stress",
    "partition_interface_stress",
    "eigenfrequency",
    "max_overhang_angle",
    "min_thickness",
    "max_thickness",
})

SUPPORTED_ALGORITHMS: frozenset[str] = frozenset({
    "algorithm_steepest_descent",
    "algorithm_penalized_projection",
    "algorithm_gradient_projection",
    "algorithm_oc",
    "algorithm_mma",
    "algorithm_relaxed_gradient_projection",
})

SUPPORTED_CONTROLS: frozenset[str] = frozenset({
    "material_properties_control",
    "shape_control",
    "thickness_control",
    "master_control",
})


def build_optimization_parameters(
    primal_parameters_file: str,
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
    """Build an OptimizationAnalysis parameters dict validated against Kratos 10.4.4 conventions."""
    if objective_response not in SUPPORTED_RESPONSES:
        hint = (
            " (Kratos 10.4.4 OptimizationApplication does not ship a ConvectionDiffusion thermal primal BaseResponseFunction)"
            if "temp" in objective_response.lower() or "thermal" in objective_response.lower()
            else ""
        )
        raise ValueError(
            f"Unsupported objective_response '{objective_response}'{hint}. "
            f"Supported: {sorted(SUPPORTED_RESPONSES)}"
        )
    if constraint_response is not None and constraint_response not in SUPPORTED_RESPONSES:
        raise ValueError(
            f"Unsupported constraint_response '{constraint_response}'. "
            f"Supported: {sorted(SUPPORTED_RESPONSES)}"
        )
    if algorithm not in SUPPORTED_ALGORITHMS:
        raise ValueError(f"Unsupported algorithm '{algorithm}'. Supported: {sorted(SUPPORTED_ALGORITHMS)}")
    if control_type not in SUPPORTED_CONTROLS:
        raise ValueError(f"Unsupported control_type '{control_type}'. Supported: {sorted(SUPPORTED_CONTROLS)}")
    if max_iterations < 1:
        raise ValueError("max_iterations must be >= 1")

    responses: list[dict[str, Any]] = [
        {
            "name": objective_response,
            "type": objective_response,
            "settings": {
                "evaluated_model_part_names": [evaluated_model_part],
                "execution_policy": "primal_analysis",
            },
        }
    ]
    constraints_cfg: list[dict[str, Any]] = []
    if constraint_response is not None:
        if constraint_response != objective_response:
            responses.append({
                "name": constraint_response,
                "type": constraint_response,
                "settings": {
                    "evaluated_model_part_names": [evaluated_model_part],
                },
            })
        c_entry: dict[str, Any] = {
            "response_name": constraint_response,
            "type": constraint_type,
        }
        if constraint_reference_value is not None:
            c_entry["scaled_ref_value"] = float(constraint_reference_value)
        constraints_cfg.append(c_entry)

    return {
        "model_parts": [
            {
                "name": model_part_name,
                "type": "kratos_model_part",
                "settings": {},
            }
        ],
        "analyses": [
            {
                "name": "primal_analysis",
                "type": "kratos_analysis_execution_policy",
                "settings": {
                    "analysis_module": "KratosMultiphysics.StructuralMechanicsApplication.structural_mechanics_analysis",
                    "analysis_type": "StructuralMechanicsAnalysis",
                    "analysis_settings": {
                        "parameters_file": primal_parameters_file,
                    },
                },
            }
        ],
        "responses": responses,
        "controls": [
            {
                "name": "design_control",
                "type": control_type,
                "settings": {
                    "controlled_model_part_names": [evaluated_model_part],
                    "control_variable_name": control_variable,
                },
            }
        ],
        "algorithm_settings": {
            "name": algorithm,
            "type": algorithm,
            "settings": {
                "max_iter": int(max_iterations),
                "step_size": float(step_size),
                "objective": {
                    "response_name": objective_response,
                    "type": objective_type,
                },
                "constraints": constraints_cfg,
                "controls": ["design_control"],
            },
        },
        "analysis_stage": "KratosMultiphysics.OptimizationApplication.optimization_analysis",
    }


def validate_optimization_parameters(params: dict[str, Any]) -> dict[str, Any]:
    """Static validation of an OptimizationApplication parameters dict."""
    issues: list[str] = []
    for key in ("analyses", "responses", "controls", "algorithm_settings"):
        if key not in params:
            issues.append(f"Missing required top-level key '{key}'")
    resp_names = {r.get("name") for r in params.get("responses", []) if isinstance(r, dict)}
    algo_settings = params.get("algorithm_settings", {}).get("settings", {})
    obj = algo_settings.get("objective", {})
    if obj.get("response_name") and obj["response_name"] not in resp_names:
        issues.append(f"Objective response '{obj['response_name']}' is not defined in 'responses'")
    for c in algo_settings.get("constraints", []):
        if c.get("response_name") and c["response_name"] not in resp_names:
            issues.append(f"Constraint response '{c['response_name']}' is not defined in 'responses'")
    return {"valid": not issues, "issues": issues}
