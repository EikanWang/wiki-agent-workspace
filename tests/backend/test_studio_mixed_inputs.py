"""Studio's mixed inputs: ordered UTF-8 documents (text, JSON, XML) and pictures (PNG, JPEG, WebP decoded by
Pillow), with their limits, cleaned names and field-level errors."""

import base64
import io

import pytest
from PIL import Image

from backend.app.errors import ApiError
from backend.app.studio import mixed_inputs as mi


def _picture(fmt: str, size=(4, 3)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 90)).save(buf, format=fmt)
    return buf.getvalue()


def _url(mt: str, raw: bytes) -> str:
    return f"data:{mt};base64," + base64.b64encode(raw).decode()


def _fails(raw, code: str, location: str | None = None) -> ApiError:
    with pytest.raises(ApiError) as e:
        mi.parse_items(raw)
    assert e.value.status == 400 and e.value.code == code, (e.value.code, e.value.message)
    if location is not None:
        assert e.value.location == location
    return e.value


def test_mixed_documents_and_pictures_keep_their_order_and_content():
    png, jpg, webp = _picture("PNG"), _picture("JPEG"), _picture("WEBP")
    items = [
        {"name": "notes.md", "mediaType": "text/markdown", "text": "# Ünïcode ✓\n"},
        {"name": "a.png", "mediaType": "image/png", "data_url": _url("image/png", png)},
        {"name": "data.json", "mediaType": "application/json; charset=UTF-8", "text": '{"a": [1, 2, {"b": null}]}'},
        {"name": "p.jpg", "mediaType": "image/jpeg", "data_url": _url("image/jpeg", jpg)},
        {"name": "feed.xml", "mediaType": "application/atom+xml", "text": "<?xml version='1.0'?><feed><e a='1'/></feed>"},
        {"name": "w.webp", "mediaType": "IMAGE/WEBP", "data_url": _url("image/webp", webp)},
        {"name": "ld.json", "mediaType": "application/ld+json", "text": "[]"},
        {"name": "notes.md", "mediaType": "text/markdown", "text": "repeated"},
        {"name": "page.html", "mediaType": "text/html", "text": "<p>not checked as XML<br></p>"},
        {"name": "t.xml", "mediaType": "text/xml", "text": "<!DOCTYPE r><r/>"},
        {"name": "a.csv", "mediaType": "text/csv", "text": "a,b\r\n1,2\t3\n"},
    ]
    out = mi.parse_items(items)
    assert [o["name"] for o in out] == [i["name"] for i in items]
    assert [o["mediaType"] for o in out] == [
        "text/markdown", "image/png", "application/json", "image/jpeg", "application/atom+xml", "image/webp",
        "application/ld+json", "text/markdown", "text/html", "text/xml", "text/csv"]
    assert out[1]["data"] == png and out[3]["data"] == jpg and out[5]["data"] == webp
    assert out[0]["text"] == "# Ünïcode ✓\n" and "data" not in out[0] and "text" not in out[1]
    assert set(out[1]) == {"name", "mediaType", "data"} and set(out[0]) == {"name", "mediaType", "text"}
    assert mi.parse_items(None) == [] and mi.parse_items([]) == []


def test_names_are_cleaned_and_defaulted():
    png = _url("image/png", _picture("PNG"))
    out = mi.parse_items([
        {"name": "../../etc/pa\x00ss\u202ewd", "mediaType": "text/plain", "text": "x"},
        {"mediaType": "text/plain", "text": "x"},
        {"name": "  \x01 ", "mediaType": "image/png", "data_url": png},
        {"name": "a\\b  c.json", "mediaType": "application/json", "text": "1"},
        {"name": "x" * 500, "mediaType": "text/plain", "text": ""},
        {"name": "a\ud800b\udfff.txt", "mediaType": "text/plain", "text": ""},
        {"name": "\udc80", "mediaType": "text/plain", "text": ""},
    ])
    for o in out:
        o["name"].encode("utf-8")
    assert out[5]["name"] == "ab.txt" and out[6]["name"] == "document-7.txt"
    assert out[0]["name"] == "_.._etc_passwd"
    assert out[1]["name"] == "document-2.txt"
    assert out[2]["name"] == "image-3.png"
    assert out[3]["name"] == "a_b c.json"
    assert len(out[4]["name"]) == mi.NAME_CHARS
    _fails([{"name": 3, "mediaType": "text/plain", "text": ""}], "invalid_input", "items[0].name")


