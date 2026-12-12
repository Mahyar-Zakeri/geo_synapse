"""
Google Street View Capture Service using sync_playwright in asyncio.to_thread.
Completely bypasses Windows asyncio subprocess NotImplementedError in Uvicorn.
Captures clean images directly from Google's CDN with zero UI overlays.
"""
import os
import re
import asyncio
import urllib.request
import urllib.parse
import urllib.error
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CDN_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    "Referer": "https://www.google.com/",
}

GOOGLE_COOKIES = [
    {"name": "SOCS", "value": "CAISHAgBEhJnd3NfMjAyNDA3MTUtMF9SQzIaAmRlIAEaBgiA_6O0Bg", "domain": ".google.com", "path": "/"},
    {"name": "CONSENT", "value": "PENDING+999", "domain": ".google.com", "path": "/"},
]

CONSENT_SELECTORS = [
    "button:has-text('Accept all')",
    "button:has-text('Alle akzeptieren')",
    "button:has-text('Tout accepter')",
    "button:has-text('Accetta tutto')",
    "button:has-text('Aceptar todo')",
    "button:has-text('پذیرش همه')",
    "button:has-text('I agree')",
    "button[aria-label*='Accept']",
    "button[aria-label*='akzeptieren']",
    "form[action*='consent'] button",
]


def _build_cdn_url(base_url: str, heading: float, width: int = 1280, height: int = 720, fov: int = 120) -> str:
    """Build the clean CDN URL for a specific heading."""
    h_int = int(round(heading)) % 360
    if "streetviewpixels" in base_url or "panoid=" in base_url:
        u = urllib.parse.urlparse(base_url)
        q = urllib.parse.parse_qs(u.query)
        q["w"] = [str(width)]
        q["h"] = [str(height)]
        q["yaw"] = [str(h_int)]
        q["pitch"] = ["0"]
        for key in ('x', 'y', 'zoom', 'nbt', 'fover'):
            q.pop(key, None)
        new_query = urllib.parse.urlencode(q, doseq=True)
        return urllib.parse.urlunparse((u.scheme, u.netloc, '/v1/thumbnail', '', new_query, ''))
    base = base_url.split("=")[0] if "=" in base_url else base_url
    return f"{base}=w{width}-h{height}-k-no-pi0-ya{h_int}-ro0-fo{fov}"


def _is_streetview_image(url: str) -> bool:
    image = urllib.parse.urlparse(url)
    if image.scheme != 'https':
        return False
    if image.hostname in ('streetviewpixels-pa.clients6.google.com', 'streetviewpixels-pa.googleapis.com'):
        return image.path in ('/v1/tile', '/v1/thumbnail') and bool(urllib.parse.parse_qs(image.query).get('panoid'))
    return image.hostname in ('lh3.googleusercontent.com', 'lh3.ggpht.com') and image.path.startswith('/gpms-cs-s/')


def _viewer_preview_url(viewer_url: str) -> str | None:
    preview = re.search(r'!6s(https:[^!?]+)', viewer_url)
    if preview:
        url = urllib.parse.unquote(preview[1])
        if _is_streetview_image(url):
            return url
    return None


def _download_cdn_image(url: str, retries: int = 3) -> bytes | None:
    """Download image directly from Google CDN with retries."""
    req = urllib.request.Request(url, headers=CDN_HEADERS)
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                content_type = resp.headers.get("Content-Type", "")
                if "image" not in content_type.lower():
                    return None
                data = resp.read()
                if len(data) > 3000:
                    return data
        except Exception:
            if attempt < retries - 1:
                time.sleep(0.5)
    return None


def _check_playwright():
    """Return True if playwright is installed and usable."""
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


CARDINAL_HEADINGS = (0.0, 90.0, 180.0, 270.0)


