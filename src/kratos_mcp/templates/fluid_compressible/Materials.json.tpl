{
    "properties": [
        {
            "model_part_name": "{{material_model_part}}",
            "properties_id": 1,
            "Material": {
                "constitutive_law": {
                    "name": "Newtonian2DLaw"
                },
                "Variables": {
                    "DENSITY": "{{density}}",
                    "DYNAMIC_VISCOSITY": "{{dynamic_viscosity}}",
                    "CONDUCTIVITY": "{{conductivity}}",
                    "SPECIFIC_HEAT": "{{specific_heat}}",
                    "HEAT_CAPACITY_RATIO": "{{heat_capacity_ratio}}"
                },
                "Tables": {}
            }
        }
    ]
}
