{
    "properties": [
        {
            "model_part_name": "MPM_Material.domain",
            "properties_id": 1,
            "Material": {
                "constitutive_law": {
                    "name": "{{constitutive_law}}"
                },
                "Variables": {
                    "YOUNG_MODULUS": "{{young_modulus}}",
                    "POISSON_RATIO": "{{poisson_ratio}}",
                    "DENSITY": "{{density}}",
                    "THICKNESS": 1.0
                },
                "Tables": {}
            }
        }
    ]
}
