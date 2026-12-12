"""Server-side settings. Secrets are never sent to templates or API responses."""
import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env', override=False)


def resolve_stations_path() -> Path:
    """Resolve stations path, preferring the modular stations/ directory if present."""
    env_val = os.getenv('STATIONS_FILE', '').strip()
    if env_val:
        p = Path(env_val)
        if not p.is_absolute():
            p = ROOT / p
        if p.is_dir():
            return p
        if p.name == 'stations.json' and (ROOT / 'stations').is_dir():
            return ROOT / 'stations'
        if p.exists():
            return p
    stations_dir = ROOT / 'stations'
    if stations_dir.is_dir():
        return stations_dir
    return ROOT / 'config/stations.json'


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: ROOT / os.getenv('DATA_DIR', 'data/runtime'))
    stations_file: Path = field(default_factory=resolve_stations_path)
    google_api_key: str = field(default_factory=lambda: os.getenv('GOOGLE_MAPS_API_KEY', ''))
    google_download: bool = field(default_factory=lambda: os.getenv('GOOGLE_IMAGE_DOWNLOAD_ENABLED', 'false').lower() == 'true')
    remote_hosts: tuple = field(default_factory=lambda: tuple(h.strip().lower() for h in os.getenv('REMOTE_IMAGE_ALLOWED_HOSTS', '').split(',') if h.strip()))
    timeout: float = field(default_factory=lambda: float(os.getenv('HTTP_TIMEOUT_SECONDS', '20')))
    max_upload_bytes: int = field(default_factory=lambda: int(os.getenv('MAX_UPLOAD_MB', '15')) * 1024 * 1024)
    min_image_dimension: int = field(default_factory=lambda: int(os.getenv('MIN_IMAGE_DIMENSION', '320')))
    max_offset_meters: float = field(default_factory=lambda: float(os.getenv('MAX_IMAGE_OFFSET_METERS', '35')))
    ai_backend: str = field(default_factory=lambda: os.getenv('AI_BACKEND', 'disabled'))
    gemini_api_key: str = field(default_factory=lambda: os.getenv('GEMINI_API_KEY', ''))
    gemini_model: str = field(default_factory=lambda: os.getenv('GEMINI_MODEL', ''))
    ollama_host: str = field(default_factory=lambda: os.getenv('OLLAMA_HOST', 'http://localhost:11434'))
    ollama_model: str = field(default_factory=lambda: os.getenv('OLLAMA_MODEL', ''))
    ai_timeout: float = field(default_factory=lambda: float(os.getenv('AI_TIMEOUT_SECONDS', '120')))
    ai_temperature: float = field(default_factory=lambda: float(os.getenv('AI_TEMPERATURE', '0')))

    @property
    def upload_dir(self):
        return self.data_dir / 'uploads'


settings = Settings()
