"""Progress of the versioned one-station study."""
from collections import Counter, defaultdict

from app.services.remote_imagery_service import SOURCES


def pilot_report(service, station_id):
    station = service.registry.station(station_id)
    if not station.get('pilot'):
        raise KeyError(station_id)

    base_ids = {point['point_id'] for point in service.registry.base_points(station_id)}
    points = [point for point in service.points(station_id) if point['point_id'] in base_ids]
    images = [image for image in service.repo.images(station_id) if image['point_id'] in base_ids]
    accepted = {image['image_id']: image for image in images if image['review_status'] == 'ACCEPTED'}
    validation = {image_id for image_id, image in accepted.items() if image['dataset_split'] == 'validation'}
    runs = defaultdict(dict)
    raters = defaultdict(set)
    for entry in service.repo.evaluations(station_id):
        image_id = entry['image_id']
        group = entry['evaluator_type']
        if image_id in accepted and entry.get('run_id'):
            runs[image_id, entry['run_id']][group] = entry
        if image_id in validation and group in ('CITIZEN', 'URBAN_EXPERT'):
            raters[image_id, group].add(entry['evaluator_id'])

    pairs = [run for run in runs.values() if {'MLLM_BASE', 'MLLM_EXPERT'} <= run.keys()]
    paired = {run['MLLM_BASE']['image_id'] for run in pairs}
    latest_pilot = next((run for run in reversed(pairs) if run['MLLM_BASE']['dataset_split'] == 'pilot'), None)
    latest_scores = None
    if latest_pilot:
        latest_scores = {
            'image_id': latest_pilot['MLLM_BASE']['image_id'],
            'point_id': accepted[latest_pilot['MLLM_BASE']['image_id']]['point_id'],
            'model': latest_pilot['MLLM_BASE'].get('run_config', {}).get('model'),
            'scores': [
                {key: latest_pilot[group][key] for key in ('overall_quality', 'visual_evidence_summary')}
                for group in ('MLLM_BASE', 'MLLM_EXPERT')
            ],
        }
    splits = ('pilot', 'validation', 'main')
    return {
        'station_id': station_id,
        'geometry_status': station['geometry_status'],
        'network_points': len(points),
        'corridors': len(station['corridors']),
        'sampling_step_meters': station['sampling_step_meters'],
        'coverage': {
            source: dict(Counter(point['sources'][source]['status'] for point in points))
            for source in SOURCES
        },
        'images': len(images),
        'images_with_capture_date': sum(bool(image.get('captured_at')) for image in images),
        'pending_review': sum(image['review_status'] == 'PENDING_REVIEW' for image in images),
        'accepted_by_split': {
            split: sum(image['dataset_split'] == split for image in accepted.values()) for split in splits
        },
        'model_pairs_by_split': {
            split: sum(accepted[image_id]['dataset_split'] == split for image_id in paired) for split in splits
        },
        'latest_pilot_pair': latest_scores,
        'validation_images_with_both_groups': sum(
            len(raters[image_id, 'CITIZEN']) == 3 and len(raters[image_id, 'URBAN_EXPERT']) == 3
            for image_id in validation
        ),
    }
