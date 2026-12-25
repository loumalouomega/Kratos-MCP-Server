{
    "properties": [
        {
            "model_part_name": "{{material_model_part}}",
            "properties_id": 1,
            "Material": {
                "constitutive_law": {
                    "name": "SmallStrainLinearThermoElasticPlaneStrain2DLaw"
                },
                "Variables": {
                    "YOUNG_MODULUS": "{{young_modulus}}",
                    "POISSON_RATIO": "{{poisson_ratio}}",
                    "DENSITY": "{{density}}",
                    "CONDUCTIVITY": "{{conductivity}}",
                    "SPECIFIC_HEAT": "{{specific_heat}}",
                    "THERMAL_EXPANSION_COEFFICIENT": "{{thermal_expansion}}",
                    "REFERENCE_TEMPERATURE": "{{reference_temperature}}"
                },
                "Tables": {}
            }
        }
    ]
}
