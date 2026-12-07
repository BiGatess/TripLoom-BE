import base64
import binascii
import re
from io import BytesIO
from urllib.parse import urlsplit
from xml.etree import ElementTree

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator
from PIL import Image
from rest_framework import serializers

MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_DATA_URL = 4 * ((MAX_IMAGE_BYTES + 2) // 3) + 64
remote_url = URLValidator(schemes=["http", "https"])


def image_error():
    return serializers.ValidationError("Ảnh cần là URL HTTP(S), đường dẫn ảnh nội bộ hoặc dữ liệu ảnh hợp lệ.")


def passive_svg(raw):
    # The FE may submit an SVG file unchanged. Accept static vector artwork only.
    try:
        xml = raw.decode("utf-8-sig")
        if re.search(r"<!DOCTYPE|<!ENTITY|<\?(?!xml\s)", xml, re.I):
            return False
        root = ElementTree.fromstring(xml)
    except (UnicodeError, ElementTree.ParseError):
        return False
    tags = {"svg", "title", "desc", "defs", "g", "path", "rect", "circle", "ellipse", "line", "polyline",
            "polygon", "text", "tspan", "linearGradient", "radialGradient", "stop", "clipPath", "mask", "use"}
    if root.tag.split("}")[-1] != "svg":
        return False
    for node in root.iter():
        tag = node.tag.removeprefix("{http://www.w3.org/2000/svg}")
        if tag not in tags:
            return False
        for attr, value in node.attrib.items():
            key = attr.split("}")[-1].lower()
            if key.startswith("on") or key in {"style", "base"}:
                return False
            if key in {"href", "src"} and not re.fullmatch(r"#[\w.-]+", value):
                return False
            if "url(" in value.lower() and not re.fullmatch(r"url\(#[\w.-]+\)", value):
                return False
    return True


def validate_image(value):
    if not value:
        return value
    if len(value) > MAX_DATA_URL or "\\" in value or any(ord(c) < 32 for c in value):
        raise image_error()
    if not value.startswith("data:") and len(value) > 2048:
        raise image_error()
    if value.startswith("/") and not value.startswith("//"):
        path = urlsplit(value).path
        if not path.startswith("/images/") or ".." in path.split("/") or "%" in path:
            raise image_error()
        return value
    if value.startswith(("http://", "https://")):
        try:
            remote_url(value)
            if urlsplit(value).username is not None:
                raise image_error()
        except (ValueError, DjangoValidationError):
            raise image_error()
        return value
    header, sep, encoded = value.partition(",")
    formats = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP", "image/gif": "GIF"}
    mime = header.removeprefix("data:").removesuffix(";base64")
    if not sep or header != f"data:{mime};base64" or (mime not in formats and mime != "image/svg+xml"):
        raise image_error()
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise image_error()
    if len(raw) > MAX_IMAGE_BYTES:
        raise image_error()
    if mime == "image/svg+xml":
        if not passive_svg(raw):
            raise image_error()
    else:
        try:
            with Image.open(BytesIO(raw), formats=[formats[mime]]) as picture:
                if picture.width * picture.height > 24_000_000:
                    raise image_error()
                picture.verify()
            with Image.open(BytesIO(raw), formats=[formats[mime]]) as picture:
                picture.load()
        except (ValueError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise image_error() from exc
    return value
