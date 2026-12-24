import math

def range_bearing(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2-p1, math.radians(lon2-lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    nm = 3440.065 * 2 * math.asin(math.sqrt(min(1, max(0, a))))
    bearing = (math.degrees(math.atan2(math.sin(dl)*math.cos(p2), math.cos(p1)*math.sin(p2)-math.sin(p1)*math.cos(p2)*math.cos(dl))) + 360) % 360
    return nm, bearing

def percentile(values, p):
    if not values:
        return None
    v = sorted(values)
    n = (len(v)-1)*p
    low, high = math.floor(n), math.ceil(n)
    return round(v[low]+(v[high]-v[low])*(n-low),1)

def sectors(bearing):
    return int((bearing + 11.25) % 360 // 22.5)

def alt_bin(alt):
    if not isinstance(alt, (int,float)):
        return 0
    return 1 if alt < 10000 else 2 if alt < 20000 else 3 if alt < 30000 else 4
