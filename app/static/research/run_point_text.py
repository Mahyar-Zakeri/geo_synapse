"""Describe each reviewed sample point at three prompt levels using Ollama."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import time
from zipfile import ZipFile

import requests


LEVELS = ('BASE', 'GUIDED', 'EXPERT')
OLLAMA_URL = 'http://127.0.0.1:11434'
OPTIONS = {'seed': 42, 'temperature': 0, 'num_ctx': 8192, 'num_predict': 1024, 'repeat_penalty': 1.12}
RETRY_TOKENS = 1536
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
CRITERIA = {
    'physical': ('effective_sidewalk_width', 'route_continuity', 'physical_obstacles',
                 'surface_quality', 'crossing_conditions'),
    'visual': ('vegetation_greenery', 'route_legibility', 'visual_enclosure', 'visual_clutter'),
}
RECOMMENDATION_RULES = (
    'Use the response schema as the complete field list even if the ZIP lists fewer fields. '
    'Keep the description and observation limits '
    'separate from recommendations. Keep the description brief and write each action and its reason together '
    'in one short Persian sentence. For each category, give at most one action for a visible, specific sidewalk '
    'issue. Use physical for clear width, continuity, physical obstacles, surface condition or pedestrian '
    'crossings. Use visual for vegetation, route legibility, visual enclosure or visual clutter. Link each action '
    'to the view that supports it and include that view in evidence_refs. If a category lacks visible evidence '
    'for an improvement, return an empty array for it. Never assume a hidden defect or invent a measurement. '
    'If there are no usable views, explain the observation limit in unjudgeable_fa.'
)
RETRY_INSTRUCTIONS = (
    'Keep the output concise. Return the complete JSON object. Cite a valid input view for visible claims, '
    'or explicitly state why the sidewalk cannot be judged. Leave unsupported recommendations empty.'
)
LEGACY_BUNDLE_CONTEXT = {
    'default_target': 'The sidewalk at the sample point, if clearly identifiable in the views',
    'view': '{ref} - camera heading {heading} degrees',
    'instructions': 'Write both text fields in Persian script.\nTarget: {target}\nViews in input order:\n{views}',
}

PERSIAN_LETTERS = re.compile(r'[\u0621-\u064a\u067e\u0686\u0698\u06a9\u06af\u06cc]')
LATIN_LETTERS = re.compile(r'[A-Za-z]')


class ModelResponseError(ValueError):
    def __init__(self, message, raw_response):
        super().__init__(message)
        self.raw_response = raw_response


def digest(content):
    return hashlib.sha256(content).hexdigest()


def model_identity(model):
    tags = requests.get(OLLAMA_URL + '/api/tags', timeout=10)
    tags.raise_for_status()
    installed = next((item for item in tags.json()['models'] if item['name'] == model), None)
    if installed is None:
        raise ValueError(f'Model {model} is not installed in this Ollama runtime.')
    version = requests.get(OLLAMA_URL + '/api/version', timeout=10)
    version.raise_for_status()
    return {'name': model, 'digest': installed['digest'], 'ollama_version': version.json()['version']}


def describe(point, prompt, rules, context, refs, images, model, options=OPTIONS, retry=False):
    recommendation_properties = {
        category: {'type': 'array', 'maxItems': 1, 'items': {
            'type': 'object',
            'properties': {
                'criterion': {'type': 'string', 'enum': list(criteria)},
                'text_fa': {'type': 'string', 'minLength': 1},
                'evidence_ref': {'type': 'string', 'enum': list(refs)},
            },
            'required': ['criterion', 'text_fa', 'evidence_ref'],
            'additionalProperties': False,
        }} for category, criteria in CRITERIA.items()
    }
    schema = {
        'type': 'object',
        'properties': {
            'description_fa': {'type': 'string', 'minLength': 1},
            'evidence_refs': {'type': 'array', 'items': {'type': 'string', 'enum': list(refs)}},
            'unjudgeable_fa': {'type': 'string'},
            'recommendations': {
                'type': 'object', 'properties': recommendation_properties,
                'required': list(CRITERIA), 'additionalProperties': False,
            },
        },
        'required': ['description_fa', 'evidence_refs', 'unjudgeable_fa', 'recommendations'],
        'additionalProperties': False,
    }
    views = '\n'.join(context['view'].format(
        ref=ref, heading=view['azimuth_heading'],
        direction=context.get('directions', {}).get(format(view['azimuth_heading'], 'g'), ''),
    ) for ref, view in refs.items())
    target = point['target_sidewalk'] or context['default_target']
    instructions = context['instructions'].format(target=target, views=views)
    if retry:
        instructions += f'\n\n{RETRY_INSTRUCTIONS}'
    response = requests.post(OLLAMA_URL + '/api/generate', json={
        'model': model, 'stream': False, 'keep_alive': '2m', 'format': schema, 'images': images,
        'options': options,
        'prompt': f"{prompt}\n\n{rules}\n\n{instructions}\n\n{RECOMMENDATION_RULES}",
    }, timeout=(10, 360))
    response.raise_for_status()
    body = response.json()
    raw_response = body.get('response')
    if not isinstance(raw_response, str):
        raise ValueError('Ollama returned no response text.')
    if body.get('done_reason') == 'length':
        raise ModelResponseError('The model response was cut off.', raw_response)
    try:
        result = json.loads(raw_response)
    except json.JSONDecodeError as error:
        raise ModelResponseError('The model did not return valid JSON.', raw_response) from error
    if not isinstance(result, dict) or result.keys() != schema['properties'].keys():
        raise ModelResponseError('The model response does not match the JSON schema.', raw_response)
    def persian_text(value, required=True):
        if not isinstance(value, str):
            raise ModelResponseError('The model must return text for all narrative fields.', raw_response)
        value = value.strip()
        if value or required:
            persian_count = len(PERSIAN_LETTERS.findall(value))
            latin_count = len(LATIN_LETTERS.findall(value))
            if not persian_count or 2 * latin_count > persian_count or '\ufffd' in value:
                raise ModelResponseError('The model did not return complete text in Persian script.', raw_response)
        return value

    result['description_fa'] = persian_text(result['description_fa'])
    result['unjudgeable_fa'] = persian_text(result['unjudgeable_fa'], required=False)
    used = result.pop('evidence_refs')
    if not isinstance(used, list) or any(not isinstance(ref, str) or ref not in refs for ref in used):
        raise ModelResponseError('The model cited an unknown image reference.', raw_response)
    if not used and not result['unjudgeable_fa']:
        raise ModelResponseError('The model must cite a view or explain the limits of what is visible.', raw_response)
    result['evidence_image_ids'] = [refs[ref]['image_id'] for ref in dict.fromkeys(used)]
    recommendations = result['recommendations']
    if not isinstance(recommendations, dict) or recommendations.keys() != CRITERIA.keys():
        raise ModelResponseError('The model did not provide both recommendation categories.', raw_response)
    for category, items in recommendations.items():
        if not isinstance(items, list) or len(items) > 1:
            raise ModelResponseError('The model must provide at most one recommendation per category.', raw_response)
        for item in items:
            if (not isinstance(item, dict) or item.keys() != {'criterion', 'text_fa', 'evidence_ref'}
                    or item['criterion'] not in CRITERIA[category] or item['evidence_ref'] not in used):
                raise ModelResponseError('A recommendation has an invalid criterion or missing evidence.', raw_response)
            item['text_fa'] = persian_text(item['text_fa'])
            item['evidence_image_id'] = refs[item.pop('evidence_ref')]['image_id']
    return result


def describe_with_retry(*args):
    for attempt in range(2):
        try:
            options = {**OPTIONS, 'num_predict': RETRY_TOKENS} if attempt else OPTIONS
            result = describe(*args, options=options, retry=bool(attempt))
            result['attempt'] = attempt + 1
            return result
        except (ModelResponseError, requests.ConnectionError, requests.Timeout, requests.HTTPError) as error:
            if attempt or (isinstance(error, requests.HTTPError)
                           and error.response.status_code not in RETRYABLE_STATUS):
                raise
            print(f'  Retrying prompt: {error}', flush=True)
            if isinstance(error, requests.RequestException):
                time.sleep(2)


def run(bundle, output, model, limit=None):
    output = Path(output)
    with ZipFile(bundle) as archive:
        raw = archive.read('manifest.json')
        manifest = json.loads(raw)
        if manifest.get('schema_version') != 1 or set(manifest.get('prompts', {})) != set(LEVELS):
            raise ValueError('Unsupported bundle version or missing prompt levels.')
        points = manifest['points']
        point_ids = [point['point_id'] for point in points]
        if not points or len(point_ids) != len(set(point_ids)):
            raise ValueError('The bundle must have a nonempty list of unique point IDs.')
        context = manifest.get('prompt_context', LEGACY_BUNDLE_CONTEXT)
        identity = {'manifest_sha256': digest(raw), 'model': model_identity(model), 'options': OPTIONS,
                    'recommendation_rules': RECOMMENDATION_RULES, 'criteria': {
                        category: list(criteria) for category, criteria in CRITERIA.items()},
                    'retry_instructions': RETRY_INSTRUCTIONS, 'retry_num_predict': RETRY_TOKENS}
        if 'prompt_context' not in manifest:
            identity['legacy_bundle_context'] = digest(json.dumps(context, sort_keys=True).encode('utf-8'))
        if output.exists():
            document = json.loads(output.read_text(encoding='utf-8'))
            if document.get('run') != identity:
                raise ValueError('The bundle, prompt context, or model differs from the previous run. Choose a new output filename.')
        else:
            document = {'schema_version': 1, 'station_id': manifest['station_id'], 'run': identity,
                        'prompts': manifest['prompts'], 'rules': manifest['rules'], 'prompt_context': context,
                        'points': {}, 'errors': {}}
        document['bundle_point_count'] = len(points)
        document['point_limit'] = limit
        partial = document.setdefault('partial_points', {})

        def save():
            temporary = output.with_suffix('.tmp')
            temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')
            temporary.replace(output)

        print(f'Points in ZIP: {len(points)} | Points requested: {len(points[:limit])}', flush=True)
        for point in points[:limit]:
            point_id = point['point_id']
            if point_id in document['points']:
                continue
            active_level = None
            checkpoint = partial.setdefault(point_id, {**point, 'texts': {}})
            texts = checkpoint['texts']
            connection_lost = False
            try:
                refs = {f'V{index}': view for index, view in enumerate(point['views'], 1)}
                if not refs:
                    raise ValueError('This point has no images in the bundle.')
                images = []
                for view in refs.values():
                    content = archive.read(view['path'])
                    if digest(content) != view['sha256']:
                        raise ValueError(f"Image {view['image_id']} does not match its checksum in the manifest.")
                    images.append(base64.b64encode(content).decode('ascii'))
                for active_level in LEVELS:
                    if active_level in texts:
                        continue
                    print(f'{point_id}: running {active_level}.', flush=True)
                    texts[active_level] = describe_with_retry(
                        point, manifest['prompts'][active_level], manifest['rules'], context, refs, images, model)
                    document['errors'].pop(point_id, None)
                    save()
            except (ValueError, KeyError, TypeError, requests.RequestException) as error:
                entry = {'prompt_level': active_level, 'detail': str(error)}
                if isinstance(error, ModelResponseError):
                    entry['raw_response'] = error.raw_response
                if isinstance(error, requests.RequestException):
                    entry['kind'] = 'ollama_request'
                connection_lost = isinstance(error, requests.ConnectionError)
                document['errors'][point_id] = entry
                print(f'{point_id}: {error}', flush=True)
            else:
                document['points'][point_id] = partial.pop(point_id)
                document['errors'].pop(point_id, None)
                print(f'{point_id}: saved descriptions for all three prompt levels.', flush=True)
            save()
            if connection_lost:
                print('Ollama is unreachable. Start it again and rerun with the same ZIP and output to resume.', flush=True)
                break
    print(f"Completed points: {len(document['points'])} | Points with errors: {len(document['errors'])}", flush=True)
    return document


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path)
    parser.add_argument('--output', type=Path, default=Path('point-text-results-v3.json'))
    parser.add_argument('--model', default='qwen3-vl:8b-instruct')
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('--limit must be positive')
    run(args.bundle, args.output, args.model, args.limit)
