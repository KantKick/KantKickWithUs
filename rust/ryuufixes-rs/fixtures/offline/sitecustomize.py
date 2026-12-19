"""Offline Ryuu stub loaded by PYTHONPATH while recording ryuufixes cases.

No socket is opened. Every urllib request is answered from deterministic rules
keyed by the request URL and headers. Fake credentials only; no real credential
is read or written.
"""

import io
import json
import urllib.error
import urllib.parse
import urllib.request
import zipfile

BASE = "https://generator.ryuu.lol"
CATALOGUE = BASE + "/files/fixes.json"

_CATALOGUE = [
    {
        "appid": "100",
        "name": "  Test Game One  ",
        "fixes": [
            {
                "href": "https://generator.ryuu.lol/fixes/one-voices38.zip",
                "filename": "one-voices38.zip",
                "size": " 210.5 MB ",
                "badges": [" Bypass ", "", 5, None, "Fix"],
            },
            {
                "href": " https://generator.ryuu.lol/fixes/one-extra.zip ",
                "filename": " one-extra.zip ",
                "extra_steps": "  Install the patch first  ",
                "badges": [],
            },
            {
                "href": "https://generator.ryuu.lol/fixes/one-rare.rar",
                "filename": "one-rare.RAR",
                "size": "",
                "badges": ["Rare"],
            },
        ],
    },
    {
        "appid": " 200 ",
        "name": "Second",
        "fixes": [
            {
                "href": "https://generator.ryuu.lol/fixes/two.zip",
                "filename": "two.zip",
                "extra_steps": "   ",
                "size": None,
                "badges": "ab",
            }
        ],
    },
    {
        "appid": "300",
        "name": "",
        "fixes": [
            {
                "href": "h",
                "filename": "f.zip",
                "extra_steps": 5,
                "badges": {"k": 1},
            }
        ],
    },
]


def _zip_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("readme.txt", "hello")
        archive.writestr("folder/file.txt", "world")
    return buf.getvalue()


_VALID_ZIP = _zip_bytes()


