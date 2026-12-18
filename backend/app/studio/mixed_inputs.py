"""The mixed inputs of a Studio message or run: an ordered list of UTF-8 documents and pictures, checked before
anything is stored or sent.

- A document is `{name, mediaType, text}`: `text/*`, `application/json`, `application/xml`, an `*/*+json` /
  `*/*+xml` / `*/*+yaml` type (text or application), or one of the `TEXT_APPLICATION` types of plain-text formats
  (YAML, TOML, scripts, SQL, CSV, NDJSON, …), with an optional UTF-8 or ASCII `charset` parameter (ASCII, there or
  in an XML declaration, requires ASCII text), at most `DOC_BYTES` of UTF-8. JSON and XML documents must parse:
  JSON strictly (no NaN / Infinity; a leading byte order mark is allowed), XML with expat without a DTD's entity
  declarations or external entities, so nothing is expanded or fetched. Other documents are kept as text.
- A picture is `{name, mediaType, data_url}`: a `data:image/png|jpeg|webp;base64,` URL of at most `IMAGE_BYTES`
  whose bytes decode as that format with Pillow (fully, not only the header) and at most `IMAGE_PIXELS` pixels.
- At most `ITEMS` items and `TOTAL_BYTES` decoded bytes together. Names are cleaned (no control characters or path
  separators, at most `NAME_CHARS`); an empty one becomes `document-<n>.txt` / `image-<n>.<ext>`.

Every refusal is a 400 `ApiError` naming the offending field (`location` `items[<i>].<field>`, details
`{index, field}`).
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import re
from typing import Any

from .service import bad

ITEMS = 32
IMAGE_BYTES = 5 * 1024 * 1024
DOC_BYTES = 128 * 1024
TOTAL_BYTES = 16 * 1024 * 1024
NAME_CHARS = 200
IMAGE_PIXELS = 50_000_000
JSON_DEPTH = 200

# media type → (Pillow format, file extension)
IMAGE_TYPES = {"image/png": ("PNG", "png"), "image/jpeg": ("JPEG", "jpg"), "image/webp": ("WEBP", "webp")}
_DATA_URL = re.compile(r"data:(image/(?:png|jpeg|jpg|webp));base64,", re.I)
_TOKEN = r"[a-z0-9][a-z0-9!#$&^_.+-]*"
_MEDIA = re.compile(rf"({_TOKEN})/({_TOKEN})")
_PARAM = re.compile(rf"\s*({_TOKEN})\s*=\s*(\"?)([^\";]*)\2\s*")
_NAME_DROP = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff\ud800-\udfff]")
_XML_DECL = re.compile(r"<\?xml\s[^>]*?\bencoding\s*=\s*([\"'])([^\"']*)\1")
ASCII_NAMES = ("us-ascii", "ascii")
UTF8_NAMES = ("utf-8", "utf8") + ASCII_NAMES
# application/* types whose documents are plain UTF-8 text (taken as text, not parsed)
TEXT_APPLICATION = frozenset({
    "application/yaml", "application/x-yaml", "application/toml", "application/x-toml", "application/javascript",
    "application/x-javascript", "application/ecmascript", "application/typescript", "application/x-typescript",
    "application/x-sh", "application/x-shellscript", "application/sql", "application/x-sql", "application/csv",
    "application/x-ndjson", "application/ndjson", "application/x-jsonlines", "application/graphql",
    "application/x-python", "application/x-python-code", "application/x-tex", "application/x-latex",
    "application/x-httpd-php", "application/x-perl", "application/x-ruby", "application/x-subrip",
})
_DOC_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _err(message: str, code: str, index: int | None = None, field: str | None = None, **extra: Any):
    if index is None:
        where = field
    else:
        where = f"items[{index}]" + (f".{field}" if field else "")
    details: dict[str, Any] = {"index": index, "field": field} if index is not None else ({"field": field} if field else {})
    details.update(extra)
    return bad(message, code, location=where, **details)


def clean_name(name: Any, fallback: str) -> str:
    """A display / file name without control or bidi characters and path separators, at most NAME_CHARS."""
    s = _NAME_DROP.sub("", name if isinstance(name, str) else "")
    s = s.replace("/", "_").replace("\\", "_").strip().strip(".").strip()
    s = re.sub(r"\s+", " ", s)[:NAME_CHARS].strip()
    return s or fallback


def media_type(value: Any) -> str | None:
    """The normalized `type/subtype` of a media type (parameters dropped), or None when it is malformed or names a
    charset other than UTF-8."""
    if not isinstance(value, str) or len(value) > 255:
        return None
    head, *params = value.strip().lower().split(";")
    m = _MEDIA.fullmatch(head.strip())
    if not m:
        return None
    for p in params:
        pm = _PARAM.fullmatch(p)
        if not pm:
            return None
        if pm.group(1) == "charset" and pm.group(3).strip() not in UTF8_NAMES:
            return None
    return f"{m.group(1)}/{m.group(2)}"


def declares_ascii(value: Any) -> bool:
    """Whether a (valid) media type's charset parameter names ASCII."""
    if not isinstance(value, str):
        return False
    for p in value.strip().lower().split(";")[1:]:
        pm = _PARAM.fullmatch(p)
        if pm and pm.group(1) == "charset" and pm.group(3).strip() in ASCII_NAMES:
            return True
    return False