def _sync_capture_cardinal_worker(lat: float, lon: float, headings=CARDINAL_HEADINGS, *, panorama_id=None, locate_by_id=False):
    """
    Synchronous Playwright worker executed in a thread pool.
    Navigates to Google Maps Street View, intercepts CDN base URL,
    and downloads 4 cardinal directions (0 deg N, 90 deg E, 180 deg S, 270 deg W).
    """
    if not _check_playwright():
        return None, {"error": "ماژول playwright نصب نیست. برای فعال‌سازی دریافت تصویر، دستور زیر را اجرا کنید:\n.venv\\Scripts\\python.exe -m pip install playwright\n.venv\\Scripts\\playwright install chromium", "status": "NOT_INSTALLED"}
    from playwright.sync_api import Error as BrowserError, sync_playwright

    captured_url = None
    final_url = ""
    page_title = ""

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--lang=en-US"],
            )
            context = browser.new_context(
                viewport={"width": 1280, "height": 720},
                locale="en-US",
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"}
            )
            page = context.new_page()

            def on_response(response):
                nonlocal captured_url
                if captured_url:
                    return
                url = response.url
                if response.status == 200 and _is_streetview_image(url):
                    ct = response.headers.get("content-type", "")
                    if "image" in ct.lower():
                        captured_url = url

            page.on("response", on_response)

            # Use the same language for the Maps URL and its consent controls.
            nav_url = f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={lat},{lon}&hl=en"
            if locate_by_id:
                nav_url += '&pano=' + urllib.parse.quote(panorama_id, safe='')
            page.goto(nav_url, wait_until="domcontentloaded", timeout=35000)
            if urllib.parse.urlparse(page.url).hostname == 'consent.google.com':
                try:
                    page.get_by_role('button', name='Reject all', exact=True).click(timeout=10000)
                    page.wait_for_url(lambda url: urllib.parse.urlparse(url).hostname == 'www.google.com',
                                      wait_until='domcontentloaded', timeout=18000)
                except BrowserError:
                    return None, {"error": "مرورگر از صفحهٔ تنظیمات کوکی گوگل به نقشه نرسید.", "status": "CONSENT_REQUIRED"}

            for _ in range(16):
                if captured_url or _viewer_preview_url(page.url):
                    break
                page.wait_for_timeout(1000)

            final_url = page.url
            page_title = page.title()
            captured_url = _viewer_preview_url(final_url) or captured_url
            context.close()
            browser.close()

    except Exception as e:
        return None, {"error": f"خطا در مرورگر استریت‌ویو: {str(e)}", "status": "ERROR"}

    if not captured_url:
        return None, {"error": "مرورگر نشانی تصویر Google Street View را برای این نقطه دریافت نکرد.", "status": "IMAGE_UNAVAILABLE"}

    attribution = "Google Street View"
    if " - Google Maps" in page_title:
        author = page_title.replace(" - Google Maps", "").strip()
        if author and author not in ["Google Maps", "Street View"]:
            attribution = f"Google Maps / {author}"

    camera = re.search(r'/@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?),3a(?:,|/)', final_url)
    panorama = re.search(r'!1s([A-Za-z0-9_-]+)!2e', final_url)
    query = urllib.parse.parse_qs(urllib.parse.urlparse(captured_url).query)
    resolved_panorama = panorama[1] if panorama else query.get('panoid', [None])[0]
    if panorama_id and resolved_panorama != panorama_id:
        return None, {"error": "گوگل نمای تأییدشده را برنگرداند. موقعیت را دوباره پیش‌بررسی کنید.",
                      "status": "PANORAMA_CHANGED"}

    def get_heading(heading):
        clean_url = _build_cdn_url(captured_url, heading, width=1280, height=720, fov=120)
        img_bytes = _download_cdn_image(clean_url)
        if not img_bytes or len(img_bytes) <= 5000:
            return None
        shot = dict(image_bytes=img_bytes, heading=heading, source_url=final_url,
                    attribution=attribution, panorama_id=resolved_panorama)
        if camera:
            shot.update(image_latitude=float(camera[1]), image_longitude=float(camera[2]))
        return shot

    with ThreadPoolExecutor(max_workers=len(headings)) as pool:
        results = [shot for shot in pool.map(get_heading, headings) if shot]

    if results:
        return results, {"status": "SUCCESS", "count": len(results)}
    return None, {"error": "نشانی نمای خیابان پیدا شد، ولی فایل تصویر از گوگل دریافت نشد.", "status": "IMAGE_UNAVAILABLE"}


def _capture_view(lat, lon, headings=CARDINAL_HEADINGS, *, panorama_id=None):
    shots, metadata = _sync_capture_cardinal_worker(lat, lon, headings, panorama_id=panorama_id)
    # A coordinate lookup can provide a preview URL even when a direct panorama
    # link cannot. Both paths must resolve to the same selected panorama.
    if not shots and panorama_id and metadata['status'] in ('IMAGE_UNAVAILABLE', 'PANORAMA_CHANGED'):
        return _sync_capture_cardinal_worker(lat, lon, headings, panorama_id=panorama_id, locate_by_id=True)
    return shots, metadata


