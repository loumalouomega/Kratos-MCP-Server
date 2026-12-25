{
    "problem_data": {
        "problem_name": "{{problem_name}}",
        "parallel_type": "OpenMP",
        "echo_level": 1,
        "start_time": 0.0,
        "end_time": "{{end_time}}"
    },
    "solver_settings": {
        "solver_type": "TwoFluids",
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
        "linear_solver_settings": {
            "solver_type": "LinearSolversApplication.sparse_lu"
        }
    },
    "processes": {
        "initial_conditions_process_list": [],
        "boundary_conditions_process_list": [],
        "gravity": [
            {
                "python_module": "assign_vector_by_direction_process",
                "kratos_module": "KratosMultiphysics",
                "process_name": "AssignVectorByDirectionProcess",
                "Parameters": {
                    "model_part_name": "FluidModelPart.{{volume_part}}",
                    "variable_name": "BODY_FORCE",
                    "modulus": 9.81,
                    "direction": [
                        0.0,
                        -1.0,
                        0.0
                    ]
                }
            }
        ],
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
