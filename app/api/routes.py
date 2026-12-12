import base64
import csv
import io
import json
import math
import re
import sqlite3
from typing import Optional
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask
from PIL import Image, UnidentifiedImageError
from app.models.collection import CollectionRequest, CoverageReview, GoogleCaptureRequest, GooglePointPreview, ImageReview, RemoteImageRequest, Source
from app.models.evaluation import EvaluationRecord, MODEL_EVALUATOR_TYPES, PROMPT_LEVELS
from app.services.remote_imagery_service import ProviderError, SOURCES, download_bytes, validate_source_url
from app.services.google_streetview_service import capture_google_cardinal_directions, capture_google_streetview
from app.services.mllm_service import evaluate_pair, evaluate_prompts
from app.services.pilot_service import pilot_report
from app.services.point_text_service import PointTextBundleRequest, build_point_text_bundle
from app.services.sampling_service import haversine_distance
from app.services.stats_service import validation_report
from app.services.spatial_service import aggregate_segment_scores, calculate_station_weighted_score, calculate_global_morans_i, calculate_getis_ord_gi
from app.prompts.rubrics import INDICES_METADATA
from app.repository import now

router = APIRouter(prefix='/api')


@router.get('/rubrics')
def rubrics():
    return INDICES_METADATA


def services(request):
    return request.app.state.collection


def active_station(service, station_id):
    station = service.registry.station(station_id)
    if service.registry.archived(station_id):
        raise HTTPException(409, 'این جانمایی آرشیوی است. ایستگاه مطالعهٔ فعال را انتخاب کنید.')
    return station


@router.get('/health')
def health():
    return {'status': 'ok'}


@router.get('/stations')
def stations(request: Request):
    service = services(request)
    stations = sorted(
        (s for s in service.registry.stations if not service.registry.archived(s['station_id'])),
        key=lambda station: not station.get('primary_study', False),
    )
    return {'stations': [dict(service.registry.display_station(s), summary=service.summary(s['station_id'])) for s in stations]}


@router.get('/settings/status')
def settings_status(request: Request):
    s = services(request).settings
    return dict(google_configured=bool(s.google_api_key), google_download_enabled=True,
        google_static_download_enabled=s.google_download and bool(s.google_api_key),
        ai_backend=s.ai_backend, ai_model=s.gemini_model if s.ai_backend == 'gemini' else s.ollama_model if s.ai_backend == 'ollama' else None,
        sources=SOURCES, max_upload_mb=s.max_upload_bytes//(1024*1024), min_image_dimension=s.min_image_dimension,
        max_offset_meters=s.max_offset_meters)


@router.get('/stations/{station_id}/points')
def points(station_id: str, request: Request, bbox: str | None = None):
    service = services(request)
    station = service.registry.display_station(service.registry.station(station_id))
    pts = service.points(station_id)
    summary = service.summary(station_id, pts)
    if bbox is not None:
        try:
            min_lon, min_lat, max_lon, max_lat = map(float, bbox.split(','))
        except ValueError:
            raise HTTPException(422, 'محدوده باید چهار مختصات جداشده با کاما داشته باشد.') from None
        if not (-180 <= min_lon <= max_lon <= 180 and -90 <= min_lat <= max_lat <= 90):
            raise HTTPException(422, 'مختصات محدوده معتبر نیست.')
        pts = [p for p in pts if min_lon <= p['longitude'] <= max_lon and min_lat <= p['latitude'] <= max_lat]
    return dict(station=station, points=pts, summary=summary)


@router.get('/stations/{station_id}/pilot')
def pilot(station_id: str, request: Request):
    return pilot_report(services(request), station_id)