class _Response:
    def __init__(self, status, body, headers=None):
        self.status = status
        self._body = body
        self._pos = 0
        self.headers = headers or {}

    def read(self, size=-1):
        if size is None or size < 0:
            chunk = self._body[self._pos:]
            self._pos = len(self._body)
            return chunk
        chunk = self._body[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _http_error(url, code, body=b"", reason="stub reason"):
    if isinstance(body, str):
        body = body.encode("utf-8")
    return urllib.error.HTTPError(url, code, reason, {}, io.BytesIO(body))


def _check(url, headers):
    cookie = headers.get("cookie", "")
    key = headers.get("x-auth-key", "")
    blob = cookie + "|" + key
    if "down" in blob:
        raise urllib.error.URLError("offline boom")
    if "timeout" in blob:
        raise TimeoutError("timed out")
    if "oserr" in blob:
        raise OSError(13, "permission denied")
    if "html" in blob:
        raise _http_error(url, 401, b"<html>login</html>", "Unauthorized")
    if "bad401" in blob:
        raise _http_error(
            url, 401, b'{"error": "Invalid or expired session"}', "Unauthorized"
        )
    if "list404" in blob:
        raise _http_error(url, 404, b"[]", "Not Found")
    if "list500" in blob:
        raise _http_error(url, 500, b"[]", "Server Error")
    if "nul" in blob:
        raise _http_error(url, 404, b"null", "Not Found")
    if "num" in blob:
        raise _http_error(url, 404, b"5", "Not Found")
    if "badjson" in blob:
        raise _http_error(url, 404, b"<html>not json</html>", "Not Found")
    if "utf8" in blob:
        raise _http_error(url, 404, b'\xff\xfe{"error":"x"}', "Not Found")
    if "err500" in blob:
        raise _http_error(url, 500, b'{"error": "boom"}', "Server Error")
    if "ok200err" in blob:
        return _Response(200, b'{"error": "Fine"}')
    if "ok200" in blob:
        return _Response(200, b'{"error": ""}')
    if "white" in blob:
        raise _http_error(url, 404, b' {"error": " x "} ', "Not Found")
    raise _http_error(url, 404, b'{"error": "Game not found"}', "Not Found")


def _request(url, headers):
    key = headers.get("x-auth-key")
    if key is None:
        raise _http_error(url, 403, b"<html>403 Forbidden</html>", "Forbidden")
    if key == "down":
        raise urllib.error.URLError("offline boom")
    if key == "timeout":
        raise TimeoutError("timed out")
    if key == "oserr":
        raise OSError(13, "permission denied")
    if key == "bad-401":
        raise _http_error(
            url, 401, b'{"error":"Invalid or expired auth key"}', "Unauthorized"
        )
    if key == "bad-err":
        raise _http_error(
            url, 403, b'{"error":"Invalid or expired auth key"}', "Forbidden"
        )
    if key == "bad-json":
        raise _http_error(url, 403, b"<html>Forbidden</html>", "Forbidden")
    if key == "bad-empty":
        raise _http_error(url, 403, b"", "Forbidden")
    if key == "bad-list":
        raise _http_error(url, 403, b"[]", "Forbidden")
    if key == "bad-err-empty":
        raise _http_error(url, 403, b'{"error": ""}', "Forbidden")
    if key == "bad-ws":
        raise _http_error(url, 403, b'{"error": "  "}', "Forbidden")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    appid = (query.get("appid") or [""])[0]
    if appid == "400":
        raise _http_error(
            url, 400, b'{"error":"The public branch cannot be requested"}', "Bad Request"
        )
    if appid == "500":
        raise _http_error(url, 500, b"<html>oops</html>", "Server Error")
    if appid == "429":
        raise _http_error(url, 429, b"slow down", "Too Many Requests")
    if appid == "502":
        raise _http_error(url, 502, b"bad gateway", "Bad Gateway")
    return _Response(200, b' {"message":"Already the latest version"}\n')


def _fixes(url):
    if "/401json" in url:
        raise _http_error(
            url, 401, b'{"error":"Invalid or expired auth key"}', "Unauthorized"
        )
    if "/401html" in url:
        raise _http_error(url, 401, b"<html>login</html>", "Unauthorized")
    if "/403" in url:
        raise _http_error(url, 403, b'{"error":"Forbidden"}', "Forbidden")
    if "/404" in url:
        raise _http_error(url, 404, b"not here", "Not Found")
    if "/500" in url:
        raise _http_error(url, 500, b"server broke", "Server Error")
    if "/down" in url:
        raise urllib.error.URLError("offline boom")
    if "/timeout" in url:
        raise TimeoutError("timed out")
    if "/oserror" in url:
        raise OSError(13, "permission denied")
    if "/html" in url:
        body = b"<html>error page</html>"
        return _Response(200, body, {"Content-Length": str(len(body))})
    if "/empty" in url:
        return _Response(200, b"", {"Content-Length": "0"})
    if "/badzip" in url:
        body = b"PK\x03\x04garbage"
        return _Response(200, body, {"Content-Length": str(len(body))})
    if "/trunc" in url:
        return _Response(200, _VALID_ZIP, {"Content-Length": str(len(_VALID_ZIP) + 10)})
    if "/nolen" in url:
        return _Response(200, _VALID_ZIP)
    if "/badlen" in url:
        return _Response(200, _VALID_ZIP, {"Content-Length": "abc"})
    if "/fixes/" in url or ".zip" in url:
        return _Response(200, _VALID_ZIP, {"Content-Length": str(len(_VALID_ZIP))})
    raise _http_error(url, 404, b"not there", "Not Found")


_CATALOGUE_CALLS = {}


def _side():
    """Which side of the comparison is calling: the original file, or the port.

    The port reaches urllib from Rust, so no frame is in ryuufixes.py. Counting
    each side separately keeps the n-th catalogue fetch of the original and the
    n-th of the port on the same answer."""
    import sys

    frame = sys._getframe(1)
    while frame is not None:
        if frame.f_code.co_filename.replace("\\", "/").endswith("/ryuufixes.py"):
            return "original"
        frame = frame.f_back
    return "port"


def fake_urlopen(url_or_request, data=None, timeout=None, *args, **kwargs):
    url = getattr(url_or_request, "full_url", None) or str(url_or_request)
    headers = {}
    if hasattr(url_or_request, "header_items"):
        headers = {str(k).lower(): v for k, v in url_or_request.header_items()}
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError("unknown url type: %r" % url)
    if url == CATALOGUE:
        side = _side()
        n = _CATALOGUE_CALLS.get(side, 0) + 1
        _CATALOGUE_CALLS[side] = n
        if n % 4 == 1:
            return _Response(200, b"<html>proxy error page</html>")
        body = json.dumps(_CATALOGUE, ensure_ascii=False).encode("utf-8")
        return _Response(200, body, {"Content-Length": str(len(body))})
    if url.startswith(BASE + "/api/download/"):
        return _check(url, headers)
    if url.startswith(BASE + "/request"):
        return _request(url, headers)
    return _fixes(url)


urllib.request.urlopen = fake_urlopen
