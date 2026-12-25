{
    "properties": [
        {
            "model_part_name": "SpheresPart.domain",
            "properties_id": 1,
            "Material": {
                "constitutive_law": {
                    "name": "DEM_D_Linear_viscous_Coulomb"
                },
                "Variables": {
                    "PARTICLE_DENSITY": "{{particle_density}}",
                    "YOUNG_MODULUS": "{{young_modulus}}",
                    "POISSON_RATIO": "{{poisson_ratio}}",
                    "STATIC_FRICTION": 0.5,
                    "DYNAMIC_FRICTION": 0.5,
                    "COEFFICIENT_OF_RESTITUTION": 0.5
                },
                "Tables": {}
            }
        }
    ]
}
