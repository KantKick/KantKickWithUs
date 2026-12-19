"""Offline store stub loaded by PYTHONPATH while recording steamapi cases."""

import os
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
RESPONSES = os.path.join(ROOT, "responses")


class _Response:
    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self._body

    def close(self):
        return None


def _read(name, default=b""):
    path = os.path.join(RESPONSES, name)
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError:
        return default


def fake_urlopen(url_or_request, data=None, timeout=None, *args, **kwargs):
    url = getattr(url_or_request, "full_url", None) or str(url_or_request)
    parts = urllib.parse.urlsplit(url)
    if parts.hostname != "store.steampowered.com":
        raise urllib.error.URLError("offline stub: %s" % url)
    query = urllib.parse.parse_qs(parts.query)
    if parts.path == "/api/appdetails":
        appid = (query.get("appids") or [""])[0]
        body = _read("appdetails_%s.json" % appid, b"{}")
    elif parts.path == "/api/storesearch/":
        term = (query.get("term") or [""])[0]
        if term == "zzz" or term == "yyy" or term == "json" or term.isdigit():
            body = _read("storesearch_empty.json", b'{"items": []}')
        else:
            body = _read("storesearch.json", b'{"items": []}')
    elif parts.path == "/search/suggest":
        term = (query.get("term") or [""])[0]
        if term == "zzz":
            body = _read("suggest_data.html")
        elif term == "yyy":
            body = _read("suggest_path.html")
        elif term == "json":
            body = _read("suggest_json.json")
        else:
            body = _read("suggest_empty.html")
    else:
        raise urllib.error.URLError("offline stub: unknown path %s" % parts.path)
    return _Response(body)


marker = os.environ.get("ZAKU_STUB_MARKER")
if marker:
    with open(marker, "a", encoding="utf-8") as handle:
        handle.write("loaded\n")

urllib.request.urlopen = fake_urlopen
