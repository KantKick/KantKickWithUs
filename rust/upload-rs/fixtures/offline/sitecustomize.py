"""Offline network stub loaded by PYTHONPATH while recording upload cases.

No socket is opened. FilesYard account checks are answered by key, and the
status feed is answered from committed JSON fixtures selected by the timeout
value: the liveness caller passes the timeout through to urllib unchanged.
"""

import io
import json
import os
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
RESPONSES = os.path.join(ROOT, "responses")


def _read(name):
    with open(os.path.join(RESPONSES, name), "rb") as handle:
        return handle.read()


class _Response:
    def __init__(self, body, status=200, headers=None):
        self._body = body
        self._status = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self._body

    def getcode(self):
        return self._status

    def close(self):
        return None


class _Opener:
    def open(self, request, timeout=None, *args, **kwargs):
        return fake_urlopen(request, timeout=timeout)


def _http_error(url, code, body=b"", headers=None):
    return urllib.error.HTTPError(
        url, code, "stub error", headers or {}, io.BytesIO(body)
    )


def _filesyard(url, key):
    key = (key or "").strip()
    if key == "good-key":
        return _Response(_read("filesyard_good.json"), 200)
    if key == "nested-good":
        body = b'{"result": {"id": 7}, "status": "200"}'
        return _Response(body, 200)
    if key == "server-msg":
        body = b'{"status": 403, "msg": "Invalid or used API key"}'
        raise _http_error(url, 403, body)
    if key == "message-field":
        body = b'{"message": "  key rejected  "}'
        raise _http_error(url, 401, body)
    if key == "redirect-key":
        raise _http_error(url, 302, b"", {"Location": "https://elsewhere.example/"})
    if key == "html-key":
        return _Response(b"<html>Forbidden</html>", 200)
    if key == "list-key":
        return _Response(b"[1, 2]", 200)
    if key == "empty-msg":
        raise _http_error(url, 500, b"")
    if key == "nonint-status":
        return _Response(b'{"status": "abc", "msg": "weird"}', 200)
    if key == "offline-key":
        raise urllib.error.URLError("offline-stub-name-resolution")
    if key == "timeout-key":
        raise TimeoutError("timed out")
    if key == "oserror-key":
        raise OSError(13, "Permission denied")
    raise urllib.error.URLError("offline stub: unknown FilesYard key")


def _status(timeout):
    if timeout == 503:
        raise _http_error("https://www.matchaup.my/api/status", 503, b"down")
    if timeout == 418:
        return _Response(b"<html>teapot</html>", 200)
    if timeout == 409:
        return _Response(b"[]", 200)
    if timeout == 499:
        raise urllib.error.URLError("status feed unreachable")
    if timeout == 408:
        raise TimeoutError("status feed timed out")
    if timeout == 204:
        return _Response(_read("status_sparse.json"), 200)
    return _Response(_read("status_main.json"), 200)


def fake_urlopen(url_or_request, data=None, timeout=None, *args, **kwargs):
    url = getattr(url_or_request, "full_url", None) or str(url_or_request)
    headers = getattr(url_or_request, "headers", {}) or {}
    lower = {str(k).lower(): v for k, v in headers.items()}
    if url == "https://filesyard.com/api/account/info":
        return _filesyard(url, lower.get("x-api-key"))
    if url == "https://www.matchaup.my/api/status":
        return _status(timeout)
    raise urllib.error.URLError("offline stub: unexpected url %s" % url)


def fake_build_opener(*args, **kwargs):
    return _Opener()


urllib.request.urlopen = fake_urlopen
urllib.request.build_opener = fake_build_opener
