"""Offline FilesYard stub loaded by PYTHONPATH while recording filesyard cases.

No socket is opened. Every urllib request is answered from deterministic rules
keyed by the request URL and body, and time.sleep is a no-op so retry paths stay
fast. Fake API keys only; no real credential is read or written.
"""

import hashlib
import io
import json
import time
import urllib.error
import urllib.request


class _Response:
    def __init__(self, body=b"", headers=None):
        self._body = body
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self._body

    def getcode(self):
        return 200

    def close(self):
        return None


class _Opener:
    def open(self, request, timeout=None, *args, **kwargs):
        return fake_urlopen(request, timeout=timeout)


def _http_error(url, code, body=b"", reason="stub reason", headers=None):
    return urllib.error.HTTPError(url, code, reason, headers or {}, io.BytesIO(body))


def _md5_etag(body):
    if isinstance(body, (bytes, bytearray, memoryview)):
        raw = bytes(body)
    elif isinstance(body, str):
        raw = body.encode("utf-8")
    else:
        raw = repr(body).encode("utf-8")
    return '"%s"' % hashlib.md5(raw).hexdigest()


def _api(path, request, timeout=None):
    method = request.get_method()
    headers = {str(k).lower(): v for k, v in request.header_items()}
    body = request.data
    if path == "/redirect":
        raise _http_error(request.full_url, 302, b"moved", "Found")
    if path == "/retry429":
        raise _http_error(request.full_url, 429, b'{"msg": "slow down"}', "Too Many Requests")
    if path == "/retry500":
        raise _http_error(request.full_url, 500, b"down", "server down")
    if path == "/retry503":
        raise _http_error(
            request.full_url, 503, b'{"status": 503, "msg": "unavailable"}', "Service Unavailable"
        )
    if path == "/error400":
        raise _http_error(
            request.full_url, 400, b'{"status": 400, "msg": "bad request"}', "Bad Request"
        )
    if path == "/error401":
        raise _http_error(request.full_url, 401, b"denied", "Unauthorized")
    if path == "/error418":
        raise _http_error(
            request.full_url, 418, b'{"status": "teapot", "msg": "bug"}', "I am a teapot"
        )
    if path == "/error403-nojson":
        raise _http_error(request.full_url, 403, b"<html>", "Forbidden")
    if path == "/urlerror":
        raise urllib.error.URLError("offline boom")
    if path == "/timeout":
        raise TimeoutError("timed out")
    if path == "/connection":
        raise ConnectionResetError("reset by peer")
    if path == "/oserror":
        raise OSError(13, "permission denied")
    if path == "/ok-status403":
        return _Response(b'{"status": 403, "msg": "key rejected"}')
    if path == "/ok-status403-none":
        return _Response(b'{"status": 403}')
    if path == "/ok-status201":
        return _Response(b'{"status": 201, "msg": "created"}')
    if path == "/ok-empty":
        return _Response(b"")
    if path == "/ok-nojson":
        return _Response(b"not json")
    if path == "/ok-list":
        return _Response(b"[1, 2]")
    if path == "/ok-nan":
        return _Response(b'{"status": 200, "result": NaN}')
    if path == "/ok-resultnull":
        return _Response(b'{"status": 200}')
    if path == "/ok-resultstr":
        return _Response(b'{"status": 200, "result": "saved"}')
    if path == "/ok-unicode":
        return _Response('{"status": 200, "result": "ok-\u00fc"}'.encode("utf-8"))
    if isinstance(body, (bytes, bytearray)):
        try:
            body_text = bytes(body).decode("utf-8")
        except UnicodeDecodeError:
            body_text = "<binary:%d>" % len(body)
    else:
        body_text = None
    result = {
        "method": str(method),
        "path": path,
        "content_type": headers.get("content-type"),
        "accept": headers.get("accept"),
        "user_agent": headers.get("user-agent"),
        "has_key": "x-api-key" in headers,
        "has_data": body is not None,
        "body": body_text,
        "body_type": type(body).__name__ if body is not None else None,
    }
    return _Response(json.dumps({"status": 200, "result": result}).encode("utf-8"))


def _storage(url, request):
    body = request.data
    if "/storage-redirect" in url:
        raise _http_error(url, 302, b"moved", "Found")
    if "/storage-500" in url:
        raise _http_error(url, 500, b"oops", "Server Error")
    if "/storage-404" in url:
        raise _http_error(url, 404, b"missing", "Not Found")
    if "/storage-noetag" in url:
        return _Response(b"", {})
    if "/storage-emptyetag" in url:
        return _Response(b"", {"ETag": ""})
    if "/storage-badetag" in url:
        return _Response(b"", {"ETag": '"not-a-md5"'})
    if "/storage-unquoted" in url:
        return _Response(b"", {"ETag": hashlib.md5(b"x").hexdigest()})
    return _Response(b"", {"ETag": _md5_etag(body)})


def fake_urlopen(url_or_request, data=None, timeout=None, *args, **kwargs):
    url = getattr(url_or_request, "full_url", None) or str(url_or_request)
    if url.startswith("https://filesyard.com/api"):
        return _api(url[len("https://filesyard.com/api"):], url_or_request, timeout)
    return _storage(url, url_or_request)


def fake_build_opener(*args, **kwargs):
    return _Opener()


def fake_sleep(seconds):
    return None


urllib.request.urlopen = fake_urlopen
urllib.request.build_opener = fake_build_opener
time.sleep = fake_sleep
