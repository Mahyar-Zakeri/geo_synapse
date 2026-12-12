"""Official metadata and bounded downloads. Map links never establish coverage."""
import ipaddress
import socket
import math
from urllib.parse import urlparse
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from app.services.sampling_service import haversine_distance

SOURCES = {
    'GOOGLE_STREETVIEW': {'name_fa': 'گوگل استریت‌ویو', 'mode': 'browser'},
}


class ProviderError(Exception):
    pass


def session():
    client = requests.Session()
    client.mount('https://', HTTPAdapter(max_retries=Retry(total=2, backoff_factor=0.5,
        status_forcelist=[429, 500, 502, 503, 504], allowed_methods=['GET'])))
    return client


def generate_remote_view_links(lat, lon, heading=0):
    return {
        'GOOGLE_STREETVIEW': f'https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={lat},{lon}&heading={heading}',
    }


def validate_source_url(source, url):
    parsed = urlparse(url)
    if source not in SOURCES:
        raise ValueError('منبع تصویر باید نمای خیابان گوگل باشد.')
    allowed = ('google.com', 'googleapis.com', 'maps.app.goo.gl', 'goo.gl')
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or not host or parsed.username or parsed.password or (allowed and not any(host == h or host.endswith('.' + h) for h in allowed)):
        raise ValueError('نشانی منشأ باید HTTPS و متعلق به منبع انتخاب‌شده باشد.')


def validate_download_url(url, allowed_hosts):
    parsed = urlparse(url)
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or parsed.port not in (None, 443) or parsed.username or parsed.password or host not in allowed_hosts:
        raise ValueError('میزبان تصویر در REMOTE_IMAGE_ALLOWED_HOSTS مجاز نشده است.')
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        raise ProviderError('نام میزبان تصویر قابل دسترسی نیست.') from None
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('دریافت از نشانی شبکه خصوصی مجاز نیست.')


def download_bytes(url, settings, params=None, google=False):
    if not google:
        validate_download_url(url, settings.remote_hosts)
    try:
        with session() as client:
            with client.get(url, params=params, timeout=settings.timeout, stream=True, allow_redirects=False) as response:
                if response.status_code != 200:
                    raise ProviderError('منبع تصویر پاسخ موفق نداد.')
                if not response.headers.get('Content-Type', '').lower().startswith('image/'):
                    raise ValueError('پاسخ منبع یک فایل تصویری نیست.')
                content = bytearray()
                for chunk in response.iter_content(65536):
                    content.extend(chunk)
                    if len(content) > settings.max_upload_bytes:
                        raise ValueError('حجم تصویر بیش از حد مجاز است.')
                return bytes(content)
    except requests.RequestException:
        raise ProviderError('ارتباط با منبع تصویر ناموفق بود.') from None


def google_metadata(point, settings):
    if not settings.google_api_key:
        return dict(status='NOT_CONFIGURED', reason='کلید گوگل در .env تنظیم نشده است.')
    try:
        with session() as client:
            response = client.get('https://maps.googleapis.com/maps/api/streetview/metadata', params={
                'location': f"{point['latitude']},{point['longitude']}", 'radius': settings.max_offset_meters,
                'key': settings.google_api_key}, timeout=settings.timeout)
            response.raise_for_status()
            meta = response.json()
    except (requests.RequestException, ValueError):
        return dict(status='ERROR', reason='بررسی پوشش گوگل ناموفق بود؛ نبود تصویر تأیید نشده است.')
    status = meta.get('status')
    if status in ('ZERO_RESULTS', 'NOT_FOUND'):
        return dict(status='NO_COVERAGE', reason='سرویس رسمی در شعاع تعیین‌شده پانوراما پیدا نکرد.', provider_status=status)
    if status != 'OK':
        return dict(status='ACCESS_RESTRICTED' if status == 'REQUEST_DENIED' else 'ERROR',
                    reason='دسترسی یا سهمیه منبع بررسی شود.', provider_status=status)
    if not meta.get('pano_id') or not meta.get('location'):
        return dict(status='ERROR', reason='پاسخ فراداده گوگل ناقص است.')
    try:
        lat, lon = float(meta['location']['lat']), float(meta['location']['lng'])
        if not math.isfinite(lat) or not math.isfinite(lon) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError('invalid coordinates')
    except (KeyError,TypeError,ValueError):
        return dict(status='ERROR', reason='مختصات پانورامای منبع معتبر نیست.')
    if haversine_distance(point['latitude'],point['longitude'],lat,lon) > settings.max_offset_meters:
        return dict(status='ERROR', reason='پانورامای برگشتی خارج از فاصله مجاز نقطه است؛ تطبیق تأیید نشد.')
    return dict(status='AVAILABLE', reason='پانوراما پیدا شد؛ نمای پیاده‌رو نیازمند کنترل انسانی است.',
        provider_status=status, panorama_id=meta['pano_id'], captured_at=meta.get('date'),
        image_latitude=lat, image_longitude=lon, attribution=meta.get('copyright', 'Google Street View'))


def google_image(metadata, heading, settings):
    if not settings.google_download:
        raise ValueError('دریافت تصویر گوگل در .env فعال نشده است؛ شرایط استفاده پژوهشی بررسی شود.')
    return download_bytes('https://maps.googleapis.com/maps/api/streetview', settings, google=True, params={
        'pano': metadata['panorama_id'], 'heading': heading, 'size': '640x640', 'fov': 90,
        'pitch': 0, 'return_error_code': 'true', 'key': settings.google_api_key})