def test_shape_and_media_type_errors_name_their_field():
    _fails("x", "invalid_input", "items")
    _fails([1], "invalid_input", "items[0]")
    _fails([{"mediaType": "text/plain"}], "invalid_input", "items[0]")
    e = _fails([{"mediaType": "text/plain", "text": "a"}, {"mediaType": "text/plain", "text": "a", "data_url": "x"}],
               "invalid_input", "items[1]")
    assert e.details["index"] == 1
    for mt in (None, "", "text", "application/pdf", "image/gif", "text/plain; charset=latin-1", "a/b/c"):
        e = _fails([{"mediaType": mt, "text": "x"}], "unsupported_media_type", "items[0].mediaType")
        assert e.details == {"index": 0, "field": "mediaType"}
    _fails([{"mediaType": "text/plain", "data_url": _url("image/png", _picture("PNG"))}],
           "unsupported_media_type", "items[0].mediaType")
    _fails([{"mediaType": "image/png", "text": "x"}], "unsupported_media_type", "items[0].mediaType")
    _fails([{"mediaType": "text/plain", "text": 5}], "invalid_document", "items[0].text")


@pytest.mark.parametrize("mt,text", [
    ("application/json", "{"),
    ("application/json", "NaN"),
    ("application/vnd.x+json", "[1,]"),
    ("application/json", "[" * 1000 + "]" * 1000),
    ("application/xml", "<a><b></a>"),
    ("application/xml", ""),
    ("application/rss+xml", "<rss>"),
    ("application/xml", '<!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><l>&b;</l>'),
    ("application/xml", '<!DOCTYPE l [<!ENTITY x SYSTEM "file:///etc/passwd">]><l>&x;</l>'),
    ("application/xml", '<!DOCTYPE l SYSTEM "http://127.0.0.1/x.dtd"><l>&x;</l>'),
    ("application/xml", "<l>&undefined;</l>"),
    ("application/xml", '<?xml version="1.0" encoding="unknown"?><r/>'),
    ("application/xml", "<?xml version='1.0' encoding='ISO-8859-1'?><r>é</r>"),
    ("text/xml", '<?xml version="1.0" encoding="UTF-16"?><r/>'),
    ("text/vnd.example+json", "{not json"),
    ("text/vnd.example+json", "NaN"),
    ("text/vnd.example+xml", "<a>"),
    ("application/xml", '<?xml version="1.0" encoding="US-ASCII"?><r>é</r>'),
    ("text/xml", "<?xml version='1.0' encoding='ascii'?><r a='✓'/>"),
    ("text/plain; charset=us-ascii", "caf\u00e9"),
    ("text/plain; charset=ASCII", "\ufeffhi"),
    ("application/json; charset=\"us-ascii\"", '{"a": "ü"}'),
    ("application/xml; charset=us-ascii", "<r>✓</r>"),
    ("text/plain", "nul\x00byte"),
    ("text/plain", "lone \ud800 surrogate"),
])
def test_invalid_documents_are_refused_safely(mt, text):
    e = _fails([{"name": "d", "mediaType": mt, "text": text}], "invalid_document", "items[0].text")
    assert e.details["field"] == "text"