@router.get('/stations/{station_id}/export')
def export(station_id: str, request: Request, format: str = 'geojson'):
    service = services(request)
    pts = service.points(station_id)
    if format == 'csv':
        output = io.StringIO(newline='')
        writer = csv.writer(output)
        writer.writerow(['station_id','point_id','segment_id','latitude','longitude','geometry_status','recommended_headings','status','accepted_images','missing_headings',*SOURCES])
        for p in pts:
            writer.writerow([station_id,p['point_id'],p['segment_id'],p['latitude'],p['longitude'],p['geometry_status'],json.dumps(p['recommended_headings']),p['status'],p['accepted_images_count'],json.dumps(p['missing_headings']),*[p['sources'][s]['status'] for s in SOURCES]])
        return Response('\ufeff'+output.getvalue(),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename=coverage.csv'})
    if format != 'geojson':
        raise HTTPException(422, 'قالب خروجی باید csv یا geojson باشد.')
    geojson = dict(type='FeatureCollection', features=[dict(type='Feature',
        geometry=dict(type='Point',coordinates=[p['longitude'],p['latitude']]), properties=p) for p in pts])
    return Response(json.dumps(geojson,ensure_ascii=False), media_type='application/geo+json',headers={'Content-Disposition':'attachment; filename=coverage.geojson'})


@router.get('/stations/{station_id}/coverage-history')
def coverage_history(station_id: str, request: Request):
    service = services(request)
    service.registry.station(station_id)
    return {'checks': [check for check in service.repo.checks(station_id) if check['source'] in SOURCES]}


@router.post('/stations/{station_id}/coverage-review')
def coverage_review(station_id: str, review: CoverageReview, request: Request):
    service = services(request)
    active_station(service, station_id)
    service.registry.point(station_id, review.point_id)
    validate_source_url(review.source, review.evidence_url)
    return service.repo.add_check(station_id, **review.model_dump())


@router.post('/stations/{station_id}/collect')
def collect(station_id: str, body: CollectionRequest, request: Request):
    service = services(request)
    active_station(service, station_id)
    return service.collect(station_id, body)


@router.get('/images/list')
def images(request: Request, station_id: Optional[str] = None):
    records = services(request).images(station_id)
    return {'images': records, 'count': len(records)}


@router.post('/stations/{station_id}/point-text-bundle')
def point_text_bundle(station_id: str, body: PointTextBundleRequest, request: Request):
    service = services(request)
    station = active_station(service, station_id)
    archive = build_point_text_bundle(service, station, body.points)
    return StreamingResponse(
        iter(lambda: archive.read(64 * 1024), b''), media_type='application/zip',
        headers={'Content-Disposition': f'attachment; filename="{station_id}-point-text.zip"'},
        background=BackgroundTask(archive.close),
    )


@router.get('/stations/{station_id}/survey-images')
def survey_images(station_id: str, request: Request):
    service = services(request)
    active_station(service, station_id)
    fields = ('image_id', 'point_id', 'azimuth_heading', 'file_url')
    return {'images': [{key: image[key] for key in fields}
        for image in service.images(station_id)
        if image['review_status'] == 'ACCEPTED' and image['dataset_split'] == 'validation']}


@router.post('/images/upload')
async def upload(request: Request, file: UploadFile = File(...), station_id: str = Form(...), point_id: str = Form(...),
    source: Source = Form(...), azimuth_heading: float = Form(...), source_url: str = Form(''),
    image_latitude: float = Form(...), image_longitude: float = Form(...), captured_at: str = Form(''),
    attribution: str = Form(...), license_note: str = Form(...)):
    service = services(request)
    active_station(service, station_id)
    point = service.registry.point(station_id, point_id)
    content = await file.read(service.settings.max_upload_bytes+1)
    image, duplicate = service.register(content,point,source,azimuth_heading,source_url,image_latitude,image_longitude,attribution,license_note,captured_at or None)
    return dict(image=image, duplicate=duplicate)


@router.post('/stations/{station_id}/images/fetch-remote')
def fetch_remote(station_id: str, body: RemoteImageRequest, request: Request):
    service = services(request)
    active_station(service, station_id)
    point = service.registry.point(station_id,body.point_id)
    validate_source_url(body.source,body.source_url)
    content = download_bytes(body.image_url,service.settings)
    image, duplicate = service.register(content,point,body.source,body.heading,body.source_url,body.image_latitude,body.image_longitude,body.attribution,body.license_note,body.captured_at)
    return dict(image=image,duplicate=duplicate)


@router.post('/images/{image_id}/review')
def review(image_id: str, body: ImageReview, request: Request):
    service = services(request)
    try:
        image = service.repo.image(image_id)
        if not image:
            raise KeyError(image_id)
        active_station(service, image['station_id'])
        return service.review(image_id, body)
    except KeyError:
        raise HTTPException(status_code=404, detail='تصویر مورد نظر پیدا نشد.')
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

@router.delete('/images/{image_id}')
def delete_image(image_id: str, request: Request):
    """Delete an individual image record and its file from disk."""
    service = services(request)
    image = service.repo.image(image_id)
    if image:
        active_station(service, image['station_id'])
    deleted = service.repo.delete_image(image_id)
    if not deleted:
        raise HTTPException(status_code=404, detail='تصویر مورد نظر یافت نشد.')
    return dict(status='ok', image_id=image_id)



@router.post('/images/{image_id}/evaluate-pair')
def evaluate_legacy_pair(image_id: str, request: Request):
    return evaluate_image(image_id, request, evaluate_pair)


@router.post('/images/{image_id}/evaluate-prompts')
def evaluate_three_levels(image_id: str, request: Request):
    return evaluate_image(image_id, request, evaluate_prompts)


def evaluate_image(image_id: str, request: Request, run):
    service = services(request)
    image = service.repo.image(image_id)
    if not image:
        raise HTTPException(404, 'تصویر پیدا نشد.')
    active_station(service, image['station_id'])
    if image['source'] not in SOURCES:
        raise HTTPException(422, 'ارزیابی برای تصاویر نمای خیابان گوگل انجام می‌شود.')
    try:
        return {'evaluations': run(image, service.repo, service.settings)}
    except ProviderError as error:
        raise HTTPException(502, str(error)) from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except Exception:
        # Provider exceptions can include credential-bearing URLs or response bodies.
        raise HTTPException(502, 'پاسخ مدل معتبر نبود یا ارتباط برقرار نشد؛ هیچ نتیجه ساختگی ذخیره نشده است.') from None


@router.post('/evaluations/submit')
def submit(record: EvaluationRecord, request: Request):
    service = services(request)
    image = service.repo.image(record.image_id)
    if not image or image['source'] not in SOURCES or image['review_status'] != 'ACCEPTED' or image['dataset_split'] != 'validation':
        raise HTTPException(422,'فقط تصاویر پذیرفته‌شده در مجموعه اعتبارسنجی قابل ارزیابی انسانی‌اند.')
    active_station(service, image['station_id'])
    existing = [e for e in service.repo.evaluations(image['station_id']) if e['image_id'] == record.image_id and e['evaluator_type'] in ('CITIZEN','URBAN_EXPERT')]
    if any(e['evaluator_id'] == record.evaluator_id for e in existing):
        raise HTTPException(409,'این کد ناشناس قبلاً این تصویر را ارزیابی کرده است.')
    if sum(e['evaluator_type'] == record.evaluator_type for e in existing) >= 3:
        raise HTTPException(409,'سه ارزیابی این گروه کامل شده است.')
    data = record.model_dump(mode='json')
    data['created_at'] = now()
    data.update(evaluator_key=f'{record.image_id}:{record.evaluator_id}', dataset_split=image['dataset_split'])
    try:
        service.repo.add_evaluations([data])
    except sqlite3.IntegrityError:
        raise HTTPException(409,'ارزیابی تکراری است.') from None
    return {'evaluation_id':data['evaluation_id']}


@router.get('/evaluations/list')
def evaluations(request: Request, station_id: Optional[str] = None, evaluator_type: Optional[str] = None):
    service = services(request)
    image_ids = {image['image_id'] for image in service.images(station_id)}
    records = [record for record in service.repo.evaluations(station_id, include_display=evaluator_type == 'MLLM')
               if record['image_id'] in image_ids]
    if evaluator_type == 'MLLM':
        records = [record for record in records if record['evaluator_type'] in MODEL_EVALUATOR_TYPES]
    return dict(evaluations=records,count=len(records))


@router.get('/stations/{station_id}/validation')
def validate(station_id: str, request: Request, experiment_id: Optional[str] = None):
    service = services(request)
    service.registry.station(station_id)
    return validation_report(service.images(station_id), service.repo.evaluations(station_id), experiment_id)


@router.get('/stations/{station_id}/spatial')
def spatial(station_id: str, request: Request, experiment_id: Optional[str] = None, prompt_type: Optional[str] = None):
    service = services(request)
    station = active_station(service, station_id)
    corridors = station.get('corridors', [])
    images = [i for i in service.images(station_id) if i['review_status'] == 'ACCEPTED']
    evaluations = service.repo.evaluations(station_id)
    validation = validation_report(images,evaluations,experiment_id)
    chosen = prompt_type if prompt_type in PROMPT_LEVELS and prompt_type in validation['prompt_levels'] else None
    overall_matches = [
        set(validation['groups'][group]['overall_quality']['image_ids'])
        for group in ('CITIZEN', 'URBAN_EXPERT')
    ]
    ready = bool(chosen and experiment_id and corridors and len(set.intersection(*overall_matches)) >= 5)
    by_segment, point_scores = {}, {}
    if ready:
        corridor_ids = {segment['segment_id'] for segment in corridors}
        for image in images:
            if image['dataset_split'] == 'pilot' or image['segment_id'] not in corridor_ids:
                continue
            matches = [e for e in evaluations if e['image_id'] == image['image_id'] and e.get('experiment_id') == experiment_id and e['evaluator_type'] == 'MLLM_'+chosen]
            if matches:
                latest = matches[-1]
                by_segment.setdefault(image['segment_id'],[]).append(latest)
                if latest.get('overall_quality') is not None:
                    point_scores.setdefault(image['point_id'],[]).append(latest['overall_quality'])
    segments = aggregate_segment_scores(by_segment, corridors)
    sampled = [p for p in service.registry.base_points(station_id) if p['point_id'] in point_scores]
    values = [sum(point_scores[p['point_id']])/len(point_scores[p['point_id']]) for p in sampled]
    coords = [(p['latitude'],p['longitude']) for p in sampled]
    clusters = [
        dict(cluster, point_id=sampled[cluster['point_index']]['point_id'],
             latitude=coords[cluster['point_index']][0], longitude=coords[cluster['point_index']][1])
        for cluster in calculate_getis_ord_gi(values, coords)
    ]
    return dict(status='OK' if ready else 'AWAITING_VALIDATED_MODEL_SELECTION',
        experiment_id=experiment_id, prompt_type=chosen,
        message='کیفیت پایین پیشنهاد بررسی است و به‌تنهایی اولویت قطعی مداخله نیست.',
        station_weighted_quality=calculate_station_weighted_score(segments), segments=segments,
        spatial_autocorrelation=calculate_global_morans_i(values,coords), local_clusters=clusters)


@router.post('/stations/{station_id}/custom-points')
async def add_custom_point(station_id: str, request: Request):
    """Add a user-selected custom sampling point on the map in real-time."""
    service = services(request)
    active_station(service, station_id)
    body = await request.json()
    lat = float(body['latitude'])
    lon = float(body['longitude'])
    street_name = body.get('street_name')
    panorama_id = checked_panorama(service, station_id, body)
    point = service.registry.add_custom_point(station_id, lat, lon, street_name, checked_google_panorama_id=panorama_id)
    return dict(status='ok', point=point)


def checked_panorama(service, station_id, body, point_id=None):
    panorama_id = body.get('checked_google_panorama_id')
    if panorama_id is None:
        return None
    if not isinstance(panorama_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', panorama_id):
        raise HTTPException(422, 'شناسهٔ نمای گوگل معتبر نیست.')
    owner = service.other_google_panorama_point(station_id, panorama_id, point_id)
    if owner:
        raise HTTPException(409, f'این پانوراما قبلاً برای نقطهٔ {owner} ثبت یا انتخاب شده است.')
    return panorama_id


@router.post('/stations/{station_id}/google-point-preview')
async def preview_google_point(station_id: str, body: GooglePointPreview, request: Request):
    service = services(request)
    active_station(service, station_id)
    if body.point_id:
        service.registry.point(station_id, body.point_id)
    content, metadata = await capture_google_streetview(body.latitude, body.longitude)
    panorama_id = metadata.get('panorama_id')
    if not content or not panorama_id:
        return dict(status='UNVERIFIED', message=metadata.get('error') or 'شناسهٔ پانوراما در پاسخ گوگل در دسترس نبود.')
    owner = service.other_google_panorama_point(station_id, panorama_id, body.point_id)
    if owner:
        return dict(status='SHARED', existing_point_id=owner)
    offset = None
    if 'image_latitude' in metadata and 'image_longitude' in metadata:
        offset = haversine_distance(body.latitude, body.longitude, metadata['image_latitude'], metadata['image_longitude'])
        if offset > service.settings.max_offset_meters:
            return dict(status='UNVERIFIED', message='دوربین گوگل از موقعیت انتخابی بیش از حد مجاز فاصله دارد.')
    try:
        with Image.open(io.BytesIO(content)) as photo:
            photo.thumbnail((640, 360))
            preview = io.BytesIO()
            photo.convert('RGB').save(preview, 'JPEG', quality=78)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        return dict(status='UNVERIFIED', message='فایل پیش‌نمایش گوگل قابل خواندن نبود.')
    return dict(status='DISTINCT', panorama_id=panorama_id, source_url=metadata['source_url'],
                camera_offset_meters=round(offset, 1) if offset is not None else None,
                preview_jpeg=base64.b64encode(preview.getvalue()).decode('ascii'))


@router.delete('/stations/{station_id}/custom-points/{point_id}')
def delete_custom_point(station_id: str, point_id: str, request: Request):
    """Delete a user-selected custom sampling point and its images."""
    service = services(request)
    active_station(service, station_id)
    if not service.registry.delete_custom_point(station_id, point_id):
        raise HTTPException(status_code=404, detail='نقطه مورد نظر یافت نشد.')
    for image in service.repo.images(station_id):
        if image['point_id'] == point_id:
            service.repo.delete_image(image['image_id'])
    service.repo.delete_checks_for_point(station_id, point_id)
    return dict(status='ok', station=service.registry.station(station_id))


@router.delete('/stations/{station_id}/custom-points')
def clear_all_custom_points(station_id: str, request: Request):
    """Clear all user-placed sampling points for this station and delete their images."""
    service = services(request)
    active_station(service, station_id)
    custom_ids = {p['point_id'] for p in service.registry.load_custom_points(station_id)}
    service.registry.clear_custom_points(station_id)
    for image in service.repo.images(station_id):
        if image['point_id'] in custom_ids:
            service.repo.delete_image(image['image_id'])
    for point_id in custom_ids:
        service.repo.delete_checks_for_point(station_id, point_id)
    return dict(status='cleared', station_id=station_id)




@router.post('/stations/{station_id}/center')
async def update_station_center(station_id: str, request: Request):
    """Update station center coordinates and buffer radius."""
    service = services(request)
    station = active_station(service, station_id)
    if station.get('pilot') or station.get('corridors') or service.repo.images(station_id) or service.repo.checks(station_id):
        raise HTTPException(409, 'برای تغییر هندسه مطالعهٔ پایلوت یا دارای مشاهده، ایستگاه تازه تعریف کنید.')
    body = await request.json()
    lat = float(body.get('center_lat', body.get('latitude', 0)))
    lon = float(body.get('center_lon', body.get('longitude', 0)))
    radius = float(body.get('radius', body.get('buffer_radius_meters', 500.0)))
    if not math.isfinite(radius) or not 50 <= radius <= 5000:
        raise ValueError('شعاع حریم باید بین ۵۰ تا ۵۰۰۰ متر باشد.')
    station = service.registry.update_station_center(station_id, lat, lon, radius)
    service.repo.bind_station(station, service.registry.base_points(station_id))
    return dict(status='ok', station=station)


@router.post('/stations')
async def create_new_station(request: Request):
    """Create a new station with custom center coordinates and buffer radius."""
    service = services(request)
    body = await request.json()
    station_id = body['station_id']
    station_name_fa = body['station_name_fa']
    center_lat = float(body['center_lat'])
    center_lon = float(body['center_lon'])
    buffer_radius = float(body.get('buffer_radius_meters', 500.0))
    point_prefix = body.get('point_prefix')
    station = service.registry.create_station(station_id, station_name_fa, center_lat, center_lon, buffer_radius, point_prefix)
    return dict(status='ok', station=station)


@router.delete('/stations/{station_id}')
def delete_station(station_id: str, request: Request):
    """Delete a station and its sampling data and images."""
    service = services(request)
    station = active_station(service, station_id)
    if station.get('pilot'):
        raise HTTPException(409, 'تعریف مبنای پایلوت از طریق داشبورد قابل حذف نیست.')
    try:
        all_images = service.repo.images(station_id)
        for img in all_images:
            service.repo.delete_image(img['image_id'])
        service.repo.clear_checks(station_id)
    except Exception:
        pass
    service.registry.delete_station(station_id)
    return dict(status='deleted', station_id=station_id)


@router.put('/stations/{station_id}/custom-points/{point_id}')
@router.post('/stations/{station_id}/custom-points/{point_id}/move')
async def update_custom_point_endpoint(station_id: str, point_id: str, request: Request):
    """Update point coordinates or name after map dragging or inspector edit."""
    service = services(request)
    active_station(service, station_id)
    body = await request.json()
    lat = body.get('latitude')
    lon = body.get('longitude')
    panorama_id = checked_panorama(service, station_id, body, point_id)
    panorama_change = {'checked_google_panorama_id': panorama_id} if 'checked_google_panorama_id' in body else {}
    if (lat is not None or lon is not None or panorama_change) and (
        any(i['point_id'] == point_id for i in service.repo.images(station_id))
        or any(c['point_id'] == point_id for c in service.repo.checks(station_id))
    ):
        current = service.registry.point(station_id, point_id)
        if ((lat is not None and lat != current['latitude']) or (lon is not None and lon != current['longitude'])
                or (panorama_change and panorama_id != current.get('checked_google_panorama_id'))):
            raise HTTPException(409, 'این نقطه مشاهده ثبت‌شده دارد. برای موقعیت تازه نقطه دیگری بسازید.')
    street_name = body.get('street_name')
    headings = body.get('recommended_headings')
    point = service.registry.update_custom_point(
        station_id, point_id,
        lat=lat, lon=lon, street_name=street_name, recommended_headings=headings, **panorama_change
    )
    return dict(status='ok', point=point)


@router.get('/transit/stations')
def get_transit_stations():
    """Return comprehensive Tehran Metro and BRT stations across all lines."""
    return [
        {
                "name_fa": "مترو تجریش",
                "name_en": "Tajrish",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.8053,
                "lon": 51.4312
        },
        {
                "name_fa": "مترو قیطریه",
                "name_en": "Gheytariyeh",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.7942,
                "lon": 51.4347
        },
        {
                "name_fa": "مترو شهید صدر",
                "name_en": "Shahid Sadr",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.782,
                "lon": 51.434
        },
        {
                "name_fa": "مترو قلهک",
                "name_en": "Gholhak",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.7725,
                "lon": 51.4342
        },
        {
                "name_fa": "مترو دکتر شریعتی",
                "name_en": "Dr Shariati",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.7628,
                "lon": 51.435
        },
        {
                "name_fa": "مترو میرداماد",
                "name_en": "Mirdamad",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.7562,
                "lon": 51.4348
        },
        {
                "name_fa": "مترو شهید حقانی",
                "name_en": "Shahid Haghani",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.7505,
                "lon": 51.423
        },
        {
                "name_fa": "مترو مصلی امام خمینی",
                "name_en": "Mosalla",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.741,
                "lon": 51.4245
        },
        {
                "name_fa": "مترو شهید بهشتی",
                "name_en": "Shahid Beheshti",
                "line": "مترو خط ۱ و ۳",
                "type": "metro",
                "lat": 35.7381,
                "lon": 51.4289
        },
        {
                "name_fa": "مترو شهید مفتح",
                "name_en": "Shahid Mofatteh",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.7275,
                "lon": 51.4278
        },
        {
                "name_fa": "مترو شهدای هفتم تیر",
                "name_en": "Haft-e Tir",
                "line": "مترو خط ۱ و ۶",
                "type": "metro",
                "lat": 35.7157,
                "lon": 51.4243
        },
        {
                "name_fa": "مترو طالقانی",
                "name_en": "Taleghani",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.7075,
                "lon": 51.4245
        },
        {
                "name_fa": "مترو دروازه دولت",
                "name_en": "Darvazeh Dowlat",
                "line": "مترو خط ۱ و ۴",
                "type": "metro",
                "lat": 35.7019,
                "lon": 51.4258
        },
        {
                "name_fa": "مترو سعدی",
                "name_en": "Saadi",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.6942,
                "lon": 51.4215
        },
        {
                "name_fa": "مترو امام خمینی",
                "name_en": "Imam Khomeini",
                "line": "مترو خط ۱ و ۲",
                "type": "metro",
                "lat": 35.6865,
                "lon": 51.419
        },
        {
                "name_fa": "مترو پانزده خرداد",
                "name_en": "Panzdah-e Khordad",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.6765,
                "lon": 51.4192
        },
        {
                "name_fa": "مترو خیام",
                "name_en": "Khayyam",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.6705,
                "lon": 51.4182
        },
        {
                "name_fa": "مترو مولوی",
                "name_en": "Molavi",
                "line": "مترو خط ۱ و ۷",
                "type": "metro",
                "lat": 35.6625,
                "lon": 51.418
        },
        {
                "name_fa": "مترو شوش",
                "name_en": "Shoush",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.655,
                "lon": 51.4182
        },
        {
                "name_fa": "مترو پایانه جنوب",
                "name_en": "Terminal Jonoob",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.643,
                "lon": 51.4188
        },
        {
                "name_fa": "مترو شهید بخارایی",
                "name_en": "Shahid Bokharaei",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.635,
                "lon": 51.42
        },
        {
                "name_fa": "مترو علی آباد",
                "name_en": "Ali Abad",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.626,
                "lon": 51.421
        },
        {
                "name_fa": "مترو جوانمرد قصاب",
                "name_en": "Javanmard-e Ghassab",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.608,
                "lon": 51.426
        },
        {
                "name_fa": "مترو شهر ری",
                "name_en": "Shahr-e Rey",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.596,
                "lon": 51.434
        },
        {
                "name_fa": "مترو شاهد - باقرشهر",
                "name_en": "Shahed - Baghershahr",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.552,
                "lon": 51.365
        },
        {
                "name_fa": "مترو کهریزک",
                "name_en": "Kahrizak",
                "line": "مترو خط ۱",
                "type": "metro",
                "lat": 35.518,
                "lon": 51.358
        },
        {
                "name_fa": "مترو فرهنگسرا",
                "name_en": "Farhangsara",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.738,
                "lon": 51.545
        },
        {
                "name_fa": "مترو تهرانپارس",
                "name_en": "Tehranpars",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.731,
                "lon": 51.534
        },
        {
                "name_fa": "مترو شهید باقری",
                "name_en": "Shahid Bagheri",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.73,
                "lon": 51.517
        },
        {
                "name_fa": "مترو دانشگاه علم و صنعت",
                "name_en": "Elm-o-Sanat Univ",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.731,
                "lon": 51.503
        },
        {
                "name_fa": "مترو سرسبز",
                "name_en": "Sarsabz",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.732,
                "lon": 51.492
        },
        {
                "name_fa": "مترو جانبازان",
                "name_en": "Janbazan",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.73,
                "lon": 51.481
        },
        {
                "name_fa": "مترو فدک",
                "name_en": "Fadak",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.724,
                "lon": 51.472
        },
        {
                "name_fa": "مترو سبلان",
                "name_en": "Sabalan",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.716,
                "lon": 51.464
        },
        {
                "name_fa": "مترو شهید مدنی",
                "name_en": "Shahid Madani",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.707,
                "lon": 51.455
        },
        {
                "name_fa": "مترو امام حسین",
                "name_en": "Imam Hossein",
                "line": "مترو خط ۲ و ۶",
                "type": "metro",
                "lat": 35.701,
                "lon": 51.448
        },
        {
                "name_fa": "مترو دروازه شمیران",
                "name_en": "Darvazeh Shemiran",
                "line": "مترو خط ۲ و ۴",
                "type": "metro",
                "lat": 35.698,
                "lon": 51.438
        },
        {
                "name_fa": "مترو بهارستان",
                "name_en": "Baharestan",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.692,
                "lon": 51.431
        },
        {
                "name_fa": "مترو ملت",
                "name_en": "Mellat",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.688,
                "lon": 51.425
        },
        {
                "name_fa": "مترو حسن آباد",
                "name_en": "Hasan Abad",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.686,
                "lon": 51.411
        },
        {
                "name_fa": "مترو دانشگاه امام علی",
                "name_en": "Imam Ali Univ",
                "line": "مترو خط ۲ و ۳",
                "type": "metro",
                "lat": 35.685,
                "lon": 51.405
        },
        {
                "name_fa": "مترو میدان حر",
                "name_en": "Meydan Horr",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.687,
                "lon": 51.393
        },
        {
                "name_fa": "مترو شهید نواب صفوی",
                "name_en": "Navvab-e Safavi",
                "line": "مترو خط ۲ و ۷",
                "type": "metro",
                "lat": 35.689,
                "lon": 51.382
        },
        {
                "name_fa": "مترو شادمان",
                "name_en": "Shadman",
                "line": "مترو خط ۲ و ۴",
                "type": "metro",
                "lat": 35.698,
                "lon": 51.371
        },
        {
                "name_fa": "مترو دانشگاه شریف",
                "name_en": "Sharif Univ",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.701,
                "lon": 51.352
        },
        {
                "name_fa": "مترو طرشت",
                "name_en": "Tarasht",
                "line": "مترو خط ۲",
                "type": "metro",
                "lat": 35.704,
                "lon": 51.341
        },
        {
                "name_fa": "مترو تهران (صادقیه)",
                "name_en": "Tehran (Sadeghieh)",
                "line": "مترو خط ۲ و ۵",
                "type": "metro",
                "lat": 35.72,
                "lon": 51.332
        },
        {
                "name_fa": "مترو قائم",
                "name_en": "Ghaem",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.798,
                "lon": 51.505
        },
        {
                "name_fa": "مترو شهید محلاتی",
                "name_en": "Shahid Mahallati",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.795,
                "lon": 51.494
        },
        {
                "name_fa": "مترو نوبنیاد",
                "name_en": "Nobonyad",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.79,
                "lon": 51.478
        },
        {
                "name_fa": "مترو حسین آباد",
                "name_en": "Hossein Abad",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.776,
                "lon": 51.475
        },
        {
                "name_fa": "مترو میدان هروی",
                "name_en": "Meydan Heravi",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.768,
                "lon": 51.473
        },
        {
                "name_fa": "مترو شهید زین‌الدین",
                "name_en": "Shahid Zeinoddin",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.758,
                "lon": 51.465
        },
        {
                "name_fa": "مترو خواجه عبدالله انصاری",
                "name_en": "Khajeh Abdollah",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.748,
                "lon": 51.455
        },
        {
                "name_fa": "مترو شهید صیاد شیرازی",
                "name_en": "Sayyad Shirazi",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.742,
                "lon": 51.451
        },
        {
                "name_fa": "مترو شهید قدوسی",
                "name_en": "Shahid Ghodousi",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.735,
                "lon": 51.445
        },
        {
                "name_fa": "مترو سهروردی",
                "name_en": "Sohrawardi",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.73,
                "lon": 51.439
        },
        {
                "name_fa": "مترو میرزای شیرازی",
                "name_en": "Mirzaye Shirazi",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.7271,
                "lon": 51.4147
        },
        {
                "name_fa": "مترو میدان جهاد",
                "name_en": "Meydan Jahad",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.7196,
                "lon": 51.4082
        },
        {
                "name_fa": "مترو میدان ولیعصر",
                "name_en": "Valiasr Sq",
                "line": "مترو خط ۳ و ۶",
                "type": "metro",
                "lat": 35.7115655,
                "lon": 51.4070003
        },
        {
                "name_fa": "مترو ولیعصر (تئاتر شهر، چهارراه ولیعصر)",
                "name_en": "Teatr-e Shahr (Vali Asr Metro)",
                "line": "مترو خط ۳ و ۴",
                "type": "metro",
                "lat": 35.7012551,
                "lon": 51.4052694
        },
        {
                "name_fa": "مترو منیریه",
                "name_en": "Moniriyeh",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.682,
                "lon": 51.401
        },
        {
                "name_fa": "مترو مهدیه",
                "name_en": "Mahdieh",
                "line": "مترو خط ۳ و ۷",
                "type": "metro",
                "lat": 35.67,
                "lon": 51.398
        },
        {
                "name_fa": "مترو راه‌آهن",
                "name_en": "Rahahan",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.66,
                "lon": 51.396
        },
        {
                "name_fa": "مترو جوادیه",
                "name_en": "Javadiyeh",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.651,
                "lon": 51.388
        },
        {
                "name_fa": "مترو زمزم",
                "name_en": "Zamzam",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.642,
                "lon": 51.378
        },
        {
                "name_fa": "مترو شهرک شریعتی",
                "name_en": "Shahrak-e Shariati",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.632,
                "lon": 51.37
        },
        {
                "name_fa": "مترو عبدل آباد",
                "name_en": "Abdol Abad",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.624,
                "lon": 51.362
        },
        {
                "name_fa": "مترو نعمت آباد",
                "name_en": "Nemat Abad",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.615,
                "lon": 51.352
        },
        {
                "name_fa": "مترو آزادگان",
                "name_en": "Azadegan",
                "line": "مترو خط ۳",
                "type": "metro",
                "lat": 35.605,
                "lon": 51.345
        },
        {
                "name_fa": "مترو شهید کلاهدوز",
                "name_en": "Kolahdooz",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.702,
                "lon": 51.512
        },
        {
                "name_fa": "مترو نیروی هوایی",
                "name_en": "Nirou Havayei",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.7,
                "lon": 51.498
        },
        {
                "name_fa": "مترو نبرد",
                "name_en": "Nabard",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.698,
                "lon": 51.488
        },
        {
                "name_fa": "مترو پیروزی",
                "name_en": "Pirouzi",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.697,
                "lon": 51.476
        },
        {
                "name_fa": "مترو ابن سینا",
                "name_en": "Ibn Sina",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.696,
                "lon": 51.465
        },
        {
                "name_fa": "مترو میدان شهدا",
                "name_en": "Shohada Sq",
                "line": "مترو خط ۴ و ۶",
                "type": "metro",
                "lat": 35.695,
                "lon": 51.452
        },
        {
                "name_fa": "مترو فردوسی",
                "name_en": "Ferdowsi",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.7013,
                "lon": 51.4191
        },
        {
                "name_fa": "مترو میدان انقلاب اسلامی",
                "name_en": "Enqelab Sq",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.7008,
                "lon": 51.3912
        },
        {
                "name_fa": "مترو توحید",
                "name_en": "Towhid",
                "line": "مترو خط ۴ و ۷",
                "type": "metro",
                "lat": 35.701,
                "lon": 51.378
        },
        {
                "name_fa": "مترو استاد معین",
                "name_en": "Ostad Moein",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.698,
                "lon": 51.352
        },
        {
                "name_fa": "مترو میدان آزادی",
                "name_en": "Meydan Azadi",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.699,
                "lon": 51.338
        },
        {
                "name_fa": "مترو بیمه",
                "name_en": "Bimeh",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.703,
                "lon": 51.32
        },
        {
                "name_fa": "مترو شهرک اکباتان",
                "name_en": "Ekbatan",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.71,
                "lon": 51.309
        },
        {
                "name_fa": "مترو ارم سبز",
                "name_en": "Eram-e Sabz",
                "line": "مترو خط ۴ و ۵",
                "type": "metro",
                "lat": 35.72,
                "lon": 51.305
        },
        {
                "name_fa": "مترو علامه جعفری",
                "name_en": "Allameh Jafari",
                "line": "مترو خط ۴",
                "type": "metro",
                "lat": 35.728,
                "lon": 51.3
        },
        {
                "name_fa": "مترو کوهسار",
                "name_en": "Kouhsar",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.775,
                "lon": 51.302
        },
        {
                "name_fa": "مترو شهر زیبا",
                "name_en": "Shahr-e Ziba",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.752,
                "lon": 51.304
        },
        {
                "name_fa": "مترو آیت الله کاشانی",
                "name_en": "Kashani",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.736,
                "lon": 51.318
        },
        {
                "name_fa": "مترو شهید ستاری",
                "name_en": "Shahid Sattari",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.736,
                "lon": 51.332
        },
        {
                "name_fa": "مترو یادگار امام",
                "name_en": "Yadegar-e Emam",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.735,
                "lon": 51.348
        },
        {
                "name_fa": "مترو مرزداران",
                "name_en": "Marzdaran",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.732,
                "lon": 51.362
        },
        {
                "name_fa": "مترو شهرک آزمایش",
                "name_en": "Azmayesh",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.728,
                "lon": 51.375
        },
        {
                "name_fa": "مترو دانشگاه تربیت مدرس",
                "name_en": "Tarbiat Modares",
                "line": "مترو خط ۶ و ۷",
                "type": "metro",
                "lat": 35.721,
                "lon": 51.385
        },
        {
                "name_fa": "مترو کارگر",
                "name_en": "Kargar",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.715,
                "lon": 51.39
        },
        {
                "name_fa": "مترو بوستان لاله",
                "name_en": "Laleh Park",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.7101,
                "lon": 51.3918
        },
        {
                "name_fa": "مترو امیرکبیر",
                "name_en": "Amir Kabir",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.688,
                "lon": 51.455
        },
        {
                "name_fa": "مترو شهید رضایی",
                "name_en": "Shahid Rezaei",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.658,
                "lon": 51.458
        },
        {
                "name_fa": "مترو بعثت",
                "name_en": "Besat",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.65,
                "lon": 51.465
        },
        {
                "name_fa": "مترو کیان شهر",
                "name_en": "Kian Shahr",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.642,
                "lon": 51.472
        },
        {
                "name_fa": "مترو دولت آباد",
                "name_en": "Dowlat Abad",
                "line": "مترو خط ۶",
                "type": "metro",
                "lat": 35.632,
                "lon": 51.485
        },
        {
                "name_fa": "مترو میدان کتاب",
                "name_en": "Meydan Ketab",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.786,
                "lon": 51.365
        },
        {
                "name_fa": "مترو شهید دادمان",
                "name_en": "Shahid Dadman",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.772,
                "lon": 51.37
        },
        {
                "name_fa": "مترو میدان صنعت",
                "name_en": "Meydan Sanat",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.754,
                "lon": 51.372
        },
        {
                "name_fa": "مترو برج میلاد تهران",
                "name_en": "Milad Tower",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.742,
                "lon": 51.378
        },
        {
                "name_fa": "مترو بوستان گفتگو",
                "name_en": "Boostan Goftegou",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.731,
                "lon": 51.382
        },
        {
                "name_fa": "مترو مدافعان سلامت",
                "name_en": "Modafean Salamat",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.71,
                "lon": 51.383
        },
        {
                "name_fa": "مترو رودکی",
                "name_en": "Roudaki",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.691,
                "lon": 51.38
        },
        {
                "name_fa": "مترو کمیل",
                "name_en": "Komeil",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.681,
                "lon": 51.382
        },
        {
                "name_fa": "مترو بریانک",
                "name_en": "Beryanak",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.672,
                "lon": 51.385
        },
        {
                "name_fa": "مترو هلال احمر",
                "name_en": "Helal Ahmar",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.665,
                "lon": 51.39
        },
        {
                "name_fa": "مترو میدان محمدیه",
                "name_en": "Meydan Mohammadiyeh",
                "line": "مترو خط ۷ و ۱",
                "type": "metro",
                "lat": 35.672,
                "lon": 51.412
        },
        {
                "name_fa": "مترو میدان قیام",
                "name_en": "Meydan Ghiam",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.671,
                "lon": 51.435
        },
        {
                "name_fa": "مترو آهنگ",
                "name_en": "Ahang",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.665,
                "lon": 51.46
        },
        {
                "name_fa": "مترو بسیج",
                "name_en": "Basij",
                "line": "مترو خط ۷",
                "type": "metro",
                "lat": 35.661,
                "lon": 51.478
        },
        {
                "name_fa": "BRT پایانه شرق (چهارراه تهرانپارس)",
                "name_en": "BRT Tehranpars",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.7305,
                "lon": 51.5335
        },
        {
                "name_fa": "BRT داریوش",
                "name_en": "BRT Dariush",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.729,
                "lon": 51.52
        },
        {
                "name_fa": "BRT خاقانی",
                "name_en": "BRT Khaqani",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.7275,
                "lon": 51.508
        },
        {
                "name_fa": "BRT ابوریحان",
                "name_en": "BRT Aboureyhan",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.726,
                "lon": 51.498
        },
        {
                "name_fa": "BRT آیت (چهارراه تلفنخانه)",
                "name_en": "BRT Ayat",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.7245,
                "lon": 51.488
        },
        {
                "name_fa": "BRT پل",
                "name_en": "BRT Pol",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.722,
                "lon": 51.478
        },
        {
                "name_fa": "BRT وحیدیه",
                "name_en": "BRT Vahidiyeh",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.719,
                "lon": 51.47
        },
        {
                "name_fa": "BRT سبلان",
                "name_en": "BRT Sabalan",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.715,
                "lon": 51.462
        },
        {
                "name_fa": "BRT فرودگاه دوشان‌تپه",
                "name_en": "BRT Foroudgah",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.71,
                "lon": 51.455
        },
        {
                "name_fa": "BRT امام حسین",
                "name_en": "BRT Imam Hossein",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.702,
                "lon": 51.448
        },
        {
                "name_fa": "BRT پل چوبی",
                "name_en": "BRT Pol-e Choubi",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.7015,
                "lon": 51.438
        },
        {
                "name_fa": "BRT پیچ شمیران",
                "name_en": "BRT Pich-e Shemiran",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.7013,
                "lon": 51.431
        },
        {
                "name_fa": "BRT فردوسی",
                "name_en": "BRT Ferdowsi",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.7012,
                "lon": 51.419
        },
        {
                "name_fa": "BRT چهارراه ولیعصر",
                "name_en": "BRT Crossroads Valiasr",
                "line": "خط ۱ و ۷ BRT",
                "type": "brt",
                "lat": 35.7006,
                "lon": 51.4055
        },
        {
                "name_fa": "BRT فلسطین",
                "name_en": "BRT Felestin",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.7009,
                "lon": 51.4002
        },
        {
                "name_fa": "BRT دانشگاه تهران",
                "name_en": "BRT Tehran Univ",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.7008,
                "lon": 51.3955
        },
        {
                "name_fa": "BRT میدان انقلاب",
                "name_en": "BRT Enqelab Sq",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.7007,
                "lon": 51.3908
        },
        {
                "name_fa": "BRT دکتر قریب",
                "name_en": "BRT Gharib",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.7008,
                "lon": 51.385
        },
        {
                "name_fa": "BRT توحید",
                "name_en": "BRT Towhid",
                "line": "خط ۱ و ۴ BRT",
                "type": "brt",
                "lat": 35.7009,
                "lon": 51.378
        },
        {
                "name_fa": "BRT بهبودی",
                "name_en": "BRT Behboudi",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.701,
                "lon": 51.365
        },
        {
                "name_fa": "BRT دانشگاه شریف",
                "name_en": "BRT Sharif Univ",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.701,
                "lon": 51.352
        },
        {
                "name_fa": "BRT استاد معین",
                "name_en": "BRT Ostad Moein",
                "line": "خط ۱ BRT",
                "type": "brt",
                "lat": 35.6985,
                "lon": 51.348
        },
        {
                "name_fa": "BRT پایانه آزادی",
                "name_en": "BRT Azadi Sq",
                "line": "خط ۱ و ۲ و ۱۰ BRT",
                "type": "brt",
                "lat": 35.6995,
                "lon": 51.3375
        },
        {
                "name_fa": "BRT پایانه خاوران",
                "name_en": "BRT Khavaran",
                "line": "خط ۲ و ۳ و ۸ BRT",
                "type": "brt",
                "lat": 35.655,
                "lon": 51.488
        },
        {
                "name_fa": "BRT باسکول",
                "name_en": "BRT Baskoul",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.657,
                "lon": 51.478
        },
        {
                "name_fa": "BRT فرهنگسرای خاوران",
                "name_en": "BRT Farhangsara Khavaran",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.659,
                "lon": 51.46
        },
        {
                "name_fa": "BRT مخبر",
                "name_en": "BRT Mokhber",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.661,
                "lon": 51.444
        },
        {
                "name_fa": "BRT میدان خراسان",
                "name_en": "BRT Khorasan Sq",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.663,
                "lon": 51.432
        },
        {
                "name_fa": "BRT لرزاده",
                "name_en": "BRT Lorzadeh",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.664,
                "lon": 51.426
        },
        {
                "name_fa": "BRT مولوی شرقی",
                "name_en": "BRT Molavi East",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.666,
                "lon": 51.415
        },
        {
                "name_fa": "BRT وحدت اسلامی",
                "name_en": "BRT Vahdat Eslami",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.668,
                "lon": 51.405
        },
        {
                "name_fa": "BRT میدان محمدیه",
                "name_en": "BRT Mohammadiyeh Sq",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.669,
                "lon": 51.4
        },
        {
                "name_fa": "BRT مهدیه",
                "name_en": "BRT Mahdieh",
                "line": "خط ۲ و ۷ BRT",
                "type": "brt",
                "lat": 35.671,
                "lon": 51.39
        },
        {
                "name_fa": "BRT هلال احمر",
                "name_en": "BRT Helal Ahmar",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.675,
                "lon": 51.37
        },
        {
                "name_fa": "BRT امامزاده حسن",
                "name_en": "BRT Emamzadeh Hasan",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.678,
                "lon": 51.36
        },
        {
                "name_fa": "BRT سه راه آذری",
                "name_en": "BRT Azari",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.68,
                "lon": 51.352
        },
        {
                "name_fa": "BRT پایانه فتح",
                "name_en": "BRT Fath",
                "line": "خط ۲ BRT",
                "type": "brt",
                "lat": 35.688,
                "lon": 51.345
        },
        {
                "name_fa": "BRT اتابک",
                "name_en": "BRT Atabak",
                "line": "خط ۳ BRT",
                "type": "brt",
                "lat": 35.665,
                "lon": 51.485
        },
        {
                "name_fa": "BRT شهید محلاتی",
                "name_en": "BRT Mahallati",
                "line": "خط ۳ BRT",
                "type": "brt",
                "lat": 35.675,
                "lon": 51.482
        },
        {
                "name_fa": "BRT آهنگ",
                "name_en": "BRT Ahang",
                "line": "خط ۳ BRT",
                "type": "brt",
                "lat": 35.685,
                "lon": 51.48
        },
        {
                "name_fa": "BRT میدان بسیج",
                "name_en": "BRT Basij Sq",
                "line": "خط ۳ BRT",
                "type": "brt",
                "lat": 35.692,
                "lon": 51.478
        },
        {
                "name_fa": "BRT پیروزی",
                "name_en": "BRT Pirouzi",
                "line": "خط ۳ BRT",
                "type": "brt",
                "lat": 35.705,
                "lon": 51.485
        },
        {
                "name_fa": "BRT دوشان تپه",
                "name_en": "BRT Doushan Tappeh",
                "line": "خط ۳ BRT",
                "type": "brt",
                "lat": 35.712,
                "lon": 51.488
        },
        {
                "name_fa": "BRT میدان کلاهدوز",
                "name_en": "BRT Kolahdooz Sq",
                "line": "خط ۳ BRT",
                "type": "brt",
                "lat": 35.718,
                "lon": 51.492
        },
        {
                "name_fa": "BRT امامت",
                "name_en": "BRT Emamat",
                "line": "خط ۳ BRT",
                "type": "brt",
                "lat": 35.723,
                "lon": 51.495
        },
        {
                "name_fa": "BRT میدان نبوت (هفت‌حوض)",
                "name_en": "BRT Haft Howz",
                "line": "خط ۳ BRT",
                "type": "brt",
                "lat": 35.731,
                "lon": 51.501
        },
        {
                "name_fa": "BRT پایانه علم و صنعت",
                "name_en": "BRT Elm-o-Sanat",
                "line": "خط ۳ و ۵ BRT",
                "type": "brt",
                "lat": 35.7315,
                "lon": 51.5035
        },
        {
                "name_fa": "BRT پایانه جنوب",
                "name_en": "BRT Terminal Jonoob",
                "line": "خط ۴ و ۸ BRT",
                "type": "brt",
                "lat": 35.643,
                "lon": 51.4188
        },
        {
                "name_fa": "BRT میدان حق‌شناس",
                "name_en": "BRT Hagh Shenas",
                "line": "خط ۴ BRT",
                "type": "brt",
                "lat": 35.67,
                "lon": 51.385
        },
        {
                "name_fa": "BRT نواب - صفوی",
                "name_en": "BRT Navvab Safavi",
                "line": "خط ۴ BRT",
                "type": "brt",
                "lat": 35.688,
                "lon": 51.381
        },
        {
                "name_fa": "BRT میدان جمهوری",
                "name_en": "BRT Jomhouri Sq",
                "line": "خط ۴ BRT",
                "type": "brt",
                "lat": 35.692,
                "lon": 51.384
        },
        {
                "name_fa": "BRT باقرخان",
                "name_en": "BRT Baqer Khan",
                "line": "خط ۴ BRT",
                "type": "brt",
                "lat": 35.706,
                "lon": 51.385
        },
        {
                "name_fa": "BRT پل نصر (گیشا)",
                "name_en": "BRT Pol-e Nasr",
                "line": "خط ۴ BRT",
                "type": "brt",
                "lat": 35.722,
                "lon": 51.383
        },
        {
                "name_fa": "BRT جلال آل‌احمد",
                "name_en": "BRT Jalal Al-e Ahmad",
                "line": "خط ۴ BRT",
                "type": "brt",
                "lat": 35.731,
                "lon": 51.382
        },
        {
                "name_fa": "BRT ملاصدرا",
                "name_en": "BRT Molla Sadra",
                "line": "خط ۴ BRT",
                "type": "brt",
                "lat": 35.75,
                "lon": 51.392
        },
        {
                "name_fa": "BRT میدان رسالت",
                "name_en": "BRT Resalat",
                "line": "خط ۳ و ۵ BRT",
                "type": "brt",
                "lat": 35.736,
                "lon": 51.467
        },
        {
                "name_fa": "BRT سیدخندان",
                "name_en": "BRT Seyed Khandan",
                "line": "خط ۵ BRT",
                "type": "brt",
                "lat": 35.742,
                "lon": 51.446
        },
        {
                "name_fa": "BRT شهید قندی",
                "name_en": "BRT Shahid Ghandi",
                "line": "خط ۵ BRT",
                "type": "brt",
                "lat": 35.741,
                "lon": 51.435
        },
        {
                "name_fa": "BRT مصلای امام خمینی",
                "name_en": "BRT Mosalla",
                "line": "خط ۵ BRT",
                "type": "brt",
                "lat": 35.741,
                "lon": 51.4245
        },
        {
                "name_fa": "BRT پایانه بیهقی (میدان آرژانتین)",
                "name_en": "BRT Beyhaqi",
                "line": "خط ۵ BRT",
                "type": "brt",
                "lat": 35.743,
                "lon": 51.418
        },
        {
                "name_fa": "BRT پایانه تجریش",
                "name_en": "BRT Tajrish",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.8055,
                "lon": 51.431
        },
        {
                "name_fa": "BRT پسیان",
                "name_en": "BRT Pesyan",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.798,
                "lon": 51.426
        },
        {
                "name_fa": "BRT محمودیه",
                "name_en": "BRT Mahmoudiyeh",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.794,
                "lon": 51.424
        },
        {
                "name_fa": "BRT باغ فردوس",
                "name_en": "BRT Bagh-e Ferdows",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.79,
                "lon": 51.422
        },
        {
                "name_fa": "BRT پارک‌وی",
                "name_en": "BRT Parkway",
                "line": "خط ۴ و ۷ BRT",
                "type": "brt",
                "lat": 35.786,
                "lon": 51.42
        },
        {
                "name_fa": "BRT امانیه",
                "name_en": "BRT Amaniyeh",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.782,
                "lon": 51.418
        },
        {
                "name_fa": "BRT پارک ملت",
                "name_en": "BRT Mellat Park",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.774,
                "lon": 51.415
        },
        {
                "name_fa": "BRT نیایش",
                "name_en": "BRT Niayesh",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.77,
                "lon": 51.414
        },
        {
                "name_fa": "BRT ظفر",
                "name_en": "BRT Zafar",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.765,
                "lon": 51.412
        },
        {
                "name_fa": "BRT میرداماد",
                "name_en": "BRT Mirdamad",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.76,
                "lon": 51.411
        },
        {
                "name_fa": "BRT میدان ونک",
                "name_en": "BRT Vanak Sq",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.757,
                "lon": 51.41
        },
        {
                "name_fa": "BRT توانیر",
                "name_en": "BRT Tavanir",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.747,
                "lon": 51.412
        },
        {
                "name_fa": "BRT شهید بهشتی",
                "name_en": "BRT Beheshti",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.738,
                "lon": 51.413
        },
        {
                "name_fa": "BRT شهید مطهری",
                "name_en": "BRT Motahari",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.73,
                "lon": 51.412
        },
        {
                "name_fa": "BRT قدس",
                "name_en": "BRT Ghods",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.722,
                "lon": 51.41
        },
        {
                "name_fa": "BRT میدان ولیعصر",
                "name_en": "BRT Valiasr Sq",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.7125,
                "lon": 51.4072
        },
        {
                "name_fa": "BRT دمشق",
                "name_en": "BRT Damashq",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.7065,
                "lon": 51.4063
        },
        {
                "name_fa": "BRT طالقانی",
                "name_en": "BRT Taleghani",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.7038,
                "lon": 51.4059
        },
        {
                "name_fa": "BRT جمهوری",
                "name_en": "BRT Jomhouri",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.694,
                "lon": 51.4045
        },
        {
                "name_fa": "BRT منیریه",
                "name_en": "BRT Moniriyeh",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.678,
                "lon": 51.401
        },
        {
                "name_fa": "BRT مدرس",
                "name_en": "BRT Modares",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.663,
                "lon": 51.397
        },
        {
                "name_fa": "BRT پایانه راه‌آهن",
                "name_en": "BRT Rahahan",
                "line": "خط ۷ BRT",
                "type": "brt",
                "lat": 35.659,
                "lon": 51.3965
        },
        {
                "name_fa": "BRT پایانه لاله",
                "name_en": "BRT Laleh Terminal",
                "line": "خط ۹ BRT",
                "type": "brt",
                "lat": 35.795,
                "lon": 51.512
        },
        {
                "name_fa": "BRT نوبنیاد",
                "name_en": "BRT Nobonyad",
                "line": "خط ۹ BRT",
                "type": "brt",
                "lat": 35.772,
                "lon": 51.475
        },
        {
                "name_fa": "BRT دانشگاه علوم و تحقیقات",
                "name_en": "BRT Oloum Tahghighat",
                "line": "خط ۱۰ BRT",
                "type": "brt",
                "lat": 35.785,
                "lon": 51.315
        },
        {
                "name_fa": "BRT پونک",
                "name_en": "BRT Pounak",
                "line": "خط ۱۰ BRT",
                "type": "brt",
                "lat": 35.76,
                "lon": 51.332
        },
        {
                "name_fa": "BRT تیراژه",
                "name_en": "BRT Tirajeh",
                "line": "خط ۱۰ BRT",
                "type": "brt",
                "lat": 35.75,
                "lon": 51.335
        },
        {
                "name_fa": "BRT صادقیه",
                "name_en": "BRT Sadeghiyeh",
                "line": "خط ۱۰ BRT",
                "type": "brt",
                "lat": 35.725,
                "lon": 51.336
        },
        {
                "name_fa": "BRT پایانه آزادگان",
                "name_en": "BRT Azadegan Terminal",
                "line": "خط ۱۰ BRT",
                "type": "brt",
                "lat": 35.625,
                "lon": 51.345
        }
]


@router.post('/stations/{station_id}/points/{point_id}/capture-google')
async def capture_google(station_id: str, point_id: str, request: Request, body: GoogleCaptureRequest | None = None):
    service = services(request)
    active_station(service, station_id)
    point = service.registry.point(station_id, point_id)
    body = body or GoogleCaptureRequest()
    if body.panorama_360:
        raise HTTPException(422, 'برای ثبت نماهای جهت‌دار، گزینهٔ دریافت چهار جهت را انتخاب کنید.')

    lat, lon = point['latitude'], point['longitude']
    pano = point.get('checked_google_panorama_id')
    panorama_args = {'panorama_id': pano} if pano else {}
    if body.cardinal_directions:
        shots, metadata = await capture_google_cardinal_directions(lat, lon, **panorama_args)
        expected = (0, 90, 180, 270)
    else:
        content, metadata = await capture_google_streetview(lat, lon, heading=body.heading, **panorama_args)
        shots = [dict(metadata, image_bytes=content)] if content else []
        expected = (body.heading,)
    if not shots:
        raise HTTPException(502, metadata.get('error') or 'مرورگر تصویری از Google Street View دریافت نکرد.')
    current = service.registry.point(station_id, point_id)
    if (lat, lon, pano) != (current['latitude'], current['longitude'], current.get('checked_google_panorama_id')):
        raise HTTPException(409, 'موقعیت یا نمای انتخابی در زمان دریافت تغییر کرد. دریافت را دوباره اجرا کنید.')

    source = 'GOOGLE_STREETVIEW'
    registered, failed = [], []
    attempted = {shot['heading'] for shot in shots}
    for heading in expected:
        if heading not in attempted:
            failed.append({'heading': heading, 'reason': 'تصویر این جهت از گوگل دریافت نشد.'})
    duplicate = False
    for shot in shots:
        heading = shot['heading']
        try:
            image, duplicate = service.register(
                shot['image_bytes'], point, source, heading, shot['source_url'],
                shot.get('image_latitude', lat), shot.get('image_longitude', lon),
                shot.get('attribution', 'Google Street View'), 'Google Street View (browser capture)',
                shot.get('captured_at'), shot.get('panorama_id'),
                camera_location_source='google_viewer' if 'image_latitude' in shot else 'sample_point',
            )
            registered.append(image)
        except ValueError as error:
            failed.append({'heading': heading, 'reason': str(error)})
    if not registered:
        raise HTTPException(422, ' '.join(dict.fromkeys(item['reason'] for item in failed)))
    if not body.cardinal_directions:
        return {'status': 'ok', 'image': registered[0], 'duplicate': duplicate}
    return {'status': 'partial' if failed else 'ok', 'images': registered, 'failed': failed}
