"""Launch geometry. cos(inc) = cos(lat) * sin(az)."""
import math

SHELL_INC = {"leo_equatorial": 2.5, "leo_return": 51.64, "leo_freeflyer": 28.5, "sso_polar": 97.6}


def launch_azimuth(lat_deg, node, lo, hi):
    """Azimuth inside the corridor that gets closest to the shell's inclination, preferring eastward."""
    target = math.cos(math.radians(SHELL_INC[node]))
    steps = [lo + i * 0.1 for i in range(int((hi - lo) * 10) + 1)]

    def miss(az):
        inc_cos = math.cos(math.radians(lat_deg)) * math.sin(math.radians(az))
        return (round(abs(math.acos(inc_cos) - math.acos(target)), 3), -math.sin(math.radians(az)))

    return round(min(steps, key=miss), 1)
