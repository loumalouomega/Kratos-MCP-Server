{
    "problem_data": {
        "problem_name": "{{problem_name}}",
        "parallel_type": "OpenMP",
        "echo_level": 1,
        "start_time": 0.0,
        "end_time": "{{end_time}}"
    },
    "solver_settings": {
        "solver_type": "stabilized_shallow_water",
        "model_part_name": "model_part",
        "domain_size": "{{domain_size}}",
        "echo_level": 0,
        "gravity": "{{gravity}}",
        "model_import_settings": {
            "input_type": "mdpa",
            "input_filename": "{{mdpa_basename}}"
        },
        "material_import_settings": {
            "materials_filename": "{{materials_filename}}"
        },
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
        "topography_process_list": []
    },
    "output_processes": {
        "vtk_output": [
            {
                "python_module": "vtk_output_process",
                "kratos_module": "KratosMultiphysics",
                "process_name": "VtkOutputProcess",
                "Parameters": {
                    "model_part_name": "model_part",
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
    "analysis_stage": "KratosMultiphysics.ShallowWaterApplication.shallow_water_analysis"
}