def test_xml_and_json_under_utf8_declarations_and_text_suffix_types():
    out = mi.parse_items([
        {"mediaType": "application/xml", "text": '<?xml version="1.0" encoding="UTF-8"?><r>ü ✓</r>'},
        {"mediaType": "application/xml", "text": "\ufeff<?xml version='1.0' encoding='utf8'?><r/>"},
        {"mediaType": "text/xml; charset=utf-8", "text": '<?xml version="1.0" encoding="us-ascii"?><r/>'},
        {"mediaType": "application/xml", "text": "<?xml version='1.0'?><r>é</r>"},
        {"mediaType": "text/vnd.example+json", "text": '{"ok": true}'},
    ])
    assert [o["mediaType"] for o in out] == ["application/xml", "application/xml", "text/xml", "application/xml",
                                             "text/vnd.example+json"]
    assert len(mi.parse_items([
        {"mediaType": "text/plain; charset=us-ascii", "text": "plain ascii\n"},
        {"mediaType": "application/json; charset=ascii", "text": '{"a": "\\u00fc"}'},
        {"mediaType": "application/xml", "text": "<?xml version='1.0' encoding='ASCII'?><r>&#233;</r>"},
        {"mediaType": "text/plain; charset=utf-8", "text": "café"},
    ])) == 4
    e = _fails([{"mediaType": "text/plain; charset=us-ascii", "text": "café"}], "invalid_document", "items[0].text")
    assert "ASCII" in e.message
    e = _fails([{"mediaType": "application/xml", "text": '<?xml version="1.0" encoding="unknown"?><r/>'}],
               "invalid_document", "items[0].text")
    assert "UTF-8" in e.message and e.details["syntax"] == "xml"


