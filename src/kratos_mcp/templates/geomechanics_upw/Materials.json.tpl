{
    "properties": [
        {
            "model_part_name": "{{material_model_part}}",
            "properties_id": 1,
            "Material": {
                "constitutive_law": {
                    "name": "LinearElasticPlaneStrain2DLaw"
                },
                "Variables": {
                    "YOUNG_MODULUS": "{{young_modulus}}",
                    "POISSON_RATIO": "{{poisson_ratio}}",
                    "DENSITY_SOLID": "{{density_solid}}",
                    "DENSITY_WATER": "{{density_water}}",
                    "POROSITY": "{{porosity}}",
                    "PERMEABILITY_XX": "{{permeability}}",
                    "PERMEABILITY_YY": "{{permeability}}",
                    "DYNAMIC_VISCOSITY": 0.001
                },
                "Tables": {}
            }
        }
    ]
}
