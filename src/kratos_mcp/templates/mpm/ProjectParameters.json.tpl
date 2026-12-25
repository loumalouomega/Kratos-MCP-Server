{
    "problem_data": {
        "problem_name": "{{problem_name}}",
        "parallel_type": "OpenMP",
        "echo_level": 1,
        "start_time": 0.0,
        "end_time": "{{end_time}}"
    },
    "solver_settings": {
        "solver_type": "mpm",
        "model_part_name": "MPM_Material",
        "grid_model_part_name": "MPM_Grid",
        "domain_size": "{{domain_size}}",
        "model_import_settings": {
            "input_type": "mdpa",
            "input_filename": "{{mdpa_basename}}"
        },
        "grid_model_import_settings": {
            "input_type": "mdpa",
            "input_filename": "{{grid_mdpa_basename}}"
        },
        "material_import_settings": {
            "materials_filename": "{{materials_filename}}"
        },
        "auxiliary_variables_list": [
            "NORMAL",
            "NODAL_AREA"
        ],
        "material_points_per_condition": 1,
        "time_stepping": {
            "time_step": "{{time_step}}"
        },
        "linear_solver_settings": {
            "solver_type": "LinearSolversApplication.sparse_lu"
        }
    },
    "processes": {
        "constraints_process_list": [],
        "loads_process_list": [],
        "list_other_processes": []
    },
    "output_processes": {
        "vtk_output": [
            {
                "python_module": "mpm_vtk_output_process",
                "kratos_module": "KratosMultiphysics.MPMApplication",
                "process_name": "MpmVtkOutputProcess",
                "Parameters": {
                    "model_part_name": "MPM_Material",
                    "output_control_type": "step",
                    "output_interval": 1,
                    "file_format": "ascii",
                    "output_path": "{{output_path}}",
                    "save_output_files_in_folder": true,
                    "nodal_solution_step_data_variables": "{{nodal_results}}"
                }
            }
        ]
    },
    "analysis_stage": "KratosMultiphysics.MPMApplication.mpm_analysis"
}
