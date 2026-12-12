"""Exact constants from PHYSICS_SPEC §1 / §4 plus implicit primary-body orbits recovered by
least-squares fitting the server's own /v1/catalog state vectors (see tests/test_ephemeris.py)."""

AU_KM = 149_597_870.7
C_KMS = 299_792.458
G0 = 9.80665
SIM_HOURS_PER_TICK = 8.64
SEC_PER_TICK = 31_104.0
EARTH_ROT_DEG_PER_TICK = 129.6

MU = {  # km^3/s^2
    "sun": 1.32712440018e11,
    "earth": 398_600.4418,
    "moon": 4_904.8695,
    "mars": 42_828.37,
    "jupiter": 126_686_534.0,
    "venus": 324_859.0,      # not given by spec; standard value
    "mercury": 22_032.0,     # not given by spec; standard value
}

# body: (g0 m/s^2, R km, atm_top km, parking_alt km, min_safe_peri km)
BODIES = {
    "earth": (9.80665, 6371.0, 110.0, 220.0, 145.0),
    "moon": (1.625, 1737.4, 0.0, 100.0, 45.0),
    "mars": (3.721, 3389.5, 115.0, 250.0, 150.0),
    "venus": (8.870, 6051.8, 180.0, 300.0, 215.0),
    "mercury": (3.700, 2439.7, 0.0, 150.0, 67.5),
    "belt_ceres": (0.284, 469.7, 0.0, 50.0, 22.5),
    "belt_psyche": (0.124, 111.0, 0.0, 25.0, 11.25),
    "jupiter_io": (1.796, 1821.6, 0.0, 100.0, 45.0),
    "jupiter_europa": (1.315, 1560.8, 0.0, 100.0, 45.0),
    "jupiter_ganymede": (1.428, 2634.1, 0.0, 120.0, 54.0),
    "jupiter_callisto": (1.235, 2410.3, 0.0, 120.0, 54.0),
}

# Implicit primary orbits (ecliptic J2000, angles deg, a in AU for sun-parent, km otherwise).
# Fitted against catalog snapshots at ticks 876 and 987.
IMPLICIT_ORBITS = {
    "earth": dict(parent="sun", a=1.000006580600234, e=0.01671474156949525, inc_deg=0.0,
                  lon_asc_node_deg=0.0, arg_periapsis_deg=102.93953675606163,
                  mean_anomaly_0_deg=-2.472470130016041, period_hours=8766.072016326656),
    "moon": dict(parent="earth", a=384_400.0, e=0.0549, inc_deg=5.145, lon_asc_node_deg=125.08,
                 arg_periapsis_deg=318.15, mean_anomaly_0_deg=135.27, period_hours=655.728),
    "jupiter": dict(parent="sun", a=5.204021593316092, e=0.048534331535611513, inc_deg=1.304,
                    lon_asc_node_deg=100.464, arg_periapsis_deg=-85.9440803677871,
                    mean_anomaly_0_deg=19.842704454821423, period_hours=104010.16309459439),
}
MOON_A_KM = 384_400.0
# Lagrange-point parents are scaled along the instantaneous Earth->Moon (or Sun->Earth) vector.
LAGRANGE = {
    "earth_moon_l1": ("moon", 326_400.0 / MOON_A_KM, 0.0),
    "earth_moon_l2": ("moon", 448_900.0 / MOON_A_KM, 0.0),
    "earth_moon_l4": ("moon", 1.0, 60.0),
    "earth_moon_l5": ("moon", 1.0, -60.0),
    "sun_earth_l1": ("sun_earth", -0.0100111, 0.0),
    "sun_earth_l2": ("sun_earth", 0.0100111, 0.0),
}

PROPELLANTS = {  # isp_vac_base, tank_mass_frac, lox_frac, fuel commodity, vacuum_only
    "kerolox": (342.0, 0.042, 0.720, "rp1", False),
    "methalox": (378.0, 0.048, 0.780, "lch4", False),
    "hydrolox": (455.0, 0.075, 0.857, "lh2", False),
    "lh2_ntp": (880.0, 0.115, 0.000, "lh2", True),
    "xenon_hall": (2900.0, 0.110, 0.000, "xenon", True),
}

EARTH_SHELLS = {  # node: (alt_km, a_km, inc_deg)
    "leo_equatorial": (400, 6778, 2.5),
    "leo_return": (400, 6778, 51.64),
    "leo_freeflyer": (560, 6938, 28.5),
    "sso_polar": (620, 6998, 97.6),
    "meo_ring": (20200, 26578, 55.0),
    "geo_ring": (35786, 42164, 0.2),
}
