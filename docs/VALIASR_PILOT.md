# Meydan-e Valiasr one-station pilot

Historical record for the revised proposal, from 20 November 2026, Tehran time. The active study is now **Valiasr Metro (Teatr-e Shahr)** at Valiasr and Enghelab. The live workflow uses Google Street View and the four-direction browser button. See the [current setup and workflow](../README.md).

## Existing data and station choice

Meydan-e Valiasr was the only station definition with substantial saved imagery. The original center was `35.715866, 51.4239789`, roughly 1.6 km east of the mapped station at `35.7115655, 51.4070003`. The original 13 custom points, 36 Google-derived views, and 36 coverage records remain under `TEH_METRO_VALIASR`. Eight views were marked accepted and 28 awaited review. Their capture dates are unknown. The archive is available for inspection and export under **آرشیو جانمایی پیشین ولیعصر**. [OpenStreetMap station node](https://www.openstreetmap.org/node/10760685493)

The corrected version is `TEH_METRO_VALIASR_PILOT`. Six selected OpenStreetMap walking segments produce 23 points. Sampling uses a 25 m interval along each polyline plus its terminal point where there is a remainder. The 450 m circle provides map context. Fieldwork must confirm path continuity, crossings, and the links to the four mapped entrances before the main study defines its pedestrian catchment and sampling network. The station JSON stores geometry, headings, OSM versions, and attribution. [OSM data license](https://www.openstreetmap.org/copyright)

## Proposal and implementation

| Proposal section | Current implementation | Pilot evidence or remaining work |
| --- | --- | --- |
| §9.1 Station and access network | Versioned station, sampled OSM walking segments, point CSV and GeoJSON | Selected segments are provisional. Confirm entrances, crossings, street sides, and connectivity in the field. |
| §9.2 Three imagery sources | Per-point Google, Neshan, and Tehran municipality coverage with dated observations and evidence links | Google metadata was unconfigured at all 23 points. Neshan and municipality checks remain pending manual review. The public viewer URLs did not respond during the local reachability check. This leaves point-level coverage undetermined. |
| §9.3–9.4 Rubric and prompts | Ten indicators, five-point anchors, explicit unjudgeable ratings, and the same output contract for base and expert prompts | The proposal's second hypothesis mentions lighting equipment. The rubric has ten indicators and gives lighting no score. Resolve the hypothesis and rubric together before freezing the validation protocol. |
| §9.5 Human reference | Blinded validation-image form with anonymous consent, three ratings per group per image, and an independent overall score | No participant responses have been collected. |
| §9.6 Model | Paired evaluation with exact image and prompt provenance and structured results | One real Qwen3-VL 2B Instruct pair completed on the entrance photo. The visual evidence has quality problems described below. |
| §9.7 Validation | MAE, RMSE, quadratic weighted kappa, ordinal Krippendorff's alpha, paired Wilcoxon, and descriptive human indicator-to-overall Spearman correlation | Per-indicator comparisons require both prompt ratings and three judgeable ratings within the respective human group. |
| §9.8 GIS | Segment quality, length-weighted station summary, coverage fraction, Moran's I, Getis–Ord Gi* and quality GeoJSON | GIS scores require an explicit experiment and prompt selection and at least five common, judgeable overall validation images across both human groups. The five-image gate is a software minimum. Spatial permutation tests also require 20 scored points, score variation, and usable neighbors. |

## First image

One 500 × 667-pixel Commons image was registered and accepted in the exploratory `pilot` split as `LICENSED_PHOTO`. It shows the southeastern entrance forecourt. The Commons capture date is 8 January 2025 and its camera coordinates are `35.711200, 51.407639`. The image is 16.75 m from `VALP-ENTRANCE_SE-01`. The camera heading is estimated at 274° from the geotag toward the mapped entrance and is recorded as an estimate in the review. The image supports testing the prompts. Coverage of the planned along-path headings still requires imagery. [Kasir, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Meydan-e_Vali_Asr_Metro_Station_Entrance.jpg) [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) [OSM entrance node](https://www.openstreetmap.org/node/4780665323)

## First model run

Use **Qwen3-VL 2B Instruct** in local Ollama for the first run. The published quantized package is approximately 1.9 GB. This was chosen for the available 16 GB system RAM and 4 GB GPU and for the ability to keep images local. Ollama can constrain the generated JSON to the application's schema. Small-model recognition and Persian evidence quality need human inspection. [Model card](https://ollama.com/library/qwen3-vl:2b-instruct) [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs)

The first successful pair took 60.09 seconds with Ollama 0.40.16 and Vulkan on the GTX 1650 Ti. Both prompts rated the same image **4/5** for overall quality. The base prompt scored ten indicators, including **4/5 for crossing conditions** even though the crossing is outside the frame. The expert prompt left crossing conditions unjudgeable and scored the other nine indicators. It also described trees, shade and open shops that could not be verified in the image. The base evidence repeated vague text about measurement. These issues limit this model to feasibility testing until its visual grounding is evaluated with more varied images and independent ratings.

Two earlier attempts failed before saving a pair. One hit the generation length limit during repeated phrases. The other paired a numeric score with an unjudgeable flag. The final schema bounds evidence lengths and ties unjudgeable flags to null scores. The two saved records share run `RUN_9924f2cd761947f58dee47b588157c13` and model digest `afc393e3572c07db0bc84aa460d928a16c75f3fbb9ca9e0dccc4fbd2dafb573e`. The [local run export](../artifacts/pilot-results/pilot-run.json) contains both prompt texts, all ratings, the photo metadata, and the empty validation and spatial reports.

The portable Ollama server on this machine keeps its model cache in `%LOCALAPPDATA%\GeoSynapsePilot\cache`. To restart that server after a reboot, run this in PowerShell, then start GeoSynapse from the project directory with `.\.venv\Scripts\python run.py`.

```powershell
$pilotRoot = Join-Path $env:LOCALAPPDATA 'GeoSynapsePilot'
$env:OLLAMA_MODELS = Join-Path $pilotRoot 'cache'
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_VULKAN = '1'
$env:OLLAMA_NO_CLOUD = '1'
& (Join-Path $pilotRoot 'ollama-v0.40.16\ollama.exe') serve
```

## Remaining field and validation work

1. For each mapped point, record coverage observations for all three proposed sources. Keep evidence links and the access status. Choose the primary source only after checking usable views and research permissions. Field photographs are a fallback when recorded with location, direction, capture date, and permission.
2. Visit the six mapped segments and collect views representing different conditions and directions. Confirm sidewalk visibility, camera location, identifiable faces and plates, and the permission for each image. Strip metadata and redact identifiable details in the local analysis copy when needed.
3. Run and inspect a small varied set of pilot images before fixing the model and prompt versions. Record schema completion, latency, unjudgeable rates, plausible evidence, and issues with localized signs, surface quality, or crossings. Retain the photos used for prompt development in the pilot split.
4. Freeze the prompt versions, intended sample size, and decision rule before selecting a new validation set. Balance the selection across segments, image quality, angles, and observable crossing conditions. Use the same images and shared rubric for three citizens and three experts per image. Give each person one stable anonymous code and collect answers independently.
5. Compare both prompts for the same images with each group. Review missingness and disagreements alongside MAE, RMSE, QWK, alpha, and Wilcoxon. Select a prompt for GIS only if the agreement is adequate under the recorded rule. Station summaries describe evaluated segment length. Low-quality segments identify places for review.

The Results tab exports validation statistics and model provenance without participant codes. Point coverage and sample geometry are available from the map's CSV and GeoJSON links.
