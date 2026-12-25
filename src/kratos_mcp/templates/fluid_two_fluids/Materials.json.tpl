{
    "properties": [
        {
            "model_part_name": "{{material_model_part}}",
            "properties_id": 1,
            "Material": {
                "constitutive_law": {
                    "name": "NewtonianTwoFluid2DLaw"
                },
                "Variables": {
                    "DENSITY": "{{density_liquid}}",
                    "DYNAMIC_VISCOSITY": "{{viscosity_liquid}}",
                    "DENSITY_AIR": "{{density_air}}",
                    "DYNAMIC_VISCOSITY_AIR": "{{viscosity_air}}"
                },
                "Tables": {}
            }
        }
    ]
}
