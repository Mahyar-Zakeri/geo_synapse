# GeoSynapse

GeoSynapse is a Persian-language research dashboard for evaluating pedestrian conditions around Tehran transit stations using Google Street View. It records sampling geometry, imagery provenance, image review, paired vision-model outputs, and independent human ratings.

The default study is **Valiasr Metro (Teatr-e Shahr)** at Valiasr and Enghelab. Its map center is `35.7012551, 51.4052694` and its displayed radius is 100 m. Meydan-e Valiasr Metro appears as a separate station in the transit layer. The original sampling points and images remain available under **نقاط ثبت‌شدهٔ قبلی ولیعصر**. [Valiasr Metro station](https://www.openstreetmap.org/node/5162910432)

## Run locally

On Windows with Python 3.12 or later, run the following from the project directory.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m playwright install --only-shell chromium
Copy-Item .env.example .env   # only for a new checkout without .env
.\.venv\Scripts\python run.py
```

On Linux and macOS, use `.venv/bin/python` and copy the environment file with `cp`. Open [the dashboard](http://127.0.0.1:8010/) or the [human rating form](http://127.0.0.1:8010/survey).

`DATA_DIR` contains the SQLite database, custom points, and uploaded images. Back up the entire runtime directory with the app stopped. `STATIONS_FILE` points to a directory of station definitions or a single legacy JSON file.

## Docker

```sh
docker compose up --build -d
docker compose ps
```

Compose binds to `127.0.0.1:8010` by default and reads `.env` when present. The image installs Chromium for Street View capture. The container has a health check on `/api/health`. The `data/runtime` and `stations` directories are mounted so the container and local app see the same data. Run one application instance against these directories at a time. Use `docker compose logs -f geoai-platform` for logs and `docker compose down` to stop it.

## Local vision model

The pilot starts with **Qwen3-VL 2B Instruct** in Ollama. Install Ollama and run `ollama pull qwen3-vl:2b-instruct`. Then set the following values in `.env` and restart the app.

```dotenv
AI_BACKEND=ollama
OLLAMA_HOST=http://127.0.0.1:11434
OLLAMA_MODEL=qwen3-vl:2b-instruct
AI_TEMPERATURE=0
AI_TIMEOUT_SECONDS=300
```

The app submits the same accepted image to three Persian prompt levels and saves their results together. The results page shows separate physical and visual indicator tables. It checks the script of generated explanations before saving a run. For the first three-level pilot run at Teatr-e Shahr, translations are retained separately from the original evidence and scores. Each record identifies the image hash, dataset split, prompt, model, inference options, Ollama version, and model digest. Prompt revisions produce a new experiment ID. The earlier two-prompt endpoint remains available for existing callers. A Gemini backend is also available via `GEMINI_API_KEY` and `GEMINI_MODEL` when authorized for the imagery.

For a Dockerized app using host Ollama, set `OLLAMA_DOCKER_HOST` to a URL reachable by the container. Compose defaults to `http://host.docker.internal:11434`. The Ollama endpoint must be listening on an interface the container can reach.

## Research workflow

1. Open or add a sample point. Click **دریافت ۴ جهت از Google Street View**. Chromium opens the public viewer and retrieves its north, east, south, and west images. This button works without a Google API key.
2. In **گردآوری تصاویر**, open each image and record the approval, rejection, or pending status. The inspector shows the viewer link and flags cases where Google provided only the sample coordinates. The gallery **تصاویر و کنترل کیفیت** shows approved images.
3. In **ارزیابی و نتایج**, export approved views for the selected sample points, run the Colab notebook, and open the resulting JSON in **خروجی پردازش Colab**. The viewer shows point-level descriptions and processing errors. Historical image-level scoring records are still available to the validation and research export.
4. Set each image's dataset split during review, before recording an evaluation. Use a small and varied pilot to refine the method. Use a separate evaluation set as **اعتبارسنجی** and request independent expert ratings on those same images without showing model scores. The current form collects three expert ratings per image and supports a separate citizen reference group.
5. Compare all three levels using the same validation images for each indicator. The app reports how many images each prompt could judge, the common sample count, MAE, RMSE, quadratic weighted kappa, and human agreement. JSON export includes the underlying model outputs. For later spatial analysis, link sample points to access segments and select the validated experiment and prompt.

For a future fine-tuning experiment, compare the original and adapted checkpoints under all three prompt levels on the same held-out set. Keep different directions of the same panorama and images of the same point together when splitting data. Use expert judgments on a shared rubric for the local reference and verify the permitted uses of training imagery. Project Sidewalk includes annotations for obstacles, missing sidewalks and surface problems. Cityscapes provides segmentation annotations including sidewalk and road. Their annotations can support feature detection. A 1–5 quality target requires labels defined for this experiment. [Project Sidewalk data](https://sidewalk-sea.cs.washington.edu/api) [Cityscapes paper](https://openaccess.thecvf.com/content_cvpr_2016/papers/Cordts_The_Cityscapes_Dataset_CVPR_2016_paper.pdf) [Qwen3-VL fine-tuning guide](https://github.com/QwenLM/Qwen3-VL/blob/main/qwen-vl-finetune/README.md)

The optional metadata check uses `GOOGLE_MAPS_API_KEY` when configured. The four-direction button displays the result next to the selected point, including any missing headings. If the viewer returns the same image for neighboring points, the dashboard identifies the point with the existing image. At Teatr-e Shahr, Google returned the four views already registered at `TEATR-02` when asked for `TEATR-06`. Repeated attempts with the same panorama produce the same result. Select a distinct panorama or record the coverage limitation when planning the sample.

Adding a point from the map or dragging an unobserved point opens a Google Street View preview before saving the coordinates. The app compares the panorama ID with images and preview-confirmed points in the same station. Confirm a distinct panorama after inspecting the sidewalk, then use the four-direction capture button. Capture requests identify the previewed panorama so that a later lookup can detect a change. For a fixed sampling plan, the preview also offers saving the point location alone when an independent panorama cannot be verified. The preview never writes an image to the research dataset. [Google Maps panorama parameters](https://developers.google.com/maps/documentation/urls/get-started#displaying-a-street-view-panorama)

## توصیف نقطه در Colab

1. در **گردآوری تصاویر** نماهای مرتبط با پیاده‌روی هدف را بازبینی کنید. بقیهٔ نماها را مطابق وضعیت بازبینی ثبت کنید.
2. در **ارزیابی و نتایج ← توصیف پیاده‌رو به تفکیک نقطه** پرامپت‌ها را باز کنید و نقاط دارای نمای تأییدشده را انتخاب کنید. بستهٔ **ZIP**، **دفترچهٔ Colab** و **اسکریپت اجرا** را دانلود کنید. پرامپت‌ها در خود ZIP قرار دارند. پس از تغییر پرامپت، ZIP تازه بگیرید.
3. در [Google Colab](https://colab.research.google.com/) دفترچهٔ `point-text-colab.ipynb` را از **File → Upload notebook** باز کنید. از **Runtime → Change runtime type** گزینهٔ GPU را انتخاب کنید. ابتدا **۱**، سپس **۲A** برای نصب `zstd` و Ollama، و بعد **۲B** برای راه‌اندازی Ollama و دانلود مدل را اجرا کنید. مدل پیش‌فرض **Qwen3-VL 8B Instruct** است. GPU رایگان به ظرفیت Colab بستگی دارد. [راهنمای Colab](https://research.google.com/colaboratory/faq.html) [مدل Ollama](https://ollama.com/library/qwen3-vl:8b-instruct)
4. پس از بررسی مجوز انتقال و پردازش ابری تصاویر، در سلول بارگذاری، ZIP و `run_point_text.py` را با هم انتخاب کنید. پیش‌فرض `POINT_LIMIT = None` همهٔ نقاط ZIP را اجرا می‌کند. برای بررسی سریع آن را `1` بگذارید. سلول دانلود فایل `point-text-results-v3.json` را ذخیره می‌کند.
5. هر پاسخ بلافاصله ذخیره می‌شود. برای حفظ پیشرفت بعد از پایان نشست، در سلول ۱ مقدار `USE_DRIVE = True` را بگذارید. در نشست جدید همان ZIP، اسکریپت و مدل را انتخاب کنید و سلول‌های اجرا را دوباره اجرا کنید. در صورت استفاده از حافظهٔ موقت، فایل v3 دانلودشده را هم در سلول بارگذاری انتخاب کنید. اجرای مجدد فقط سطح‌های باقی‌مانده را پردازش می‌کند. برای پرامپت تازه فایل خروجی جدا بگیرید.
6. فایل خروجی را از **ارزیابی و نتایج ← خروجی پردازش Colab ← باز کردن JSON** باز کنید. زیر هر پرامپت توضیح، محدودیت مشاهده، عکس‌های شاهد قابل بزرگ‌نمایی و پیشنهادهای کالبدی و بصری مدل را می‌بینید. پیشنهادها به شاخص و عکس شاهد ارجاع دارند. فایل v2 هم قابل مشاهده است. برای تولید پیشنهادها یک اجرای v3 شروع کنید.

## Sampling and pilot workload

Each accepted, distinct view is an image-level observation. Compare the three prompt levels on the exact same images. Choose a varied small pilot before freezing the prompts and model. For full validation, use separate images with independent human judgments. Keep related views grouped by point or panorama when splitting the data and computing uncertainty. Report how many directions support each indicator when summarizing image scores at the point level.

Thirty points with an average of three accepted views give about 90 images. Running all three prompts takes 270 model calls. One local three-prompt evaluation of the Teatr-e Shahr sample took about 98 seconds with the Persian prompts. Colab offers temporary GPUs for notebook batches, with availability and usage limits. Gemini's free tier depends on the model, quota and supported region. Record a separate experiment when changing the model or its inference settings. [Colab resource limits](https://research.google.com/colaboratory/faq.html#resource-limits) [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) [Gemini availability](https://ai.google.dev/gemini-api/docs/available-regions)

## Verification

```powershell
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m playwright install chromium
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python tests/browser_smoke.py
```

Playwright runs the browser test in an isolated temporary runtime. It records desktop, review, and mobile screenshots under `artifacts/streetview-smoke`.
