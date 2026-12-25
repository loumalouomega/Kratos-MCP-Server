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
                    "CROSS_AREA": "{{cross_area}}",
                    "I22": "{{i22}}",
                    "I33": "{{i33}}",
                    "TORSIONAL_INERTIA": "{{torsional_inertia}}"
                },
                "Tables": {}
            }
        }
    ]
}