def _sync_capture_single_worker(lat: float, lon: float, heading: float = 0.0, *, panorama_id=None):
    """Capture single image via worker thread."""
    results, meta = _capture_view(lat, lon, (heading,), panorama_id=panorama_id)
    if not results:
        return None, meta
    shot = results[0]
    return shot.pop('image_bytes'), shot


async def capture_google_cardinal_directions(lat: float, lon: float, *, panorama_id=None):
    """
    Async wrapper calling sync_playwright in a thread pool.
    100% immune to Windows asyncio loop conflicts.
    """
    return await asyncio.to_thread(_capture_view, lat, lon, panorama_id=panorama_id)


async def capture_google_streetview(lat: float, lon: float, custom_url: str = None, heading: float = 0.0, *, panorama_id=None):
    """
    Async wrapper for single view capture in thread pool.
    """
    return await asyncio.to_thread(_sync_capture_single_worker, lat, lon, heading, panorama_id=panorama_id)


def _sync_capture_panorama_worker(lat: float, lon: float):
    """
    Synchronous Playwright worker executed in a thread pool.
    Navigates to Google Maps Street View, intercepts CDN base URL,
    and downloads the complete 360 degree equirectangular panorama.
    """
    if not _check_playwright():
        return None, {"error": "ماژول playwright نصب نیست.", "status": "NOT_INSTALLED"}
    from playwright.sync_api import sync_playwright

    captured_url = None
    final_url = ""
    page_title = ""

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=[
                    "--ignore-certificate-errors",
                    "--disable-blink-features=AutomationControlled",
                    "--lang=en-US",
                ]
            )
            context = browser.new_context(
                viewport={"width": 1280, "height": 720},
                locale="en-US",
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"}
            )
            try:
                context.add_cookies(GOOGLE_COOKIES)
            except Exception:
                pass

            page = context.new_page()

            def on_response(response):
                nonlocal captured_url
                if captured_url:
                    return
                url = response.url
                if response.status == 200 and any(k in url for k in ["googleusercontent.com", "ggpht.com", "streetviewpixels"]):
                    if "/a/" in url and "googleusercontent.com" in url:
                        return
                    ct = response.headers.get("content-type", "")
                    if "image" in ct.lower():
                        captured_url = url

            page.on("response", on_response)

            nav_url = f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={lat},{lon}"
            page.goto(nav_url, wait_until="domcontentloaded", timeout=35000)
            page.wait_for_timeout(4000)

            if "consent" in page.url or any(w in page.title().lower() for w in ["consent", "before you continue", "bevor sie"]):
                for sel in CONSENT_SELECTORS:
                    try:
                        loc = page.locator(sel).first
                        if loc.is_visible(timeout=1000):
                            loc.click()
                            page.wait_for_timeout(3000)
                            break
                    except Exception:
                        pass

            if not captured_url:
                page.wait_for_timeout(3000)

            final_url = page.url
            page_title = page.title()
            context.close()
            browser.close()

    except Exception as e:
        return None, {"error": f"خطا در مرورگر استریت‌ویو: {str(e)}", "status": "ERROR"}

    if not captured_url:
        return None, {"error": "تصویر Street View برای این مختصات یافت نشد یا Google Street View پوشش ندارد.", "status": "NO_COVERAGE"}

    attribution = "Google Street View"
    if " - Google Maps" in page_title:
        author = page_title.replace(" - Google Maps", "").strip()
        if author and author not in ["Google Maps", "Street View"]:
            attribution = f"Google Maps / {author}"

    base_match = re.match(r'^(https?://[^=]+)', captured_url)
    base = base_match.group(1) if base_match else captured_url

    pano_candidates = [
        f"{base}=w4096-h2048-k-no",
        f"{base}=w2048-h1024-k-no",
        f"{base}=w1280-h640-k-no",
        f"{base}=s0",
    ]

    img_bytes = None
    for pano_url in pano_candidates:
        candidate = _download_cdn_image(pano_url)
        if candidate and len(candidate) > 5000:
            img_bytes = candidate
            break

    if img_bytes:
        return img_bytes, {
            "source_url": final_url,
            "attribution": attribution,
            "heading": 360.0,
            "label_fa": "پانورامای ۳۶۰ درجه",
            "is_panorama": True,
            "status": "SUCCESS"
        }
    return None, {"error": "امکان دریافت فایل پانورامای ۳۶۰ درجه از CDN گوگل وجود نداشت.", "status": "NO_COVERAGE"}


async def capture_google_panorama_360(lat: float, lon: float):
    """Async wrapper for 360 panorama capture."""
    return await asyncio.to_thread(_sync_capture_panorama_worker, lat, lon)
