"""Application assembly. Collection, storage and research logic live in services."""
from hashlib import sha256
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from app.config import settings
from app.repository import Repository
from app.services.station_service import StationRegistry
from app.services.collection_service import CollectionService, DuplicateImage
from app.services.point_text_service import POINT_TEXT_PROMPTS, POINT_TEXT_RECOMMENDATION_SUMMARY, POINT_TEXT_RULES
from app.services.remote_imagery_service import ProviderError
from app.prompts.rubrics import INDICES_METADATA
from app.api.routes import router

BASE = Path(__file__).resolve().parent


def create_app(config=settings):
    app = FastAPI(title='پایش کیفیت محیط ایستگاه‌های حمل‌ونقل عمومی',version='2.0.0')
    repo = Repository(config.data_dir)
    repo.archive_legacy(BASE / 'data')
    registry = StationRegistry(config.stations_file, data_dir=config.data_dir)
    for station in registry.stations:
        repo.bind_station(station, registry.base_points(station['station_id']))
    app.state.collection = CollectionService(repo,registry,config)
    app.mount('/static',StaticFiles(directory=BASE/'static'),name='static')
    app.mount('/uploads',StaticFiles(directory=config.upload_dir),name='uploads')
    templates = Jinja2Templates(directory=BASE/'templates')
    asset_versions = {
        name: sha256((BASE / 'static' / name).read_bytes()).hexdigest()[:12]
        for name in ('styles.css', 'dashboard.js', 'research/point-text-colab.ipynb', 'research/run_point_text.py')
    }

    @app.exception_handler(KeyError)
    async def missing(request, error):
        return JSONResponse(status_code=404,content={'detail':'ایستگاه، نقطه یا تصویر پیدا نشد.'})

    @app.exception_handler(ValueError)
    async def invalid(request, error):
        return JSONResponse(status_code=422,content={'detail':str(error)})

    @app.exception_handler(DuplicateImage)
    async def duplicate(request, error):
        return JSONResponse(status_code=409,content={'detail':str(error)})

    @app.exception_handler(ProviderError)
    async def provider(request, error):
        return JSONResponse(status_code=502,content={'detail':str(error)})

    @app.get('/',response_class=HTMLResponse)
    def dashboard(request: Request):
        return templates.TemplateResponse(request=request, name='index.html', context={
            'asset_versions': asset_versions, 'point_text_prompts': POINT_TEXT_PROMPTS,
            'point_text_rules': POINT_TEXT_RULES,
            'point_text_recommendations': POINT_TEXT_RECOMMENDATION_SUMMARY,
        }, headers={'Cache-Control': 'no-cache'})

    @app.get('/survey',response_class=HTMLResponse)
    def survey(request: Request):
        return templates.TemplateResponse(request=request,name='survey.html',context={'indices':INDICES_METADATA})

    app.include_router(router)
    return app


app = create_app()
