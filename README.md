# GeoSynapse

GeoSynapse is a research platform for studying pedestrian conditions around public transport stations. It brings maps, street-level imagery, human assessments, and vision-language model experiments together so researchers can investigate walking environments and compare model results with independent human judgments.

The application interface and research prompts are in Persian. The default study focuses on Valiasr Metro (Teatr-e Shahr) in Tehran; other station definitions and historical pilot data are also included.

## What the project does

- Displays transit stations, walking segments, and sampling points on a map, with tools to add and review points.
- Captures four directional views from the public Google Street View viewer or registers other imagery with location, heading, attribution, and review information.
- Tracks image quality, duplicate panoramas, coverage, and dataset splits for pilot and validation work.
- Evaluates accepted images using vision-language models and multiple prompt levels, recording outputs and experiment provenance.
- Provides a separate human rating form and compares assessments using metrics such as MAE, RMSE, and weighted kappa.
- Supports point descriptions through a downloadable Google Colab notebook and exports coverage, research data, and spatial results.

The system supports research and review. Check model observations against imagery and human judgments before drawing conclusions about a location.

## Requirements

- Python 3.12 or later, or Docker and Docker Compose.
- Internet access for dependencies and Street View capture. Playwright's Chromium browser is required for browser-based capture.
- Optional: Ollama and a compatible vision model for local AI evaluation, or Gemini credentials for the Gemini backend. AI is disabled by default.

## Run locally

From the project directory on Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m playwright install --only-shell chromium
Copy-Item .env.example .env
.\.venv\Scripts\python run.py
```

Only copy `.env.example` when you do not already have an `.env` file. On Linux or macOS, use `.venv/bin/python` and copy the example file with `cp .env.example .env`.

Open the [dashboard](http://127.0.0.1:8010/), the [human rating form](http://127.0.0.1:8010/survey), or the [API documentation](http://127.0.0.1:8010/docs).

## Run with Docker

```sh
docker compose up --build -d
docker compose ps
```

By default, Compose exposes the application at `http://127.0.0.1:8010` and reads `.env` if present. The image includes Chromium and checks `/api/health`. Use `docker compose logs -f geoai-platform` to view logs and `docker compose down` to stop the application.

Compose mounts `data/runtime` and `stations`. Run only one application instance against these directories at a time. Back up the entire runtime directory while the application is stopped.

## Configuration

Copy `.env.example` to `.env` and adjust the settings you need. Environment variables already set in your shell take precedence over `.env`.

| Setting | Purpose |
| --- | --- |
| `GEOAI_HOST`, `GEOAI_PORT` | Local server address and port; defaults are `127.0.0.1` and `8010`. |
| `DATA_DIR` | Runtime database and uploads directory; defaults to `data/runtime`. |
| `STATIONS_FILE` | Station definition directory or a legacy JSON file; defaults to `stations`. |
| `GOOGLE_MAPS_API_KEY` | Optional key for Google metadata checks. Four-direction browser capture works without it. |
| `GOOGLE_IMAGE_DOWNLOAD_ENABLED` | Enables the separate official Google API download method when set to `true`. |
| `AI_BACKEND` | `disabled`, `ollama`, or `gemini`. |
| `OLLAMA_HOST`, `OLLAMA_MODEL` | Ollama server URL and model name. |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Credentials and model for the Gemini backend. |
| `AI_TEMPERATURE`, `AI_TIMEOUT_SECONDS` | Model inference settings. |
| `REMOTE_IMAGE_ALLOWED_HOSTS`, `MAX_UPLOAD_MB`, `MIN_IMAGE_DIMENSION` | Remote image and upload restrictions. |

See `.env.example` for the complete list, including HTTP timeouts and the maximum image offset. Keep credentials in `.env`, which Git ignores. When using external imagery or cloud models, check that the intended collection, storage, and processing are permitted.

### Local vision model

Install Ollama, start its server, and pull the pilot model:

```sh
ollama pull qwen3-vl:2b-instruct
```

Set these values in `.env` and restart GeoSynapse:

```dotenv
AI_BACKEND=ollama
OLLAMA_HOST=http://127.0.0.1:11434
OLLAMA_MODEL=qwen3-vl:2b-instruct
AI_TEMPERATURE=0
AI_TIMEOUT_SECONDS=300
```

For an app running in Docker with Ollama on the host, set `OLLAMA_DOCKER_HOST` to an address reachable from the container. Compose defaults to `http://host.docker.internal:11434`; Ollama must listen on an interface the container can reach.

## Research workflow

1. Select a station and inspect its sampling points. Add or adjust points as needed, checking the Street View preview and panorama location.
2. Capture the north, east, south, and west views or register other imagery. Review each image, its provenance and quality, and mark it accepted, rejected, or pending.
3. Assign dataset splits before evaluation. Use a varied pilot to refine prompts, and reserve separate validation images for independent human ratings. Keep related views from the same point or panorama together when splitting data.
4. Run the available prompt-level model evaluations on accepted images. Record the model and experiment settings, and inspect the evidence and unjudgeable responses.
5. Collect independent ratings through the survey and compare human and model results on the same validation images. Export results and use validated experiment selections for spatial analysis.

### Point descriptions in Google Colab

From the evaluation and results area, select points with approved images and download the ZIP bundle, Colab notebook, and runner script. Upload the notebook to [Google Colab](https://colab.research.google.com/), select a GPU runtime, and follow its cells to install and start Ollama, load the bundle and runner, and run the prompts. The notebook defaults to Qwen3-VL 8B Instruct. Download the generated JSON and open it in the dashboard's Colab results viewer. The notebook can resume an existing results file; Google Drive storage can preserve progress between sessions. GPU availability depends on Colab.

## Project layout

```text
app/
  api/          HTTP endpoints
  models/       Data and validation models
  prompts/      Research prompts and scoring rubrics
  services/     Collection, imagery, model, statistics, and spatial logic
  static/       Dashboard assets and Colab resources
  templates/    Dashboard and survey pages
  repository.py SQLite storage
stations/       Station and sampling definitions
data/           Transit data and local runtime storage
docs/           Research and historical pilot documentation
tests/          Research tests and browser smoke test
run.py          Local application entry point
```

The runtime directory is ignored by Git. The repository also includes historical data files; review their contents before sharing or publishing a copy of the project. The [historical pilot notes](docs/VALIASR_PILOT.md) describe earlier work and do not replace the current workflow.

## Tests

After setting up the virtual environment, run the automated tests on Windows:

```powershell
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m playwright install chromium
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python tests/browser_smoke.py
```

The browser smoke test uses an isolated temporary runtime and writes screenshots under `artifacts/streetview-smoke`. On Linux and macOS, use `.venv/bin/python` in the corresponding commands.
