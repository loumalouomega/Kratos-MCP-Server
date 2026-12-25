{
    "properties": [
        {
            "model_part_name": "{{material_model_part}}",
            "properties_id": 1,
            "Material": {
                "constitutive_law": {
                    "name": "{{constitutive_law}}"
                },
                "Variables": {
                    "YOUNG_MODULUS": "{{young_modulus}}",
                    "POISSON_RATIO": "{{poisson_ratio}}",
                    "DENSITY": "{{density}}",
                    "THICKNESS": "{{thickness}}"
                },
                "Tables": {}
            }
        }
    ]
}
