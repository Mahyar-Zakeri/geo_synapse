"""Transactional SQLite persistence; JSON payloads retain research provenance."""
import json
import hashlib
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def now():
    return datetime.now(timezone.utc).isoformat()


class Repository:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / 'research.sqlite3'
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS images (
                    id TEXT PRIMARY KEY, station_id TEXT NOT NULL, point_id TEXT NOT NULL,
                    sha256 TEXT NOT NULL UNIQUE, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS image_station ON images(station_id, point_id);
                CREATE TABLE IF NOT EXISTS checks (
                    id INTEGER PRIMARY KEY, station_id TEXT NOT NULL, point_id TEXT NOT NULL,
                    source TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS check_point ON checks(station_id, point_id, source, id);
                CREATE TABLE IF NOT EXISTS evaluations (
                    id TEXT PRIMARY KEY, image_id TEXT NOT NULL REFERENCES images(id),
                    evaluator_key TEXT UNIQUE, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS evaluation_image ON evaluations(image_id);
                CREATE TABLE IF NOT EXISTS evaluation_display_fa (
                    evaluation_id TEXT PRIMARY KEY REFERENCES evaluations(id) ON DELETE CASCADE,
                    payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, event TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS station_versions (
                    station_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, payload TEXT NOT NULL);
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def audit(self, event, payload):
        with self.connect() as db:
            db.execute('INSERT INTO audit(created_at,event,payload) VALUES (?,?,?)', (now(), event, json.dumps(payload, ensure_ascii=False)))

    def images(self, station_id=None):
        with self.connect() as db:
            rows = db.execute('SELECT payload FROM images' + (' WHERE station_id=?' if station_id else '') + ' ORDER BY rowid', (station_id,) if station_id else ()).fetchall()
        return [json.loads(r['payload']) for r in rows]

    def image(self, image_id):
        with self.connect() as db:
            r = db.execute('SELECT payload FROM images WHERE id=?', (image_id,)).fetchone()
        return json.loads(r['payload']) if r else None

    def by_hash(self, digest):
        with self.connect() as db:
            r = db.execute('SELECT payload FROM images WHERE sha256=?', (digest,)).fetchone()
        return json.loads(r['payload']) if r else None

    def add_image(self, record):
        with self.connect() as db:
            db.execute('INSERT INTO images VALUES (?,?,?,?,?)', (record['image_id'], record['station_id'], record['point_id'], record['sha256'], json.dumps(record, ensure_ascii=False)))
            db.execute('INSERT INTO audit(created_at,event,payload) VALUES (?,?,?)', (now(), 'image_registered', json.dumps({'image_id': record['image_id']})))

    def update_image(self, record):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload FROM images WHERE id=?', (record['image_id'],)).fetchone()
            if row is None:
                raise KeyError(record['image_id'])
            current = json.loads(row['payload'])
            if current.get('dataset_split') != record.get('dataset_split') and db.execute(
                'SELECT 1 FROM evaluations WHERE image_id=? LIMIT 1', (record['image_id'],)
            ).fetchone():
                raise ValueError('پس از ارزیابی، گروه داده ثابت می‌ماند؛ نمونه پایلوت نباید وارد اعتبارسنجی شود.')
            db.execute('UPDATE images SET payload=? WHERE id=?', (json.dumps(record, ensure_ascii=False), record['image_id']))
            db.execute('INSERT INTO audit(created_at,event,payload) VALUES (?,?,?)', (now(), 'image_reviewed', json.dumps(record, ensure_ascii=False)))

    def delete_image(self, image_id):
        with self.connect() as db:
            r = db.execute('SELECT payload FROM images WHERE id=?', (image_id,)).fetchone()
            if not r:
                return False
            payload = json.loads(r['payload'])
            db.execute('DELETE FROM evaluations WHERE image_id=?', (image_id,))
            db.execute('DELETE FROM images WHERE id=?', (image_id,))
            db.execute('INSERT INTO audit(created_at,event,payload) VALUES (?,?,?)', (now(), 'image_deleted', json.dumps({'image_id': image_id})))
            
            # Remove file from disk
            img_file = self.data_dir / 'uploads' / f"{image_id}.jpg"
            if img_file.exists():
                try:
                    img_file.unlink()
                except Exception:
                    pass
            return True

    def add_check(self, station_id, point_id, source, status, reason, **extra):
        record = dict(station_id=station_id, point_id=point_id, source=source, status=status, reason=reason, checked_at=now(), **extra)
        with self.connect() as db:
            db.execute('INSERT INTO checks(station_id,point_id,source,payload) VALUES (?,?,?,?)', (station_id, point_id, source, json.dumps(record, ensure_ascii=False)))
        return record

    def checks(self, station_id):
        with self.connect() as db:
            rows = db.execute('SELECT payload FROM checks WHERE station_id=? ORDER BY id', (station_id,)).fetchall()
        return [json.loads(r['payload']) for r in rows]

    def evaluations(self, station_id=None, *, include_display=False):
        sql = 'SELECT evaluations.payload FROM evaluations'
        if include_display:
            sql = ('SELECT evaluations.payload, evaluation_display_fa.payload AS display FROM evaluations '
                   'LEFT JOIN evaluation_display_fa ON evaluation_display_fa.evaluation_id=evaluations.id')
        parameters = ()
        if station_id is not None:
            sql += ' JOIN images ON images.id=evaluations.image_id WHERE images.station_id=?'
            parameters = (station_id,)
        with self.connect() as db:
            rows = db.execute(sql + ' ORDER BY evaluations.rowid', parameters).fetchall()
        records = []
        for row in rows:
            record = json.loads(row['payload'])
            if include_display and row['display']:
                record['display_fa'] = json.loads(row['display'])
            records.append(record)
        return records

    def save_evaluation_display_fa(self, evaluation_id, display):
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO evaluation_display_fa VALUES (?,?)',
                       (evaluation_id, json.dumps(display, ensure_ascii=False)))

    def add_evaluations(self, records):
        # A paired model run is committed together, never half of an experiment.
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for record in records:
                image_row = db.execute('SELECT payload FROM images WHERE id=?', (record['image_id'],)).fetchone()
                if image_row is None:
                    raise ValueError('تصویر در زمان ذخیره ارزیابی در دسترس نیست.')
                image = json.loads(image_row['payload'])
                if image['review_status'] != 'ACCEPTED' or image['dataset_split'] != record['dataset_split']:
                    raise ValueError('وضعیت یا گروه داده تصویر در زمان ارزیابی تغییر کرده است.')
                if record.get('evaluator_key'):
                    count = db.execute("SELECT COUNT(*) FROM evaluations WHERE image_id=? AND json_extract(payload, '$.evaluator_type')=?", (record['image_id'],record['evaluator_type'])).fetchone()[0]
                    if count >= 3:
                        raise ValueError('سه ارزیابی این گروه کامل شده است.')
                record.setdefault('evaluation_id', 'EV_' + uuid4().hex)
                db.execute('INSERT INTO evaluations VALUES (?,?,?,?)', (record['evaluation_id'], record['image_id'], record.get('evaluator_key'), json.dumps(record, ensure_ascii=False)))

    def bind_station(self, station, points):
        snapshot = dict(station=station, points=points)
        payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True)
        fingerprint = hashlib.sha256(payload.encode()).hexdigest()
        sid = station['station_id']
        with self.connect() as db:
            prior = db.execute('SELECT fingerprint,payload FROM station_versions WHERE station_id=?', (sid,)).fetchone()
            has_data = db.execute('SELECT 1 FROM images WHERE station_id=? UNION ALL SELECT 1 FROM checks WHERE station_id=? LIMIT 1', (sid,sid)).fetchone()
            if prior and prior['fingerprint'] != fingerprint and has_data:
                previous = json.loads(prior['payload'])
                # A radius change on a manually placed study changes the map overlay.
                previous_radius = previous['station'].get('buffer_radius_meters')
                current_radius = station.get('buffer_radius_meters')
                previous['station']['buffer_radius_meters'] = current_radius
                if points or station.get('geometry_status') != 'user_placed_network' or previous_radius == current_radius or previous != snapshot:
                    raise ValueError(f'Station {sid} already has observations. Use a new station_id and point_prefix for changed geometry/settings.')
                db.execute('INSERT INTO audit(created_at,event,payload) VALUES (?,?,?)',
                    (now(), 'station_map_radius_updated', json.dumps(dict(station_id=sid,
                        previous_radius_meters=previous_radius, radius_meters=current_radius))))
            db.execute('INSERT OR REPLACE INTO station_versions VALUES (?,?,?)', (sid,fingerprint,payload))


    def delete_checks_for_point(self, station_id, point_id):
        with self.connect() as db:
            db.execute('DELETE FROM checks WHERE station_id=? AND point_id=?', (station_id, point_id))

    def clear_checks(self, station_id):
        with self.connect() as db:
            db.execute('DELETE FROM checks WHERE station_id=?', (station_id,))

    def update_station_version(self, station, points):
        payload = json.dumps(dict(station=station, points=points), ensure_ascii=False, sort_keys=True)
        fingerprint = hashlib.sha256(payload.encode()).hexdigest()
        sid = station['station_id']
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO station_versions VALUES (?,?,?)', (sid, fingerprint, payload))

    def archive_legacy(self, legacy_dir):
        """Keep originals intact; snapshot them once outside the active research tables."""
        target = self.data_dir / 'legacy_unverified.json'
        if target.exists():
            return
        records = {}
        for name in ('images', 'evaluations'):
            path = Path(legacy_dir) / (name + '.json')
            records[name] = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
        records['reason'] = 'Legacy seeder generated illustrations and predetermined scores. Excluded from research; originals retained.'
        target.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf-8')