def test_document_limits_are_utf8_bytes():
    mi.parse_items([{"mediaType": "text/plain", "text": "a" * mi.DOC_BYTES}])
    _fails([{"mediaType": "text/plain", "text": "a" * (mi.DOC_BYTES + 1)}], "document_too_large", "items[0].text")
    _fails([{"mediaType": "text/plain", "text": "é" * (mi.DOC_BYTES // 2 + 1)}], "document_too_large", "items[0].text")


def test_item_count_and_aggregate_limits():
    mi.parse_items([{"mediaType": "text/plain", "text": "x"}] * mi.ITEMS)
    _fails([{"mediaType": "text/plain", "text": "x"}] * (mi.ITEMS + 1), "too_many_inputs", "items")
    # 4 MiB noise PNGs (incompressible): four fit in 16 MiB with the docs, the fifth does not
    import os
    big = Image.frombytes("RGB", (1024, 1365), os.urandom(1024 * 1365 * 3))
    buf = io.BytesIO()
    big.save(buf, format="PNG", compress_level=0)
    raw = buf.getvalue()
    assert 4 * 1024 * 1024 - 100_000 < len(raw) <= mi.IMAGE_BYTES
    url = _url("image/png", raw)
    ok = [{"mediaType": "image/png", "data_url": url}] * (mi.TOTAL_BYTES // len(raw))
    assert len(mi.parse_items(ok)) == len(ok)
    n = len(ok)
    e = _fails(ok + [{"mediaType": "image/png", "data_url": url}], "inputs_too_large", f"items[{n}]")
    assert e.details["limit"] == mi.TOTAL_BYTES


def test_pictures_are_decoded_for_real():
    png = _picture("PNG")
    good = _url("image/png", png)
    assert mi.decode_picture(good) == ("image/png", png)
    assert mi.decode_picture(_url("image/jpg", _picture("JPEG")))[0] == "image/jpeg"
    bad = [
        "https://example.com/a.png",
        "data:image/gif;base64," + base64.b64encode(_picture("GIF")).decode(),
        "data:image/png;base64,***",
        "data:image/png;base64,",
        _url("image/png", png[:40]),  # header only: truncated
        _url("image/png", png[:-20]),
        _url("image/png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64),  # magic only
        _url("image/png", _picture("JPEG")),  # type mismatch
        _url("image/webp", b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 30),
        _url("image/jpeg", b"\xff\xd8\xff" + b"\x00" * 50),
    ]
    for u in bad:
        with pytest.raises(ApiError) as e:
            mi.decode_picture(u)
        assert e.value.code == "invalid_image" and e.value.location == "data_url", u[:40]
    with pytest.raises(ApiError) as e:
        mi.decode_picture(123)
    assert e.value.code == "invalid_image"
    e = _fails([{"mediaType": "image/jpeg", "data_url": good}], "invalid_image", "items[0].data_url")
    assert e.details == {"index": 0, "field": "data_url"}
    _fails([{"mediaType": "image/png", "data_url": _url("image/png", png[:-20])}], "invalid_image", "items[0].data_url")


def test_picture_size_and_pixel_limits():
    over = "data:image/png;base64," + "A" * ((mi.IMAGE_BYTES + 2) // 3 * 4 + 4)
    _fails([{"mediaType": "image/png", "data_url": over}], "image_too_large", "items[0].data_url")
    with pytest.raises(ApiError) as e:
        mi.decode_picture(_url("image/png", _picture("PNG")), limit=10)
    assert e.value.code == "image_too_large"
    # a tiny, highly compressed PNG declaring a huge canvas is refused before its pixels are decoded
    buf = io.BytesIO()
    Image.new("1", (10_000, 10_000)).save(buf, format="PNG")
    assert len(buf.getvalue()) < mi.IMAGE_BYTES
    _fails([{"mediaType": "image/png", "data_url": _url("image/png", buf.getvalue())}], "image_too_large",
           "items[0].data_url")


def test_any_combination_and_count_of_repeated_kinds_keeps_order_and_content():
    png, jpg, webp = (_url(mt, _picture(f)) for mt, f in (("image/png", "PNG"), ("image/jpeg", "JPEG"), ("image/webp", "WEBP")))
    kinds = [
        {"name": "t.txt", "mediaType": "text/plain", "text": "plain"},
        {"name": "p.png", "mediaType": "image/png", "data_url": png},
        {"name": "d.json", "mediaType": "application/json", "text": '{"k": [1]}'},
        {"name": "d.xml", "mediaType": "application/xml", "text": "<r k='1'/>"},
        {"name": "j.jpg", "mediaType": "image/jpeg", "data_url": jpg},
        {"name": "c.yaml", "mediaType": "application/x-yaml", "text": "a: 1\n"},
        {"name": "w.webp", "mediaType": "image/webp", "data_url": webp},
    ]
    for k in range(1, mi.ITEMS + 1):  # every count, each kind repeated, in rotating orders
        items = [dict(kinds[(i * 3 + k) % len(kinds)]) for i in range(k)]
        out = mi.parse_items(items)
        assert [(o["name"], o["mediaType"]) for o in out] == [
            (i["name"], "application/x-yaml" if i["name"] == "c.yaml" else i["mediaType"]) for i in items]
        assert all(("data" in o) == ("data_url" in i) for o, i in zip(out, items))
        assert all(o.get("text") == i.get("text") for o, i in zip(out, items) if "text" in i)
    only = mi.parse_items([kinds[1]] * mi.ITEMS)
    assert len(only) == mi.ITEMS and len({o["data"] for o in only}) == 1


@pytest.mark.parametrize("mt", [
    "application/yaml", "application/x-yaml", "application/vnd.example+yaml", "application/toml",
    "application/javascript", "application/x-sh", "application/sql", "application/csv", "application/x-ndjson",
    "application/typescript", "application/x-python", "text/x-typescript", "application/x-tex; charset=utf-8",
])
def test_other_plain_text_formats_are_documents(mt):
    out = mi.parse_items([{"name": "", "mediaType": mt, "text": "a: 1\n{not: json\n<not xml"}])
    assert out == [{"name": "document-1.txt", "mediaType": mt.split(";")[0], "text": "a: 1\n{not: json\n<not xml"}]


@pytest.mark.parametrize("mt", ["application/pdf", "application/octet-stream", "application/zip",
                                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                                "image/svg+xml", "application/x-yaml; charset=latin-1"])
def test_binary_and_unknown_application_types_stay_refused(mt):
    _fails([{"mediaType": mt, "text": "x"}], "unsupported_media_type", "items[0].mediaType")


def test_a_json_document_may_start_with_a_byte_order_mark():
    out = mi.parse_items([{"mediaType": "application/json", "text": '\ufeff{"a": 1}'}])
    assert out[0]["text"] == '\ufeff{"a": 1}'
    _fails([{"mediaType": "application/json", "text": "\ufeff"}], "invalid_document", "items[0].text")
    _fails([{"mediaType": "application/json", "text": '{"a": 1}\ufeff'}], "invalid_document", "items[0].text")
