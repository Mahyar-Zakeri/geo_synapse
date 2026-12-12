"""Image ingestion, provenance, quality control and per-source coverage ledger."""
import hashlib
import io
import math
import re
import sqlite3
import warnings
from collections import Counter, defaultdict
from datetime import date, datetime
from uuid import uuid4
from PIL import Image, ImageOps, ImageStat, UnidentifiedImageError
from app.repository import now
from app.services.sampling_service import haversine_distance
from app.services.remote_imagery_service import (
    SOURCES, generate_remote_view_links, google_metadata, google_image, validate_source_url, ProviderError,
)


class DuplicateImage(ValueError):
    pass


class CollectionService:
    def __init__(self, repo, registry, settings):
        self.repo, self.registry, self.settings = repo, registry, settings
        settings.upload_dir.mkdir(parents=True, exist_ok=True)

    def station(self, station_id):
        return self.registry.station(station_id)

    def images(self, station_id=None):
        return [image for image in self.repo.images(station_id) if image['source'] in SOURCES]

    def other_google_panorama_point(self, station_id, panorama_id, point_id=None):
        if not panorama_id:
            return None
        observed = (image['point_id'] for image in self.images(station_id) if image.get('panorama_id') == panorama_id)
        checked = (point['point_id'] for point in self.registry.points(station_id)
                   if point.get('checked_google_panorama_id') == panorama_id)
        return next((owner for owners in (observed, checked) for owner in owners if owner != point_id), None)

    def points(self, station_id):
        latest = {}
        for check in self.repo.checks(station_id):
            latest[(check['point_id'], check['source'])] = check
        images = self.images(station_id)
        by_point = defaultdict(list)
        for image in images:
            by_point[image['point_id']].append(image)
        result = []
        for point in self.registry.points(station_id):
            own = by_point[point['point_id']]
            sources = {}
            for source, info in SOURCES.items():
                check = latest.get((point['point_id'], source), {})
                source_images = [i for i in own if i['source'] == source]
                accepted = [i for i in source_images if i['review_status'] == 'ACCEPTED']
                sources[source] = dict(info, **{k: v for k, v in check.items() if k not in ('source',)},
                    image_count=len(source_images), accepted_count=len(accepted))
                sources[source].setdefault('status', 'UNCHECKED')
                sources[source].setdefault('reason', 'این منبع هنوز بررسی نشده است.')
            accepted = [i for i in own if i['review_status'] == 'ACCEPTED']
            accepted_headings = {round(i['azimuth_heading'], 1) for i in accepted}
            missing_headings = [h for h in point['recommended_headings'] if not any(min(abs(h-a), 360-abs(h-a)) <= 5 for a in accepted_headings)]
            if accepted:
                status = 'COMPLETE' if not missing_headings else 'PARTIAL'
            elif any(i['review_status'] == 'PENDING_REVIEW' for i in own):
                status = 'PENDING_REVIEW'
            elif all(s['status'] == 'NO_COVERAGE' for s in sources.values()):
                status = 'NO_IMAGERY'
            else:
                status = 'NEEDS_COLLECTION'
            result.append(dict(point, sources=sources, status=status, images_collected_count=len(own),
                accepted_images_count=len(accepted), missing_headings=missing_headings,
                remote_links=generate_remote_view_links(point['latitude'], point['longitude'], point['recommended_headings'][0])))
        return result

    def summary(self, station_id, points=None):
        if points is None:
            points = self.points(station_id)
        images = self.images(station_id)
        return dict(total_points=len(points), total_images=len(images),
            accepted_images=sum(i['review_status'] == 'ACCEPTED' for i in images),
            pending_review=sum(i['review_status'] == 'PENDING_REVIEW' for i in images),
            no_imagery_points=sum(p['status'] == 'NO_IMAGERY' for p in points),
            complete_points=sum(p['status'] == 'COMPLETE' for p in points),
            points_with_accepted_images=sum(p['accepted_images_count'] > 0 for p in points),
            sources={s: dict(SOURCES[s], statuses=dict(Counter(p['sources'][s]['status'] for p in points)),
                images=sum(i['source'] == s for i in images)) for s in SOURCES},
            geometry_status=self.registry.station(station_id)['geometry_status'])

    def register(self, content, point, source, heading, source_url, image_latitude, image_longitude,
                 attribution, license_note, captured_at=None, panorama_id=None, *, camera_location_source=None):
        if self.registry.archived(point['station_id']):
            raise ValueError('این جانمایی آرشیوی است. تصویر را در ایستگاه مطالعهٔ فعال ثبت کنید.')
        validate_source_url(source, source_url)
        if not attribution.strip() or not license_note.strip():
            raise ValueError('نام صاحب تصویر و توضیح اجازه استفاده لازم است.')
        if not math.isfinite(heading) or not 0 <= heading < 360:
            raise ValueError('جهت دوربین باید بین صفر و کمتر از ۳۶۰ درجه باشد.')
        if not math.isfinite(image_latitude) or not math.isfinite(image_longitude) or not (-90 <= image_latitude <= 90 and -180 <= image_longitude <= 180):
            raise ValueError('مختصات دوربین معتبر نیست.')
        if source == 'GOOGLE_STREETVIEW':
            owner = self.other_google_panorama_point(point['station_id'], panorama_id, point['point_id'])
            if owner:
                raise DuplicateImage(f'این پانوراما قبلاً برای نقطهٔ {owner} ثبت یا انتخاب شده است.')
        offset = haversine_distance(point['latitude'], point['longitude'], image_latitude, image_longitude)
        if offset > self.settings.max_offset_meters:
            raise ValueError('موقعیت دوربین بیش از حد مجاز از نقطه نمونه فاصله دارد.')
        if captured_at and not re.fullmatch(r'\d{4}(?:-\d{2}(?:-\d{2}(?:T[0-9:.+Z-]+)?)?)?', captured_at):
            raise ValueError('تاریخ تصویر باید ISO باشد؛ تاریخ نامعلوم را خالی بگذارید.')
        if captured_at:
            try:
                if 'T' in captured_at:
                    datetime.fromisoformat(captured_at.replace('Z','+00:00'))
                else:
                    date.fromisoformat(captured_at + {4:'-01-01',7:'-01',10:''}[len(captured_at)])
            except (ValueError,KeyError):
                raise ValueError('تاریخ تصویر معتبر نیست.') from None
        if len(content) > self.settings.max_upload_bytes:
            raise ValueError('حجم تصویر بیش از حد مجاز است.')
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(content)) as original:
                    if original.format not in ('JPEG', 'PNG', 'WEBP'):
                        raise ValueError('فقط JPEG، PNG و WebP پذیرفته می‌شود.')
                    original.verify()
                with Image.open(io.BytesIO(content)) as original:
                    image = ImageOps.exif_transpose(original).convert('RGB')
                    image.load()
            if min(image.size) < self.settings.min_image_dimension:
                raise ValueError('وضوح تصویر کمتر از حد مجاز است.')
            contrast = max(ImageStat.Stat(image).stddev)
            if contrast < 2:
                raise ValueError('تصویر تقریباً خالی یا تک‌رنگ است.')
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise ValueError('فایل یک تصویر سالم و قابل پردازش نیست.') from None
        digest = hashlib.sha256(image.size[0].to_bytes(4, 'big') + image.size[1].to_bytes(4, 'big') + image.tobytes()).hexdigest()
        existing = self.repo.by_hash(digest)
        if existing:
            if existing['station_id'] == point['station_id'] and existing['point_id'] == point['point_id'] and existing['source'] == source and existing['azimuth_heading'] == heading:
                return existing, True
            if source == 'GOOGLE_STREETVIEW' and existing['station_id'] == point['station_id'] and existing['point_id'] != point['point_id']:
                raise DuplicateImage(f"همین تصویر قبلاً برای نقطهٔ {existing['point_id']} ثبت شده است.")
            raise DuplicateImage('این تصویر قبلاً برای ایستگاه، نقطه، منبع یا جهت دیگری ثبت شده است.')
        image_id = 'IMG_' + uuid4().hex
        filename = image_id + '.jpg'
        path = self.settings.upload_dir / filename
        image.save(path, 'JPEG', quality=95)
        record = dict(image_id=image_id, **point, source=source, source_url=source_url,
            azimuth_heading=heading, image_latitude=image_latitude, image_longitude=image_longitude,
            coordinate_offset_meters=round(offset, 2), captured_at=captured_at or None, collected_at=now(),
            attribution=attribution.strip(), license_note=license_note.strip(), panorama_id=panorama_id,
            sha256=digest, original_sha256=hashlib.sha256(content).hexdigest(),
            stored_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            width=image.width, height=image.height, contrast=round(contrast, 2),
            quality_warnings=['کنتراست کم؛ خوانایی کنترل شود.'] if contrast < 15 else [],
            file_name=filename, file_url='/uploads/' + filename, review_status='PENDING_REVIEW', dataset_split='pilot')
        if camera_location_source:
            record['camera_location_source'] = camera_location_source
        try:
            self.repo.add_image(record)
        except sqlite3.IntegrityError:
            path.unlink(missing_ok=True)
            raise DuplicateImage('تصویر هم‌زمان در درخواست دیگری ثبت شد؛ فهرست را تازه کنید.') from None
        if source in SOURCES:
            self.repo.add_check(point['station_id'], point['point_id'], source, 'AVAILABLE', 'تصویر دریافت شد؛ کنترل کیفیت در انتظار است.', evidence_url=source_url)
        return record, False

    def review(self, image_id, review):
        image = self.repo.image(image_id)
        if not image:
            raise KeyError(image_id)
        if review.status == 'ACCEPTED' and not all((review.sidewalk_visible, review.location_verified, review.privacy_checked, review.rights_confirmed)):
            raise ValueError('برای پذیرش، نمای پیاده‌رو، موقعیت، حریم خصوصی و اجازه استفاده را تأیید کنید.')
        image.update(review_status=review.status, dataset_split=review.dataset_split, review=review.model_dump(), reviewed_at=now())
        self.repo.update_image(image)
        return image

    def collect(self, station_id, request):
        all_points = self.points(station_id)
        if request.point_ids:
            selected = [self.registry.point(station_id, pid) for pid in dict.fromkeys(request.point_ids)]
        else:
            candidates = [p for p in all_points if request.force or p['sources']['GOOGLE_STREETVIEW']['status'] not in ('AVAILABLE', 'NO_COVERAGE')]
            candidates.sort(key=lambda p: p['sources']['GOOGLE_STREETVIEW']['status'] != 'UNCHECKED')
            selected = candidates[:request.limit]
        results = []
        source = 'GOOGLE_STREETVIEW'
        for point in selected:
            check = google_metadata(point, self.settings)
            self.repo.add_check(station_id, point['point_id'], source, **check)
            outcomes = [dict(source=source, **check)]
            if request.download and check['status'] == 'AVAILABLE':
                for heading in point['recommended_headings']:
                    try:
                        content = google_image(check, heading, self.settings)
                        self.register(content, point, source, heading,
                            generate_remote_view_links(point['latitude'], point['longitude'], heading)[source],
                            check['image_latitude'], check['image_longitude'], check['attribution'],
                            'Google Street View; research usage reviewed by operator', check.get('captured_at'), check.get('panorama_id'))
                    except (ValueError, ProviderError) as error:
                        failure = dict(source=source, heading=heading, status='DOWNLOAD_FAILED', reason=str(error))
                        outcomes.append(failure)
                        self.repo.audit('download_failed', dict(failure, station_id=station_id, point_id=point['point_id']))
            results.append(dict(point_id=point['point_id'], outcomes=outcomes))
        return dict(processed=len(results), results=results, summary=self.summary(station_id))
