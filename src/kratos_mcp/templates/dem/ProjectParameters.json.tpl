{
    "problem_data": {
        "problem_name": "{{problem_name}}",
        "parallel_type": "OpenMP",
        "echo_level": 1,
        "start_time": 0.0,
        "end_time": "{{end_time}}"
    },
    "solver_settings": {
        "solver_type": "DEM",
        "model_part_name": "SpheresPart",
        "domain_size": "{{domain_size}}",
        "model_import_settings": {
            "input_type": "mdpa",
            "input_filename": "{{mdpa_basename}}"
        },
        "material_import_settings": {
            "materials_filename": "{{materials_filename}}"
        },
        "MaxTimeStep": "{{time_step}}",
        "FinalTime": "{{end_time}}",
        "GravityX": 0.0,
        "GravityY": 0.0,
        "GravityZ": "{{gravity_z}}",
        "Dimension": "{{domain_size}}"
    },
    "analysis_stage": "KratosMultiphysics.DEMApplication.DEM_analysis_stage"
}
