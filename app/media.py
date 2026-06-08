from __future__ import annotations

from urllib.parse import urlsplit


ALLOWED_IMAGE_HOSTS = {"landthumb-phinf.pstatic.net"}


def validate_image_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_IMAGE_HOSTS:
        raise ValueError("Unsupported image URL")
    return url
