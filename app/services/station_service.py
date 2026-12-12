"""Station registry supporting dynamic and modular station definitions and interactive points."""
import json
import math
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from app.services.sampling_service import haversine_distance

_KEEP_PANORAMA = object()


def validate_coordinates(lat, lon):
    """Ensure coordinates are valid finite WGS84 decimal degrees."""
    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except (ValueError, TypeError):
        raise ValueError('مختصات جغرافیایی باید عدد اعشاری معتبر باشد.')
    if math.isnan(lat_f) or math.isnan(lon_f) or math.isinf(lat_f) or math.isinf(lon_f):
        raise ValueError('مختصات جغرافیایی نمی‌تواند مقدار تهی، NaN یا نامتناهی باشد.')
    if not (-90.0 <= lat_f <= 90.0):
        raise ValueError(f'عرض جغرافیایی ({lat_f}) خارج از بازه استاندارد [-۹۰, +۹۰] است.')
    if not (-180.0 <= lon_f <= 180.0):
        raise ValueError(f'طول جغرافیایی ({lon_f}) خارج از بازه استاندارد [-۱۸۰, +۱۸۰] است.')
    return round(lat_f, 7), round(lon_f, 7)


class StationRegistry:
    """Loads and manages station configurations dynamically."""

    def __init__(self, path, step_meters=None, data_dir=None):
        self.path = Path(path)
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.stations = []
        self.station_file_map = {}
        self.stations_dir = self.path if self.path.is_dir() else self.path.parent

        if self.path.is_dir():
            for json_file in sorted(self.path.glob('*.json')):
                if json_file.name.startswith('_'):
                    continue
                try:
                    data = json.loads(json_file.read_text(encoding='utf-8'))
                    if isinstance(data, list):
                        for s in data:
                            self.stations.append(s)
                            self.station_file_map[s['station_id']] = json_file
                    elif isinstance(data, dict):
                        self.stations.append(data)
                        self.station_file_map[data['station_id']] = json_file
                except Exception as e:
                    raise ValueError(f"Error reading station file {json_file.name}: {e}")
        elif self.path.is_file():
            data = json.loads(self.path.read_text(encoding='utf-8'))
            self.stations = data if isinstance(data, list) else [data]
            for s in self.stations:
                self.station_file_map[s['station_id']] = self.path
        else:
            self.stations_dir.mkdir(parents=True, exist_ok=True)
            self.stations = []

        self._points = {}
        ids, prefixes = set(), set()

        for station in self.stations:
            sid, prefix = station['station_id'], station.get('point_prefix', 'P')
            if not re.fullmatch(r'[A-Za-z0-9_-]+', sid) or not re.fullmatch(r'[A-Za-z0-9_-]+', prefix):
                raise ValueError('Station IDs and prefixes must use safe ASCII identifiers')
            if not (-90 <= station['center_lat'] <= 90 and -180 <= station['center_lon'] <= 180):
                raise ValueError('Station coordinates are invalid')
            if sid in ids or prefix in prefixes:
                raise ValueError('Station IDs and point prefixes must be unique')
            ids.add(sid)
            prefixes.add(prefix)

            step = float(step_meters if step_meters is not None else station.get('sampling_step_meters', 25))
            if not math.isfinite(step) or step <= 0:
                raise ValueError('Sampling step must be positive')

            segments, points = set(), []
            for corridor in station.get('corridors', []):
                segment = corridor['segment_id']
                if segment in segments:
                    raise ValueError('Duplicate corridor ID within station')
                segments.add(segment)
                if not re.fullmatch(r'[A-Za-z0-9_-]+', segment) or not corridor['headings'] or any(not math.isfinite(h) or not 0 <= h < 360 for h in corridor['headings']):
                    raise ValueError('Corridor IDs and headings must be valid')

                vertices = corridor.get('vertices', [corridor['start'], corridor['end']])
                if len(vertices) < 2 or any(len(v) != 2 or not (-90 <= v[0] <= 90 and -180 <= v[1] <= 180) for v in vertices):
                    raise ValueError('Corridor requires valid [latitude, longitude] vertices')

                lengths = [haversine_distance(*a, *b) for a, b in zip(vertices, vertices[1:])]
                total = sum(lengths)
                corridor['length_meters'] = round(total, 3)
                if total <= 0:
                    raise ValueError('Corridor has zero length')

                distances = [i * step for i in range(int(total // step) + 1)]
                if total - distances[-1] > 0.01:
                    distances.append(total)

                for i, distance in enumerate(distances):
                    leg, traveled = 0, 0.0
                    while leg < len(lengths) - 1 and traveled + lengths[leg] < distance:
                        traveled += lengths[leg]
                        leg += 1
                    f = (distance - traveled) / lengths[leg] if lengths[leg] else 0
                    a, b = vertices[leg], vertices[leg+1]
                    lat, lon = (a[k] + f * (b[k] - a[k]) for k in (0, 1))

                    points.append(dict(
                        point_id=f"{prefix}-{segment.removeprefix('SEG_')}-{i+1:02d}",
                        station_id=sid,
                        station_name=station['station_name_fa'],
                        segment_id=segment,
                        street_name=corridor['street_name'],
                        sidewalk_side=corridor['sidewalk'],
                        latitude=round(lat, 7),
                        longitude=round(lon, 7),
                        distance_along_segment_meters=round(distance, 2),
                        distance_from_station_meters=round(haversine_distance(station['center_lat'], station['center_lon'], lat, lon), 1),
                        recommended_headings=corridor['headings'],
                        geometry_status=station.get('geometry_status', 'user_placed_network')
                    ))

            self._points[sid] = points
        self._base_points = dict(self._points)

    def station(self, station_id):
        """Retrieve station metadata by ID."""
        for station in self.stations:
            if station['station_id'] == station_id:
                return station
        raise KeyError(station_id)

    def archived(self, station_id):
        return any(station_id in s.get('archived_stations', []) for s in self.stations)

    def display_station(self, station):
        station_id = station['station_id']
        if self.archived(station_id):
            return dict(station, archived=True)
        if any(s.get('pilot', {}).get('supersedes') == station_id for s in self.stations):
            return dict(station, station_name_fa='نقاط ثبت‌شدهٔ قبلی ولیعصر')
        return station

    def points(self, station_id):
        """Retrieve all sampling points (base corridors + user custom points) for a given station."""
        self.station(station_id)
        return self._base_points.get(station_id, []) + self.load_custom_points(station_id)

    def base_points(self, station_id):
        """Retrieve original immutable corridor-generated points for database binding."""
        self.station(station_id)
        return self._base_points.get(station_id, [])

    def custom_points_path(self, station_id):
        """File path where custom user-added points for this station are persisted."""
        from app.config import settings
        data_dir = self.data_dir if self.data_dir is not None else settings.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir / f"custom_points_{station_id}.json"

    def load_custom_points(self, station_id):
        """Load user-created points from local storage file."""
        path = self.custom_points_path(station_id)
        if path.exists():
            try:
                return json.loads(path.read_text(encoding='utf-8'))
            except Exception:
                return []
        return []

    def save_custom_points(self, station_id, points):
        """Persist user-created points to local storage file."""
        path = self.custom_points_path(station_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
            pending_path = Path(file.name)
            json.dump(points, file, ensure_ascii=False, indent=2)
        try:
            pending_path.replace(path)
        finally:
            pending_path.unlink(missing_ok=True)

    def create_station(self, station_id, station_name_fa, center_lat, center_lon, buffer_radius_meters=500.0, point_prefix=None):
        """Create and persist a new station definition with zero default points."""
        from app.config import ROOT
        sid = station_id.strip()
        center_lat, center_lon = validate_coordinates(center_lat, center_lon)
        if not station_name_fa.strip():
            raise ValueError('نام ایستگاه لازم است.')
        if not math.isfinite(buffer_radius_meters) or not 50 <= buffer_radius_meters <= 5000:
            raise ValueError('شعاع حریم باید بین ۵۰ تا ۵۰۰۰ متر باشد.')
        if not re.fullmatch(r'[A-Za-z0-9_-]+', sid):
            raise ValueError('Station ID must be a valid alphanumeric ASCII string (A-Z, 0-9, _, -)')

        for s in self.stations:
            if s['station_id'] == sid:
                raise ValueError(f"Station ID '{sid}' already exists.")

        prefix = (point_prefix.strip() if point_prefix else re.sub(r'[^A-Za-z0-9]', '', sid)[:8].upper()) or 'ST'
        if not re.fullmatch(r'[A-Za-z0-9_-]+', prefix):
            raise ValueError('پیشوند نقاط باید از حروف لاتین، اعداد، خط تیره یا زیرخط تشکیل شود.')
        for s in self.stations:
            if s.get('point_prefix') == prefix:
                prefix = f"{prefix[:6]}{len(self.stations)+1}"

        station_data = {
            'station_id': sid,
            'station_name_fa': station_name_fa.strip(),
            'city': 'Tehran',
            'center_lat': round(float(center_lat), 7),
            'center_lon': round(float(center_lon), 7),
            'buffer_radius_meters': round(float(buffer_radius_meters), 1),
            'point_prefix': prefix,
            'geometry_status': 'user_placed_network',
            'sampling_step_meters': 25,
            'corridors': []
        }

        stations_dir = self.stations_dir if self.stations_dir.is_dir() else (ROOT / 'stations')
        stations_dir.mkdir(parents=True, exist_ok=True)
        file_path = stations_dir / f"{sid.lower()}.json"
        file_path.write_text(json.dumps(station_data, ensure_ascii=False, indent=2) + "\n", encoding='utf-8')

        self.stations.append(station_data)
        self.station_file_map[sid] = file_path
        self._points[sid] = []
        self._base_points[sid] = []
        return station_data

    def delete_station(self, station_id):
        """Delete a station and its associated files."""
        station = self.station(station_id)
        json_file = self.station_file_map.get(station_id)
        if json_file and json_file.exists():
            try:
                json_file.unlink()
            except Exception:
                pass
        self.clear_custom_points(station_id)
        self.stations = [s for s in self.stations if s['station_id'] != station_id]
        self.station_file_map.pop(station_id, None)
        self._points.pop(station_id, None)
        self._base_points.pop(station_id, None)
        return True

    def update_station_center(self, station_id, lat, lon, radius=500.0):
        """Update station center coordinates and pedestrian catchment buffer radius."""
        station = self.station(station_id)
        valid_lat, valid_lon = validate_coordinates(lat, lon)
        station['center_lat'] = valid_lat
        station['center_lon'] = valid_lon
        station['buffer_radius_meters'] = round(float(radius), 1)

        json_file = self.station_file_map.get(station_id)
        if json_file and json_file.exists():
            try:
                data = json.loads(json_file.read_text(encoding='utf-8'))
                if isinstance(data, dict) and data.get('station_id') == station_id:
                    data['center_lat'] = station['center_lat']
                    data['center_lon'] = station['center_lon']
                    data['buffer_radius_meters'] = station['buffer_radius_meters']
                    json_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            except Exception:
                pass

        custom_points = self.load_custom_points(station_id)
        for p in custom_points:
            p['distance_from_station_meters'] = round(haversine_distance(station['center_lat'], station['center_lon'], p['latitude'], p['longitude']), 1)
        self.save_custom_points(station_id, custom_points)
        return station

    def clear_custom_points(self, station_id):
        """Remove all user-placed sampling points for this station."""
        self.save_custom_points(station_id, [])
        return True

    def add_custom_point(self, station_id, lat, lon, street_name=None, *, checked_google_panorama_id=None):
        """Add an interactive sampling point placed directly on the map by the user."""
        station = self.station(station_id)
        valid_lat, valid_lon = validate_coordinates(lat, lon)
        existing = self.load_custom_points(station_id)
        prefix = station.get('point_prefix', 'P')
        point_num = 1 + max((int(p['point_id'].rsplit('-', 1)[-1]) for p in existing), default=0)
        point_id = f"{prefix}-{point_num:02d}"
        dist = round(haversine_distance(station['center_lat'], station['center_lon'], valid_lat, valid_lon), 1)

        point = {
            'point_id': point_id,
            'station_id': station_id,
            'station_name': station['station_name_fa'],
            'segment_id': 'SEG_USER',
            'street_name': street_name or f"نقطه نمونه {point_num}",
            'sidewalk_side': 'custom',
            'latitude': valid_lat,
            'longitude': valid_lon,
            'distance_along_segment_meters': 0.0,
            'distance_from_station_meters': dist,
            'recommended_headings': [0, 90, 180, 270],
            'geometry_status': 'user_placed_point'
        }
        if checked_google_panorama_id:
            point['checked_google_panorama_id'] = checked_google_panorama_id
        existing.append(point)
        self.save_custom_points(station_id, existing)
        return point

    def update_custom_point(self, station_id, point_id, lat=None, lon=None, street_name=None,
                            recommended_headings=None, *, checked_google_panorama_id=_KEEP_PANORAMA):
        """Update coordinates and attributes of an existing user-placed point."""
        station = self.station(station_id)
        existing = self.load_custom_points(station_id)
        updated = None
        for p in existing:
            if p['point_id'] == point_id:
                previous_coords = (p['latitude'], p['longitude'])
                if lat is not None and lon is not None:
                    valid_lat, valid_lon = validate_coordinates(lat, lon)
                    p['latitude'] = valid_lat
                    p['longitude'] = valid_lon
                elif lat is not None:
                    valid_lat, _ = validate_coordinates(lat, p['longitude'])
                    p['latitude'] = valid_lat
                elif lon is not None:
                    _, valid_lon = validate_coordinates(p['latitude'], lon)
                    p['longitude'] = valid_lon

                if checked_google_panorama_id is not _KEEP_PANORAMA:
                    if checked_google_panorama_id:
                        p['checked_google_panorama_id'] = checked_google_panorama_id
                    else:
                        p.pop('checked_google_panorama_id', None)
                elif previous_coords != (p['latitude'], p['longitude']):
                    p.pop('checked_google_panorama_id', None)
                if street_name is not None and street_name.strip():
                    p['street_name'] = street_name.strip()
                if recommended_headings is not None:
                    p['recommended_headings'] = recommended_headings
                p['distance_from_station_meters'] = round(haversine_distance(station['center_lat'], station['center_lon'], p['latitude'], p['longitude']), 1)
                updated = p
                break
        if not updated:
            raise KeyError(point_id)
        self.save_custom_points(station_id, existing)
        return updated

    def delete_custom_point(self, station_id, point_id):
        """Remove a custom user point by ID."""
        existing = self.load_custom_points(station_id)
        filtered = [p for p in existing if p['point_id'] != point_id]
        if len(filtered) != len(existing):
            self.save_custom_points(station_id, filtered)
            return True
        return False

    def point(self, station_id, point_id):
        """Retrieve a specific sampling point by station ID and point ID."""
        for point in self.points(station_id):
            if point['point_id'] == point_id:
                return point
        raise KeyError(point_id)
