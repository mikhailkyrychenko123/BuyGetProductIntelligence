"""Bounded fallback cache for catalog-hosted raster thumbnails."""

import hashlib
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


HOSTS = {
    "www.giftcards.com", "shop.giftcards.com", "bhn.giftcards.com", "mediacdn.giftcards.com",
    "cdn.shopify.com", "cdn11.bigcommerce.com",
}
MAX_BYTES = 750 * 1024
DOWNLOADS = threading.BoundedSemaphore(4)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def image_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def thumbnail(url, cache_dir):
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme == "https" and parsed.hostname in HOSTS and parsed.port in (None, 443)
                 and parsed.username is None and not parsed.fragment)
    except ValueError:
        return None
    if not valid:
        return None
    digest = hashlib.sha256(url.encode()).hexdigest().encode("ascii")
    cache_dir = Path(cache_dir)
    # One slot for each two-digit prefix bounds the cache to 256 images.
    slot = cache_dir / digest[:2].decode("ascii")
    try:
        if time.time() - slot.stat().st_mtime < 86400:
            previous = slot.read_bytes()
            if previous[:64] == digest:
                data = previous[64:]
                mime = image_type(data)
                if mime:
                    return mime, data
    except OSError:
        pass
    if not DOWNLOADS.acquire(blocking=False):
        return None
    try:
        request = urllib.request.Request(url, headers={"Accept": "image/png,image/jpeg,image/webp,image/gif"})
        with OPENER.open(request, timeout=4) as response:
            if response.headers.get_content_type() not in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
                return None
            data = response.read(MAX_BYTES + 1)
        mime = image_type(data)
        if not mime or len(data) > MAX_BYTES:
            return None
        temp = None
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=cache_dir, delete=False) as handle:
                temp = Path(handle.name)
                handle.write(digest + data)
            temp.replace(slot)
        except OSError:
            pass
        finally:
            if temp:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
        return mime, data
    except (OSError, ValueError):
        return None
    finally:
        DOWNLOADS.release()
