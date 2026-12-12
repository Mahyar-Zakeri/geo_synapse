"""Real vision requests and immutable provenance for prompt comparisons."""
import base64
import hashlib
import json
import re
from uuid import uuid4
import requests
from app.models.evaluation import EvaluationOutput, LEGACY_PROMPT_LEVELS, PROMPT_LEVELS
from app.prompts.base_prompt import BASE_PROMPT_SYSTEM
from app.prompts.expert_prompt import EXPERT_PROMPT_SYSTEM
from app.prompts.guided_prompt import GUIDED_PROMPT_SYSTEM
from app.prompts.rubrics import INDICES_METADATA
from app.repository import now
from app.services.remote_imagery_service import ProviderError

PROMPTS = {'BASE': BASE_PROMPT_SYSTEM, 'GUIDED': GUIDED_PROMPT_SYSTEM, 'EXPERT': EXPERT_PROMPT_SYSTEM}
OLLAMA_OPTIONS = {'seed': 42, 'num_ctx': 6144, 'num_predict': 2600, 'repeat_penalty': 1.12}
MODEL_SCHEMA = EvaluationOutput.model_json_schema()
rating = MODEL_SCHEMA['$defs']['IndexRating']
reason = dict(rating['properties']['reason'], maxLength=200)
MODEL_SCHEMA['$defs']['IndexRating'] = {
    'anyOf': [
        dict(rating, properties={'score': score, 'is_judgeable': {'const': judgeable}, 'reason': reason})
        for judgeable, score in (
            (True, {'type': 'integer', 'minimum': 1, 'maximum': 5}),
            (False, {'type': 'null'}),
        )
    ],
}
MODEL_SCHEMA['properties']['visual_evidence_summary']['maxLength'] = 240


def ollama_identity(settings):
    host = settings.ollama_host.rstrip('/')
    if not settings.ollama_model:
        raise ValueError('نام مدل بینایی Ollama در .env تنظیم نشده است.')
    tag = settings.ollama_model if ':' in settings.ollama_model.rsplit('/', 1)[-1] else settings.ollama_model + ':latest'
    tags = requests.get(host + '/api/tags', timeout=min(settings.ai_timeout, 15))
    tags.raise_for_status()
    model = next((model for model in tags.json()['models'] if model.get('name') == tag), None)
    if not model or not model.get('digest'):
        raise ValueError('مدل انتخابی هنوز در Ollama محلی بارگیری نشده است.')
    runtime = requests.get(host + '/api/version', timeout=min(settings.ai_timeout, 15))
    runtime.raise_for_status()
    return {'model_digest': model['digest'], 'provider_version': runtime.json()['version']}


def evaluate(content, prompt_type, settings):
    prompt = PROMPTS[prompt_type]
    encoded = base64.b64encode(content).decode('ascii')
    if settings.ai_backend == 'gemini':
        if not settings.gemini_api_key or not settings.gemini_model:
            raise ValueError('کلید و نام مدل Gemini در .env تنظیم نشده است.')
        response = requests.post(
            f'https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent',
            headers={'x-goog-api-key': settings.gemini_api_key},
            json={'contents': [{'parts': [{'text': prompt}, {'inline_data': {'mime_type': 'image/jpeg', 'data': encoded}}]}],
                  'generationConfig': {'response_mime_type': 'application/json', 'temperature': settings.ai_temperature}},
            timeout=settings.ai_timeout)
        response.raise_for_status()
        body = response.json()
        text = body['candidates'][0]['content']['parts'][0]['text']
        version = body.get('modelVersion', settings.gemini_model)
    elif settings.ai_backend == 'ollama':
        if not settings.ollama_model:
            raise ValueError('نام مدل بینایی Ollama در .env تنظیم نشده است.')
        response = requests.post(settings.ollama_host.rstrip('/') + '/api/generate', json={
            'model': settings.ollama_model, 'prompt': prompt, 'images': [encoded], 'stream': False,
            'format': MODEL_SCHEMA,
            'options': {**OLLAMA_OPTIONS, 'temperature': settings.ai_temperature}}, timeout=settings.ai_timeout)
        response.raise_for_status()
        body = response.json()
        text, version = body['response'], body.get('model', settings.ollama_model)
        if body.get('done_reason') == 'length':
            raise ProviderError('مدل به سقف طول پاسخ رسید. نتایج این اجرا ذخیره نشد.')
    else:
        raise ValueError('مدل غیرفعال است. AI_BACKEND و نام مدل را در .env تنظیم کنید.')
    try:
        output = EvaluationOutput.model_validate_json(text).model_dump()
    except ValueError:
        raise ProviderError('خروجی مدل با ساختار امتیازدهی سازگار نبود. نتایج این اجرا ذخیره نشد.') from None
    descriptions = [output['visual_evidence_summary'], *(output[key]['reason'] for key in INDICES_METADATA)]
    if any(not re.search(r'[ؠ-غف-يپچژکگی]', part) or re.search(r'[A-Za-z�]', part) for part in descriptions):
        raise ProviderError('مدل بخشی از توضیحات را به فارسی برنگرداند. نتایج این اجرا ذخیره نشد.')
    return output, version