def document_kind(mt: str) -> str | None:
    """"json", "xml" or "text" for an accepted document media type, else None."""
    major, _, minor = mt.partition("/")
    if mt in ("application/json", "text/json") or (major in ("application", "text") and minor.endswith("+json")):
        return "json"
    if mt in ("application/xml", "text/xml") or (major in ("application", "text") and minor.endswith("+xml")):
        return "xml"
    if major == "text" or mt in TEXT_APPLICATION or (major == "application" and minor.endswith("+yaml")):
        return "text"
    return None


def _check_json(text: str) -> str | None:
    def constant(c: str):
        raise ValueError(f"{c} is not JSON")

    depth = level = 0
    in_str = esc = False
    for ch in text:  # bounded nesting, so a deep document cannot exhaust the parser's recursion
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "[{":
            level += 1
            depth = max(depth, level)
        elif ch in "]}":
            level -= 1
    if depth > JSON_DEPTH:
        return f"JSON nests deeper than {JSON_DEPTH} levels"
    try:
        json.loads(text[1:] if text.startswith("\ufeff") else text, parse_constant=constant)
    except (ValueError, RecursionError) as exc:
        return f"not valid JSON: {exc}"
    return None


def _check_xml(text: str) -> str | None:
    from xml.parsers import expat

    class Refused(Exception):
        pass

    def refuse(*_: Any) -> None:
        raise Refused("XML entity declarations and external entities are not accepted")

    decl = _XML_DECL.match(text.lstrip("\ufeff"))
    if decl and decl.group(2).strip().lower() not in UTF8_NAMES:
        return f"the XML declares encoding {decl.group(2)[:40]!r}; a document is UTF-8"
    if decl and decl.group(2).strip().lower() in ASCII_NAMES and not text.lstrip("\ufeff").isascii():
        return f"the XML declares encoding {decl.group(2)!r} but has non-ASCII characters"
    p = expat.ParserCreate(encoding="utf-8")  # the text is UTF-8 whatever it declares
    p.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    p.EntityDeclHandler = refuse
    p.UnparsedEntityDeclHandler = refuse
    p.ExternalEntityRefHandler = refuse
    p.SkippedEntityHandler = refuse  # an entity only an external DTD (never read) could declare
    try:
        p.Parse(text.encode("utf-8"), True)
    except Refused as exc:
        return str(exc)
    except (expat.ExpatError, ValueError, LookupError, RecursionError) as exc:
        return f"not well-formed XML: {exc}"
    return None


def decode_picture(data_url: Any, *, limit: int = IMAGE_BYTES, location: str | None = "data_url",
                   index: int | None = None) -> tuple[str, bytes]:
    """A data:image/png|jpeg|webp;base64 URL → (media type, bytes), its bytes fully decoded as that format by
    Pillow; at most `limit` bytes (checked before decoding the base64) and IMAGE_PIXELS pixels."""
    field = location
    if not isinstance(data_url, str):
        raise _err("an image is a data:image/png, jpeg or webp;base64 URL", "invalid_image", index, field)
    m = _DATA_URL.match(data_url)
    if not m:
        raise _err("an image is a data:image/png, jpeg or webp;base64 URL", "invalid_image", index, field)
    mt = m.group(1).lower().replace("image/jpg", "image/jpeg")
    body = data_url[m.end():]
    mib = f"{limit / (1024 * 1024):g}"
    if len(body) > (limit + 2) // 3 * 4:
        raise _err(f"an image has at most {mib} MiB", "image_too_large", index, field, limit=limit)
    try:
        raw = base64.b64decode(body, validate=True)
    except (binascii.Error, ValueError):
        raise _err("the image is not valid base64", "invalid_image", index, field) from None
    if not raw:
        raise _err("the image is empty", "invalid_image", index, field)
    if len(raw) > limit:
        raise _err(f"an image has at most {mib} MiB", "image_too_large", index, field, limit=limit)
    fmt, _ = IMAGE_TYPES[mt]
    import warnings

    from PIL import Image

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=[fmt]) as im:
                w, h = im.size
                if w <= 0 or h <= 0 or w * h > IMAGE_PIXELS:
                    raise _err(f"an image has at most {IMAGE_PIXELS} pixels", "image_too_large", index, field)
                im.verify()
            with Image.open(io.BytesIO(raw), formats=[fmt]) as im:
                im.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise _err(f"an image has at most {IMAGE_PIXELS} pixels", "image_too_large", index, field) from None
    except Exception as exc:
        if getattr(exc, "status", None) == 400 and hasattr(exc, "code"):
            raise
        raise _err(f"the image is not a valid {fmt} picture", "invalid_image", index, field) from None
    return mt, raw


