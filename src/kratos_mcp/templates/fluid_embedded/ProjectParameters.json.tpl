{
    "problem_data": {
        "problem_name": "{{problem_name}}",
        "parallel_type": "OpenMP",
        "echo_level": 1,
        "start_time": 0.0,
        "end_time": "{{end_time}}"
    },
    "solver_settings": {
        "solver_type": "Embedded",
        "model_part_name": "FluidModelPart",
        "domain_size": "{{domain_size}}",
        "echo_level": 0,
        "model_import_settings": {
            "input_type": "mdpa",
            "input_filename": "{{mdpa_basename}}"
        },
        "material_import_settings": {
            "materials_filename": "{{materials_filename}}"
        },
        "volume_model_part_name": "{{volume_part}}",
        "skin_parts": "{{skin_parts}}",
        "no_skin_parts": [],
        "time_stepping": {
            "automatic_time_step": false,
            "time_step": "{{time_step}}"
        },
        "formulation": {
            "element_type": "embedded_navier_stokes",
            "is_slip": false
        },
        "linear_solver_settings": {
            "solver_type": "LinearSolversApplication.sparse_lu"
        }
    },
    "processes": {
        "initial_conditions_process_list": [],
        "boundary_conditions_process_list": [
            {
                "python_module": "apply_inlet_process",
                "kratos_module": "KratosMultiphysics.FluidDynamicsApplication",
                "process_name": "ApplyInletProcess",
                "Parameters": {
                    "model_part_name": "{{inlet_model_part}}",
                    "variable_name": "VELOCITY",
                    "modulus": 1.0,
                    "direction": "{{inlet_velocity}}",
                    "interval": [
                        0.0,
                        "End"
                    ]
                }
            },
            {
                "python_module": "apply_outlet_process",
                "kratos_module": "KratosMultiphysics.FluidDynamicsApplication",
                "process_name": "ApplyOutletProcess",
                "Parameters": {
                    "model_part_name": "{{outlet_model_part}}",
                    "variable_name": "PRESSURE",
                    "constrained": true,
                    "value": 0.0,
                    "hydrostatic_outlet": false
                }
            }
        ],
        "gravity": [],
        "auxiliar_process_list": []
    },
    "output_processes": {
        "vtk_output": [
            {
                "python_module": "vtk_output_process",
                "kratos_module": "KratosMultiphysics",
                "process_name": "VtkOutputProcess",
                "Parameters": {
                    "model_part_name": "FluidModelPart",
                    "output_control_type": "step",
                    "output_interval": 1,
                    "file_format": "ascii",
                    "output_precision": 7,
                    "output_sub_model_parts": false,
                    "output_path": "{{output_path}}",
                    "save_output_files_in_folder": true,
                    "nodal_solution_step_data_variables": "{{nodal_results}}",
                    "nodal_data_value_variables": [],
                    "element_data_value_variables": [],
                    "condition_data_value_variables": []
                }
            }
        ]
    },
    "analysis_stage": "KratosMultiphysics.FluidDynamicsApplication.fluid_dynamics_analysis"
}