def evaluate_pair(image, repo, settings):
    return evaluate_prompts(image, repo, settings, LEGACY_PROMPT_LEVELS)


def evaluate_prompts(image, repo, settings, levels=PROMPT_LEVELS):
    if image['review_status'] != 'ACCEPTED':
        raise ValueError('تصویر پیش از ارزیابی باید در کنترل کیفیت پذیرفته شود.')
    path = settings.upload_dir / image['file_name']
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != image['stored_sha256']:
        raise ValueError('فایل تصویر از زمان ثبت تغییر کرده است؛ ارزیابی متوقف شد.')
    run_id = 'RUN_' + uuid4().hex
    config = dict(backend=settings.ai_backend, model=settings.gemini_model if settings.ai_backend == 'gemini' else settings.ollama_model,
        temperature=settings.ai_temperature, seed=42 if settings.ai_backend == 'ollama' else None,
        schema_hash=hashlib.sha256(json.dumps(MODEL_SCHEMA if settings.ai_backend == 'ollama' else EvaluationOutput.model_json_schema(),sort_keys=True).encode()).hexdigest(),
        prompt_hashes={level: hashlib.sha256(PROMPTS[level].encode()).hexdigest() for level in levels})
    if settings.ai_backend == 'ollama':
        config.update(ollama_identity(settings), options=OLLAMA_OPTIONS)
    records = []
    level_names = {'BASE': 'ساده', 'GUIDED': 'متوسط', 'EXPERT': 'پیشرفته'}
    for prompt_type in levels:
        try:
            output, version = evaluate(content, prompt_type, settings)
        except ProviderError as error:
            raise ProviderError(f'پرامپت {level_names[prompt_type]} — {error}') from None
        records.append(dict(output, image_id=image['image_id'], evaluator_type='MLLM_' + prompt_type,
            evaluator_id=settings.ai_backend, run_id=run_id, run_config=config,
            model_version=version, prompt_text=PROMPTS[prompt_type], image_sha256=image['stored_sha256'],
            dataset_split=image['dataset_split'], created_at=now()))
    if len({record['model_version'] for record in records}) != 1:
        raise ValueError('نسخهٔ مدل میان پرامپت‌ها تغییر کرد. نتایج ذخیره نشد.')
    if settings.ai_backend == 'ollama' and any(config[key] != value for key, value in ollama_identity(settings).items()):
        raise ValueError('نسخه مدل یا Ollama در زمان اجرا تغییر کرد؛ نتایج ذخیره نشد.')
    config['resolved_model_version'] = records[0]['model_version']
    config_id = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    for record in records:
        record['experiment_id'] = config_id
    repo.add_evaluations(records)
    return records