def parse_items(raw: Any) -> list[dict[str, Any]]:
    """The checked items, in order: `{name, mediaType, text}` for a document, `{name, mediaType, data}` (bytes) for
    a picture."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise _err("items lists {name, mediaType, text} documents and {name, mediaType, data_url} images",
                   "invalid_input", field="items")
    if len(raw) > ITEMS:
        raise _err(f"at most {ITEMS} items", "too_many_inputs", field="items", limit=ITEMS)
    out: list[dict[str, Any]] = []
    total = 0
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise _err("an item is {name, mediaType, text} or {name, mediaType, data_url}", "invalid_input", i)
        name = item.get("name")
        if name is not None and not isinstance(name, str):
            raise _err("an item's name is a string", "invalid_input", i, "name")
        if isinstance(name, str) and len(name) > 4 * NAME_CHARS:
            raise _err(f"an item's name has at most {NAME_CHARS} characters", "invalid_input", i, "name")
        has_text, has_url = "text" in item, "data_url" in item
        if has_text == has_url:
            raise _err("an item has either text (a document) or data_url (an image)", "invalid_input", i)
        mt = media_type(item.get("mediaType"))
        if mt is None:
            raise _err("mediaType is not a valid UTF-8 media type", "unsupported_media_type", i, "mediaType")
        if has_url:
            if mt == "image/jpg":
                mt = "image/jpeg"
            if mt not in IMAGE_TYPES:
                raise _err("an image is image/png, image/jpeg or image/webp", "unsupported_media_type", i, "mediaType")
            url = item["data_url"]
            if isinstance(url, str) and total + (len(url) - url.find(",") - 1) * 3 // 4 - 2 > TOTAL_BYTES:
                raise _err(f"the items have at most {TOTAL_BYTES // (1024 * 1024)} MiB together", "inputs_too_large",
                           i, limit=TOTAL_BYTES)  # (checked before it is decoded)
            got, data = decode_picture(item["data_url"], location="data_url", index=i)
            if got != mt:
                raise _err(f"the data URL is {got}, not {mt}", "invalid_image", i, "data_url")
            size = len(data)
            entry: dict[str, Any] = {"name": clean_name(name, f"image-{i + 1}.{IMAGE_TYPES[mt][1]}"),
                                     "mediaType": mt, "data": data}
        else:
            kind = document_kind(mt)
            if kind is None:
                raise _err("a document is text/*, JSON, XML or another plain-text format", "unsupported_media_type", i, "mediaType")
            text = item["text"]
            if not isinstance(text, str):
                raise _err("a document's text is a string", "invalid_document", i, "text")
            if len(text) > DOC_BYTES:
                raise _err(f"a document has at most {DOC_BYTES // 1024} KiB", "document_too_large", i, "text",
                           limit=DOC_BYTES)
            try:
                size = len(text.encode("utf-8"))
            except UnicodeEncodeError:
                raise _err("the document is not valid UTF-8 text", "invalid_document", i, "text") from None
            if size > DOC_BYTES:
                raise _err(f"a document has at most {DOC_BYTES // 1024} KiB", "document_too_large", i, "text",
                           limit=DOC_BYTES)
            if _DOC_CONTROL.search(text):
                raise _err("the document contains control characters", "invalid_document", i, "text")
            if declares_ascii(item.get("mediaType")) and not text.isascii():
                raise _err("the mediaType declares an ASCII charset but the document has non-ASCII characters",
                           "invalid_document", i, "text")
            problem = _check_json(text) if kind == "json" else _check_xml(text) if kind == "xml" else None
            if problem:
                raise _err(problem, "invalid_document", i, "text", syntax=kind)
            ext = {"json": "json", "xml": "xml"}.get(kind, "md" if mt == "text/markdown" else "txt")
            entry = {"name": clean_name(name, f"document-{i + 1}.{ext}"), "mediaType": mt, "text": text}
        total += size
        if total > TOTAL_BYTES:
            raise _err(f"the items have at most {TOTAL_BYTES // (1024 * 1024)} MiB together", "inputs_too_large", i,
                       limit=TOTAL_BYTES)
        out.append(entry)
    return out
