"""Geodesic utilities and compatibility exports for the pilot export script."""
import math
from app.config import settings


def haversine_distance(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin(math.radians(lat2-lat1)/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(math.radians(lon2-lon1)/2)**2
    return 6371000 * 2 * math.atan2(math.sqrt(min(1,a)), math.sqrt(max(0,1-a)))


def generate_sampling_grid(step_meters=30.0):
    from app.services.station_service import StationRegistry
    registry = StationRegistry(settings.stations_file, step_meters=step_meters)
    return registry.points(registry.stations[0]['station_id'])


def get_sampling_geojson(points):
    return dict(type='FeatureCollection', features=[dict(type='Feature',
        geometry=dict(type='Point',coordinates=[p['longitude'],p['latitude']]),properties=p) for p in points])


