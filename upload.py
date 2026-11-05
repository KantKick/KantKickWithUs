"""Send a packed build to a public file host, and get a link back.

`zaku archive` produces a file that is the whole point of being able to send
it, and until now the only way to send it was to open a browser. This module is
the other end of that: it takes the file, streams it to one or more hosts, and
returns the links.

**Every host that takes a file publishes a request contract.** FileDitch, 0807,
DropDrive, VikingFile, FilesYard and Origrid each document an endpoint, a body
and an answer, which is what makes them implementable. Mocha's API docs are
rendered in the browser and its upload endpoint (`/api/files/transfers`)
answers `401` without an account, so there is nothing to implement from. A
guessed endpoint and a guessed body is a request that cannot work, and `HOSTS`
says so by name rather than leaving it out and letting the operator wonder why
the table is short one.

**Nothing is buffered whole.** A game archive is tens of gigabytes and this
runs on the same machine that just compressed it. Every body is either a file
object read a block at a time or, for DropDrive's part protocol, exactly one
part at a time. The only bytes held in memory are the multipart envelope,
the small JSON answers, and one part.

**Where a host hands out one URL per part, several parts are in flight at
once** -- `PARALLEL` of them, and `zaku upload --parallel N` says how many. That
is where the time goes on a 40 GB archive: the parts are independent requests to
the same storage node, so sending them one after another waits on the round trip
the same number of times it waits on the bytes. The parts are *not* buffered to
get there -- each one streams from its own handle through `_Meter`, so four at
once costs four blocks of memory rather than four parts. FileDitch and 0807 take
one body and ignore the setting, because a host with no parts has nothing to
overlap.

**The bytes go over `urllib`.** No `requests`, for the reason every other
module here gives: a machine that has Python has this. That means the wire
format is written out by hand -- multipart, Content-Length, the proof-of-work
-- and it is written where a check can read it back, which is the part that
matters: `zaku_check`'s `_upload_checks` parses the bodies this produces.

**Progress is a rate, not a spinner.** An upload that says nothing for forty
minutes is indistinguishable from one that has hung, so `_Progress` prints a
line every few seconds with the bytes sent and the rate. `--quiet` drops it,
like every other note.

Two rules are enforced before any socket opens, because both are cheap to
check and expensive to discover at 99%:

- **a file bigger than the host's limit is refused by name**, with the limit
  and the host in the message, rather than by spending an hour getting a `413`;
- **an unknown host is a refusal, not a fallback.** `--to fileditchh` uploading
  to FileDitch anyway is a wrong answer with nothing to show it, which is the
  same defect `archive.find_tool` documents for `--format`.

The tokens these hosts accept (`Authorization: Bearer ...`) are read from a
flag or `$ZAKU_UPLOAD_TOKEN` and written only into the header. **Never into a
URL**: FileDitch says it explicitly about its own login token -- URLs end up in
logs, histories and Referer headers -- and the check below asserts the string
does not appear in the request URL for exactly that reason.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

import log

USER_AGENT = "zaku/1"

# Per socket operation, not per upload: a 40 GB body is many operations and a
# timeout that covered the whole thing would have to be hours long, which is
# the same as no timeout at all.
TIMEOUT = 60

# The block size for raw bodies and multipart files. One MiB keeps the meter
# responsive without making a syscall per kilobyte.
BLOCK = 1 << 20

# How many parts are in flight at once when a host hands out one URL per part.
# Four is a rate a shared host takes without reading it as abuse, and it is
# already four times the throughput of waiting on each round trip in turn. The
# ceiling exists because this is a flag, and a flag is a number somebody will
# eventually type `999` into.
PARALLEL = 4
MAX_PARALLEL = 16

# A proof-of-work challenge above this is refused rather than solved: 2**32
# hashes is hours in Python and a host that asks for it is either broken or
# asking for something this tool should not spend an evening on.
MAX_POW_BITS = 32

# And an attempt ceiling for the solver itself, so a challenge that does not
# match its own difficulty cannot spin forever.
MAX_POW_TRIES = 1 << 25


class Refused(RuntimeError):
    """The upload will not happen, or did not, and the reason is the answer."""


class _Http(Exception):
    """A non-2xx answer, kept as data so a caller can retry a 429."""

    def __init__(self, code: int, body: bytes, headers: dict[str, str]):
        super().__init__(f"HTTP {code}")
        self.code = code
        self.body = body
        self.headers = headers

    def refused(self, label: str) -> Refused:
        message = _message(self.body)
        wait = self.headers.get("Retry-After") or self.headers.get("retry-after")
        tail = f" (Retry-After {wait})" if wait else ""
        return Refused(f"{label} answered {self.code}{tail}: {message}")


def _message(body: bytes) -> str:
    """The host's own error line, whatever shape it is in."""
    text = body.decode("utf-8", "replace").strip()
    if not text:
        return "no message"
    try:
        data = json.loads(text)
    except ValueError:
        return " ".join(text.split())[:160]
    if isinstance(data, dict):
        # `msg` is the XFileSharing family's word for it, and FilesYard is on
        # that API: its refusals are `{"status":403,"msg":"Invalid or used
        # sess_id"}`, so without this the operator is shown the raw JSON.
        for key in ("error", "message", "msg", "detail", "reason"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:160]
    return json.dumps(data)[:160]


def _json(raw: bytes, label: str) -> dict[str, Any]:
    """JSON, or a refusal that quotes what arrived.

    **A host that starts answering an HTML error page is the failure this
    exists for.** `json.loads` on that raises a `ValueError` from inside a
    stack nobody is reading, and the operator is told about a JSON decoder
    rather than about the host. Here the first line of the page is the answer.
    """
    text = raw.decode("utf-8", "replace").strip()
    try:
        data = json.loads(text)
    except ValueError:
        snippet = " ".join(text.split())[:160] or "an empty body"
        raise Refused(f"{label} answered something that is not JSON: {snippet!r}") from None
    if not isinstance(data, dict):
        raise Refused(f"{label} answered JSON that is not an object: {text[:120]!r}")
    error = data.get("error")
    if isinstance(error, str) and error.strip():
        raise Refused(f"{label}: {error.strip()}")
    return data


# ------------------------------------------------------------------ the wire

def _send_full(request: urllib.request.Request,
               timeout: int) -> tuple[int, bytes, dict[str, str]]:
    """Open `request`; return `(status, body, headers)`. Non-2xx raises `_Http`.

    **The headers are returned because a presigned part upload answers its
    `ETag` in them and nowhere else.** VikingFile's completion names every part
    by the value the node gave it, and a sender that read only the body would
    have to re-upload the part to find out what it was called.
    """
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            headers: dict[str, str] = {}
            try:
                headers = {k: v for k, v in (response.headers or {}).items()}
            except Exception:              # noqa: BLE001 -- a reply with no headers
                pass
            return int(response.getcode() or 200), body, headers
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:                      # noqa: BLE001 -- a status with no body
            body = b""
        headers = {}
        try:
            headers = {k: v for k, v in (exc.headers or {}).items()}
        except Exception:                      # noqa: BLE001
            pass
        raise _Http(exc.code, body, headers) from None
    except urllib.error.URLError as exc:
        host = urllib.parse.urlsplit(request.full_url).netloc
        raise Refused(f"could not reach {host}: {exc.reason}") from None
    except OSError as exc:
        raise Refused(f"the upload to {request.full_url} broke: {exc}") from None


def _send(request: urllib.request.Request, timeout: int) -> tuple[int, bytes]:
    """`_send_full` without the headers, for the senders that ignore them."""
    status, body, _ = _send_full(request, timeout)
    return status, body


def _once(build: Callable[[], urllib.request.Request], label: str,
          timeout: int) -> tuple[int, bytes]:
    """Send, and wait out one `429`.

    Once, not in a loop: a host that is rate-limiting this hard is telling the
    operator something, and a retry loop turns that into a hang. `Retry-After`
    is honoured up to a minute; beyond that the number is the answer.
    """
    try:
        return _send(build(), timeout)
    except _Http as exc:
        if exc.code != 429:
            raise exc.refused(label) from None
        wait = _retry_after(exc.headers)
        log.warn(f"{label} is rate-limiting this; retrying in {wait}s")
        time.sleep(wait)
        try:
            return _send(build(), timeout)
        except _Http as second:
            raise second.refused(label) from None


def _retry_after(headers: dict[str, str]) -> int:
    for key, value in headers.items():
        if key.lower() != "retry-after":
            continue
        try:
            return max(1, min(int(str(value).strip()), 60))
        except (TypeError, ValueError):
            return 5
    return 5


def _header(headers: dict[str, str], name: str) -> str:
    """One response header, matched without case.

    `urllib` hands back whatever case the node wrote -- `ETag`, `Etag`, `etag`
    are all the same header -- and a sender that looked up one spelling would
    report a part the node had accepted as unidentifiable.
    """
    for key, value in headers.items():
        if key.lower() == name.lower():
            return str(value).strip()
    return ""


class _Meter:
    """A file object that counts what has been read out of it.

    `limit` bounds how much it will ever hand back, which is what makes one part
    of a file sendable on its own: the handle is opened once and seeked per
    part, and each body has to stop at its part's end rather than run on into
    the next one -- a node would take those bytes and file them against the
    wrong part number.
    """

    def __init__(self, handle, total: int,
                 progress: Callable[[int, int], None] | None,
                 limit: int | None = None):
        self.handle = handle
        self.total = total
        self.done = 0
        self.progress = progress
        self.limit = limit

    def read(self, size: int = -1) -> bytes:
        want = BLOCK if size is None or size < 0 else size
        if self.limit is not None:
            want = min(want, self.limit - self.done)
            if want <= 0:
                return b""
        block = self.handle.read(want)
        if block:
            self.done += len(block)
            if self.progress:
                self.progress(self.done, self.total)
        return block


class _Stream:
    """A body assembled from bytes and open files, read a block at a time.

    `urllib` accepts a file-like object as `data` as long as `Content-Length`
    is set, and reads it in blocks -- which is what makes a multipart body
    possible without a temporary file of the whole thing. This is that object:
    parts are served in order, a file part is read to exhaustion before the
    next part starts, and a block larger than the caller asked for is kept for
    the next call rather than dropped.
    """

    def __init__(self, parts: Iterable[Any], length: int):
        self._parts = list(parts)
        self._buffer = b""
        self._current = None
        self.length = length

    def read(self, size: int = -1) -> bytes:
        want = BLOCK if size is None or size < 0 else size
        out = bytearray()
        while len(out) < want:
            if self._buffer:
                take = self._buffer[:want - len(out)]
                out += take
                self._buffer = self._buffer[len(take):]
                continue
            if self._current is not None:
                block = self._current.read(BLOCK)
                if block:
                    self._buffer = block
                    continue
                self._current = None
                continue
            if not self._parts:
                break
            part = self._parts.pop(0)
            if isinstance(part, (bytes, bytearray)):
                self._buffer = bytes(part)
            else:
                self._current = part
        return bytes(out)


def _multipart(fields: dict[str, Any], file_field: str, path: Path,
               handle) -> tuple[_Stream, str, int]:
    """`(stream, content type, length)` for one file and a few text fields."""
    boundary = "----zaku" + hashlib.sha256(
        f"{path.name}:{path.stat().st_size}".encode("utf-8")).hexdigest()[:24]
    head = []
    for name, value in fields.items():
        head.append(f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                    f"{value}\r\n")
    # A quote in a filename would end the header's own quoted string early.
    safe = path.name.replace('"', "_").replace("\r", "_").replace("\n", "_")
    head.append(f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{file_field}"; '
                f'filename="{safe}"\r\n'
                f"Content-Type: application/octet-stream\r\n\r\n")
    opening = "".join(head).encode("utf-8")
    closing = f"\r\n--{boundary}--\r\n".encode("utf-8")
    size = path.stat().st_size
    return (_Stream([opening, handle, closing], len(opening) + size + len(closing)),
            f"multipart/form-data; boundary={boundary}",
            len(opening) + size + len(closing))


def _fields(fields: dict[str, Any]) -> tuple[bytes, str]:
    """`(body, content type)` for a form with text fields only.

    `_multipart` is shaped around a file and a few labels; VikingFile's
    completion is the other way round -- no file at all, and one
    `parts[i][ETag]` field per part -- so it gets its own builder rather than a
    file field it would have to be talked out of.
    """
    seed = json.dumps(fields, sort_keys=True, default=str)
    boundary = "----zaku" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
    parts = [f"--{boundary}\r\n"
             f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
             f"{value}\r\n" for name, value in fields.items()]
    parts.append(f"--{boundary}--\r\n")
    return "".join(parts).encode("utf-8"), \
        f"multipart/form-data; boundary={boundary}"


def _clamp_parallel(parallel: int) -> int:
    """A number of parts in flight, held to something a host will accept."""
    try:
        value = int(parallel)
    except (TypeError, ValueError):
        return PARALLEL
    return max(1, min(value, MAX_PARALLEL))


def _part_plan(parts: int, part_size: int, size: int) -> list[tuple[int, int, int]]:
    """`(index, offset, length)` for every part, in file order.

    **The last part is short whenever the file does not divide**, and that is
    the one place a plan can be wrong without anybody noticing until the
    completion: a length assumed to be `part_size` reads past the end of the
    file and sends the next part's bytes under this part's number.
    """
    return [(index, index * part_size,
             min(part_size, size - index * part_size))
            for index in range(parts)]


def _send_part(path: Path, offset: int, length: int, url: str, *,
               method: str, size: int, timeout: int, label: str,
               progress: Callable[[int, int], None] | None = None,
               headers: dict[str, str] | None = None) -> dict[str, str]:
    """Send one part, streamed from its own handle, and answer the headers.

    **Its own handle, not a shared one.** Several parts are in flight at once,
    and `seek` then `read` on one handle from two threads is two parts' bytes
    interleaved under one of their numbers -- an upload that completes and lands
    corrupt, which is the worst shape a failure can take here. Opening per part
    costs one syscall against a request that moves a gigabyte.

    `_Meter` stops the body at the part's end, so what goes on the wire is
    exactly this part without slicing the file in memory first.
    """
    handle = open(path, "rb")
    try:
        handle.seek(offset)
        body = _Meter(handle, length,
                      (lambda done, _total: progress(offset + done, size))
                      if progress else None,
                      limit=length)
        sent = {"Content-Length": str(length), "User-Agent": USER_AGENT}
        sent.update(headers or {})
        request = urllib.request.Request(url, data=body, headers=sent,
                                         method=method)
        try:
            _, _, answered = _send_full(request, timeout)
        except _Http as exc:
            raise exc.refused(label) from None
    finally:
        handle.close()
    return answered


def _in_parallel(tasks: list[tuple[int, Callable[[], None]]], parallel: int,
                 label: str) -> None:
    """Run every task, at most `parallel` at a time.

    **The first failure is the answer and the rest are dropped.** A part that
    failed means the completion cannot name every part, so letting the others
    run spends bandwidth on an upload that is already refused -- but the reason
    reported is the one the failing part raised, not a count of threads that
    stopped.

    `parallel` of 1 runs them in order on this thread, so a host that objects to
    the concurrency can be given one part at a time without a second code path.
    """
    if not tasks:
        return
    workers = max(1, min(_clamp_parallel(parallel), len(tasks)))
    if workers == 1:
        for _index, task in tasks:
            task()
        return
    stop = threading.Event()
    failures: list[BaseException] = []
    pending = list(tasks)
    at = [0]
    gate = threading.Lock()

    def worker() -> None:
        while not stop.is_set():
            with gate:
                if at[0] >= len(pending):
                    return
                task = pending[at[0]][1]
                at[0] += 1
            try:
                task()
            except BaseException as exc:      # noqa: BLE001 -- re-raised below
                with gate:
                    if not failures:
                        failures.append(exc)
                stop.set()
                return

    threads = [threading.Thread(target=worker, daemon=True)
               for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if failures:
        first = failures[0]
        if isinstance(first, Refused):
            raise first
        raise Refused(f"{label}: {first}") from None


# -------------------------------------------------------------- proof of work

def leading_zero_bits(digest: bytes) -> int:
    """How many zero bits `digest` starts with."""
    bits = 0
    for byte in digest:
        if byte == 0:
            bits += 8
            continue
        bits += 8 - byte.bit_length()
        break
    return bits


def solve(prefix: str, bits: int, separator: str = ".") -> int:
    """The smallest nonce where `sha256(prefix + separator + nonce)` has `bits` zeros.

    **The separator is a parameter because the two hosts disagree about it, and
    that was measured rather than read.** 0807 documents `sha256(id + "." +
    nonce)`. DropDrive documents only that anonymous clients "solve" a
    challenge, and its own page scripts do not contain the solver -- so four
    candidate hashes were tried against a fresh challenge and a one-byte file:
    `challenge + nonce`, `challenge + "." + nonce`, `challenge + hex(nonce)` and
    `nonce + challenge`. Only the first opened a session; the dot form -- which
    is 0807's rule, and the one this function defaulted to -- was answered
    `403 Proof of work failed: Invalid proof of work`.

    The number of hashes is 2**bits on average, which is why a 20-bit challenge
    takes a second and a 40-bit one is refused above `MAX_POW_BITS`.
    """
    bits = int(bits)
    if bits <= 0:
        return 0
    if bits > MAX_POW_BITS:
        raise Refused(f"a {bits}-bit proof-of-work challenge is more work than "
                      f"this will do (limit {MAX_POW_BITS}); that is either a "
                      f"broken challenge or a host asking for too much")
    started = time.time()
    for nonce in range(MAX_POW_TRIES):
        digest = hashlib.sha256(f"{prefix}{separator}{nonce}".encode("utf-8")).digest()
        if leading_zero_bits(digest) >= bits:
            log.note(f"solved a {bits}-bit challenge after {nonce + 1} hashes "
                     f"({time.time() - started:.2f}s)")
            return nonce
    raise Refused(f"no nonce solved a {bits}-bit challenge in {MAX_POW_TRIES} "
                  f"tries; the challenge does not match its own difficulty")


# -------------------------------------------------------------------- progress

class _Progress:
    """One line every few seconds: bytes sent, and how fast."""

    def __init__(self, label: str, total: int, every: float = 5.0):
        self.label = label
        self.total = max(int(total), 1)
        self.every = every
        self.started = time.time()
        self.last = 0.0
        # Parts report from several threads at once and each one's count is its
        # own part's, so the line is printed under a lock and is held to the
        # furthest byte seen: a rate that fell whenever a slower part reported
        # would read as an upload going backwards.
        self.seen = 0
        self.lock = threading.Lock()

    def __call__(self, done: int, total: int) -> None:
        with self.lock:
            done = max(int(done), self.seen)
            self.seen = done
            now = time.time()
            if done < total and now - self.last < self.every:
                return
            self.last = now
            elapsed = max(now - self.started, 1e-6)
            rate = done / elapsed
            log.say(f"{self.label}: {_size(done)} of {_size(total)} "
                    f"({done * 100 // max(total, 1)}%) at {_size(int(rate))}/s")


def _size(count: int) -> str:
    value = float(max(int(count), 0))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} TiB"


# ---------------------------------------------------------------------- hosts

@dataclass(frozen=True)
class Host:
    """One place a build can be sent, and what it will take."""

    key: str
    name: str
    url: str
    max_bytes: int
    how: str
    note: str = ""
    # A login token raises some limits. Zero means it does not.
    token_bytes: int = 0
    # How the token travels. `Authorization: Bearer` is what most of these
    # take; the XFileSharing family reads no bearer at all and wants the key in
    # `X-API-KEY`, which is also the header its own documentation recommends
    # over `?key=` for the reason this module gives about URLs.
    auth: str = "bearer"
    # A host with no anonymous upload, so a send without a stored key is refused
    # before a byte moves. Stated per host rather than inferred from `auth`:
    # every other host takes a bearer token where it takes one at all and an
    # unkeyed upload to it still works, so `auth != "bearer"` is not the same
    # question.
    needs_key: bool = False
    implemented: bool = True
    why: str = ""

    def limit(self, token: str) -> int:
        return self.token_bytes if (token and self.token_bytes) else self.max_bytes

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "url": self.url,
                "max_bytes": self.max_bytes, "max_token_bytes": self.token_bytes,
                "how": self.how, "note": self.note, "needs_key": self.needs_key,
                "implemented": self.implemented, "why": self.why}


_HUNDRED_GIB = 100 * (1 << 30)

HOSTS: tuple[Host, ...] = (
    Host("fileditch", "FileDitch", "https://new.fileditch.com",
         150 * (1 << 30),
         "a raw PUT of the file, no envelope",
         "anonymous, no account, 150 GB. Blocks executables by content, which "
         "an archive is not",
         token_bytes=250 * (1 << 30)),
    Host("0807", "0807", "https://0807.st",
         2 * (1 << 30),
         "one multipart POST with a proof-of-work attached",
         "anonymous, 2 GB per POST; a partner token skips the proof-of-work "
         "and raises the limit",
         token_bytes=50 * (1 << 30)),
    Host("dropdrive", "DropDrive", "https://dropdrive.rip",
         200 * (1 << 30),
         "a session, one POST per part, then a complete call",
         "anonymous uploads are allowed and need a proof-of-work; an account "
         "token skips it",
         token_bytes=200 * (1 << 30)),
    Host("vikingfile", "VikingFile", "https://vikingfile.com",
         0,
         "a presigned part plan, one PUT per part, then a complete call",
         "anonymous, and the API publishes no size limit: `get-upload-url` "
         "planned a declared 20 GB as twenty parts of 1 GiB. PolyUploader's "
         "table lists 10 GB for an anonymous upload; the endpoint here did "
         "not, so nothing is refused locally"),
    Host("filesyard", "FilesYard", "https://filesyard.com",
         0,
         "an upload session, one PUT per part straight to storage, then a complete call",
         "an account key in X-API-KEY and no anonymous upload. One POST carries "
         "95 MB, which is not an archive, so this takes the big-file flow "
         "instead: 64 MB parts, sent one at a time, straight to storage",
         auth="x-api-key", needs_key=True),
    Host("origrid", "Origrid", "https://origrid.io",
         0,
         "an upload session, one PUT per presigned part straight to storage, "
         "then a complete call",
         "an account key from the console's API & Webhooks page, sent as "
         "`Authorization: Bearer` or `X-API-Key`, and no anonymous upload. "
         "Its own description is the reason the parts matter: the bytes go "
         "straight to storage and never through its API",
         needs_key=True),
    Host("mocha", "Mocha", "https://mocha.my",
         0,
         "unknown",
         "",
         implemented=False,
         why="its API docs are rendered in the browser rather than served, and "
             "its upload endpoint (/api/files/transfers) answers 401 without an "
             "account. There is no published request body to implement against, "
             "and a guessed one is a request that cannot work."),
)


def available() -> list[dict[str, Any]]:
    """Every host, and whether it can be uploaded to. Never raises."""
    return [host.to_dict() for host in HOSTS]


def find(want: str) -> Host:
    """The host named, or a refusal naming the ones that exist.

    **A named host is a filter, not a hint** -- the same rule `archive.find_tool`
    applies to `--format`. Uploading to FileDitch because `--to fileditchh` was
    not recognised is a wrong answer that looks like a right one.
    """
    key = (want or "").strip().lower()
    if not key:
        raise Refused("no host named")
    for host in HOSTS:
        if host.key == key:
            if not host.implemented:
                raise Refused(f"{host.name} cannot be uploaded to: {host.why}")
            return host
    known = ", ".join(h.key for h in HOSTS if h.implemented)
    raise Refused(f"unknown host {want!r}; this uploads to {known}")


def wanted(hosts: str | Iterable[str] | None) -> list[Host]:
    """The hosts a run should use, defaulting to every implemented one.

    `all` (or `*`) means the same as naming nothing, because `archive --upload`
    documents it and a flag whose documented value is not accepted is a flag
    nobody can use twice.
    """
    if hosts is None or (isinstance(hosts, str) and not hosts.strip()):
        return [h for h in HOSTS if h.implemented]
    items = [hosts] if isinstance(hosts, str) else list(hosts)
    keys: list[str] = []
    for item in items:
        keys += [part for part in str(item).replace(" ", ",").split(",") if part.strip()]
    picked: list[Host] = []
    for key in keys:
        if key.strip().lower() in ("all", "*"):
            picked = [h for h in HOSTS if h.implemented]
            continue
        host = find(key)
        if host not in picked:
            picked.append(host)
    if not picked:
        raise Refused("no host named")
    return picked


@dataclass
class Sent:
    """One host's answer: a link, or a reason there is none."""

    host: str = ""
    name: str = ""
    size: int = 0
    url: str = ""
    deletion: str = ""
    ok: bool = True
    error: str = ""
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"host": self.host, "name": self.name, "size": self.size,
                "url": self.url, "deletion": self.deletion, "ok": self.ok,
                "error": self.error, "notes": list(self.notes)}


def _fileditch(host: Host, path: Path, size: int, token: str, timeout: int,
               progress, parallel: int = PARALLEL) -> Sent:
    """One raw `PUT`. The file *is* the body; there is no envelope to build.

    `parallel` is accepted and ignored: this host takes one body, so there are
    no parts to overlap.
    """
    url = f"{host.url}/upload.php?filename={urllib.parse.quote(path.name, safe='')}"

    # Opened inside `build` so a retry reads the file from the start again, and
    # kept here so the handle is closed even when the host answers early -- the
    # body may never be read to the end, and a leaked handle per upload is a
    # leak in a loop that can run all day.
    opened: list = []

    def build() -> urllib.request.Request:
        handle = open(path, "rb")
        opened.append(handle)
        headers = {"Content-Type": "application/octet-stream",
                   "Content-Length": str(size),
                   "User-Agent": USER_AGENT}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return urllib.request.Request(url, data=_Meter(handle, size, progress),
                                      headers=headers, method="PUT")

    try:
        _, raw = _once(build, host.name, timeout)
    finally:
        for handle in opened:
            handle.close()
    data = _json(raw, host.name)
    link = str(data.get("url") or "")
    if not data.get("success") or not link:
        raise Refused(f"{host.name} accepted the bytes but returned no link: "
                      f"{json.dumps(data)[:160]}")
    return Sent(host=host.name, name=str(data.get("filename") or path.name),
                size=int(data.get("size") or size), url=link)


def _0807(host: Host, path: Path, size: int, token: str, timeout: int,
          progress, parallel: int = PARALLEL) -> Sent:
    """A proof-of-work, then one multipart POST. `parallel` is ignored."""
    fields: dict[str, Any] = {}
    if not token:
        # **The challenge needs the same user-agent as the upload.** 0807 sits
        # behind Cloudflare, which answers a request that has none with `403
        # error code: 1010` -- measured: curl and a browser string both get
        # 200, `Python-urllib/3.14` does not.
        _, raw = _once(
            lambda: urllib.request.Request(
                f"{host.url}/pow", headers={"User-Agent": USER_AGENT}),
            host.name, timeout)
        challenge = _json(raw, host.name)
        for need in ("id", "ts", "bits", "sig"):
            if need not in challenge:
                raise Refused(f"{host.name} sent a challenge with no {need}: "
                              f"{json.dumps(challenge)[:160]}")
        bits = int(challenge["bits"])
        fields = {"pow_id": challenge["id"], "pow_ts": challenge["ts"],
                  "pow_bits": bits, "pow_sig": challenge["sig"],
                  "pow_nonce": solve(str(challenge["id"]), bits)}

    opened: list = []

    def build() -> urllib.request.Request:
        handle = open(path, "rb")
        opened.append(handle)
        body, kind, length = _multipart(fields, "file", path,
                                        _Meter(handle, size, progress))
        headers = {"Content-Type": kind, "Content-Length": str(length),
                   "User-Agent": USER_AGENT}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return urllib.request.Request(f"{host.url}/upload", data=body,
                                      headers=headers, method="POST")

    try:
        _, raw = _once(build, host.name, timeout)
    finally:
        for handle in opened:
            handle.close()
    data = _json(raw, host.name)
    link = str(data.get("url") or "")
    if not link:
        raise Refused(f"{host.name} returned no link: {json.dumps(data)[:160]}")
    return Sent(host=host.name, name=str(data.get("name") or path.name),
                size=int(data.get("size") or size), url=link,
                deletion=str(data.get("deletion_url") or ""))


def _dropdrive(host: Host, path: Path, size: int, token: str, timeout: int,
               progress, parallel: int = PARALLEL) -> Sent:
    """Config, maybe a challenge, a session, one POST per part, complete."""
    auth = {"Authorization": f"Bearer {token}"} if token else {}

    def get(url: str) -> dict[str, Any]:
        def build() -> urllib.request.Request:
            return urllib.request.Request(
                url, headers={"User-Agent": USER_AGENT, **auth})
        _, raw = _once(build, host.name, timeout)
        return _json(raw, host.name)

    def post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        def build() -> urllib.request.Request:
            return urllib.request.Request(
                url, data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json",
                         "User-Agent": USER_AGENT, **auth},
                method="POST")
        _, raw = _once(build, host.name, timeout)
        return _json(raw, host.name)

    config = get(f"{host.url}/api/config")
    limit = int(config.get("maxFileSizeGB") or 0) * (1 << 30)
    if limit and size > limit:
        raise Refused(f"{host.name} takes up to {_size(limit)} per file; this "
                      f"one is {_size(size)}")

    fields: dict[str, Any] = {}
    if not token:
        if config.get("allowAnonymousUploads") is False:
            raise Refused(f"{host.name} is not accepting anonymous uploads "
                          f"right now; an account token would be needed")
        challenge = get(f"{host.url}/api/upload/pow-challenge")
        text = str(challenge.get("challenge") or "")
        if not text:
            raise Refused(f"{host.name} sent a challenge with no challenge "
                          f"value: {json.dumps(challenge)[:160]}")
        # No separator: measured against the live endpoint, see `solve`.
        nonce = solve(text, int(challenge.get("difficulty")
                                or config.get("powDifficulty") or 16),
                      separator="")
        fields = {"powChallenge": text, "powNonce": nonce}

    # **The part size comes from the config, and the session must agree with
    # it.** The count is declared up front and cannot be revised, so a node
    # that assigns a different part size is refused here rather than at the
    # last part, where the upload has already been spent.
    chunk = int(config.get("chunkSizeBytes") or 100_000_000)
    total = max(1, -(-size // chunk))
    session = post(f"{host.url}/api/upload/init",
                   {"fileName": path.name, "fileSize": size,
                    "totalChunks": total, **fields})
    session_id = str(session.get("sessionId") or "")
    server = str(session.get("storageServerUrl") or "")
    if not session_id or not server:
        raise Refused(f"{host.name} opened no session: {json.dumps(session)[:200]}")
    assigned = int(session.get("chunkSize") or chunk)
    if assigned != chunk or max(1, -(-size // assigned)) != total:
        raise Refused(f"{host.name} assigned {_size(assigned)} parts for a "
                      f"session declared as {total} x {_size(chunk)}; sending "
                      f"the wrong number of parts would fail at the end")

    def task(index: int, offset: int, length: int) -> Callable[[], None]:
        url = f"{server.rstrip('/')}/files/{session_id}/{index}"
        if index == total - 1:
            url += "?last=1"

        def send_it() -> None:
            _send_part(path, offset, length, url, method="POST", size=size,
                       timeout=timeout, label=host.name, progress=progress,
                       headers={"Content-Type": "application/octet-stream"})
        return send_it

    # **The last part is sent after the others, and the rest go together.** The
    # `?last=1` part is the node's signal that the file is finished, so sending
    # it while parts are still in flight would tell the node the file was short.
    # The parts before it carry no order the node depends on.
    plan = _part_plan(total, chunk, size)
    _in_parallel([(index, task(index, offset, length))
                  for index, offset, length in plan[:-1]], parallel, host.name)
    task(*plan[-1])()

    done = post(f"{host.url}/api/upload/complete", {"sessionId": session_id})
    link = str(done.get("downloadUrl") or "")
    if not link:
        raise Refused(f"{host.name} completed the session but returned no link: "
                      f"{json.dumps(done)[:200]}")
    # **The link is relative, measured.** A real completion answers
    # `"downloadUrl": "/d/0RLY7ogl"`; printing that verbatim hands out an
    # address that goes nowhere, and the docs' "share URL is
    # https://dropdrive.rip/d/{shortCode}" is the sentence that makes it easy to
    # miss. `urljoin` leaves an absolute answer alone.
    link = urllib.parse.urljoin(f"{host.url}/", link)
    return Sent(host=host.name, name=str(done.get("fileName") or path.name),
                size=size, url=link)


def _vikingfile(host: Host, path: Path, size: int, token: str, timeout: int,
                progress, parallel: int = PARALLEL) -> Sent:
    """A part plan, one `PUT` per part, then the completion that names them.

    **This is the flow VikingFile publishes at `/api` and the one its own page
    runs:** `get-upload-url` plans the file into parts, each `PUT` goes to the
    URL that plan handed back, and `complete-upload` names every part by the
    `ETag` the node answered.

    **The part size is read from the plan, not assumed.** Measured: a 52-byte
    file was planned as one 10 MiB part, and a declared 20 GB as twenty of
    1 GiB -- the same endpoint answers different sizes, so anything hardcoded
    here would be right for small archives and wrong for real ones.

    **A part `PUT` carries no `Authorization`.** Those URLs are presigned over
    the host alone, and a header outside the signature is a part the node
    refuses. The token, where there is one, travels in the completion's `user`
    field instead -- which is the only place this API takes an identity, and is
    also why it cannot leak into a URL.
    """

    def post(url: str, fields: dict[str, Any]) -> dict[str, Any]:
        body, kind = _fields(fields)

        def build() -> urllib.request.Request:
            return urllib.request.Request(
                url, data=body,
                headers={"Content-Type": kind, "Content-Length": str(len(body)),
                         "User-Agent": USER_AGENT},
                method="POST")

        _, raw = _once(build, host.name, timeout)
        return _json(raw, host.name)

    plan = post(f"{host.url}/api/get-upload-url", {"size": size})
    key = str(plan.get("key") or "")
    session = str(plan.get("uploadId") or "")
    part_size = int(plan.get("partSize") or 0)
    parts = int(plan.get("numberParts") or 0)
    urls = plan.get("urls")
    if not key or not session or not part_size or not parts:
        raise Refused(f"{host.name} planned no upload: {json.dumps(plan)[:200]}")
    if not isinstance(urls, list) or len(urls) != parts:
        raise Refused(f"{host.name} planned {parts} parts but listed "
                      f"{len(urls) if isinstance(urls, list) else 'no'} URLs; "
                      f"a part with nowhere to go is an upload that stops "
                      f"halfway")

    # **The plan is arithmetic, so it is checked before a byte moves.** A part
    # count that does not divide the file is refused here rather than at the
    # completion, by which time every part has been sent and the answer is a
    # failure nobody can act on.
    expected = max(1, -(-size // part_size))
    if parts != expected:
        raise Refused(f"{host.name} planned {parts} parts of {_size(part_size)} "
                      f"for a {_size(size)} file; that is {expected} parts, "
                      f"and completing it after sending {parts} would fail")

    etags: dict[int, str] = {}

    def task(index: int, offset: int, length: int) -> Callable[[], None]:
        def send_it() -> None:
            answered = _send_part(path, offset, length, str(urls[index]),
                                  method="PUT", size=size, timeout=timeout,
                                  label=host.name, progress=progress)
            etag = _header(answered, "ETag")
            if not etag:
                raise Refused(f"{host.name} took part {index + 1} of {parts} "
                              f"without answering an ETag; the completion "
                              f"cannot name a part it cannot identify")
            # Distinct keys, one writer each: the write needs no lock.
            etags[index] = etag
        return send_it

    # **The completion is built from the part numbers, not from the order the
    # parts came back in**, which is what makes overlap safe: the part that
    # finishes first is still `parts[0]` in the document when it is the first
    # part of the file.
    _in_parallel([(index, task(index, offset, length))
                  for index, offset, length in _part_plan(parts, part_size, size)],
                 parallel, host.name)

    fields: dict[str, Any] = {"key": key, "uploadId": session,
                              "name": path.name, "user": token}
    for index in range(parts):
        fields[f"parts[{index}][PartNumber]"] = index + 1
        fields[f"parts[{index}][ETag]"] = etags[index]
    done = post(f"{host.url}/api/complete-upload", fields)

    link = str(done.get("url") or "")
    if not link:
        raise Refused(f"{host.name} completed the upload but returned no "
                      f"link: {json.dumps(done)[:200]}")
    # **`size` comes back as a string.** Measured: a real completion answers
    # `"size":"52"`, so a `Sent.size` taken from it reaches the JSON body and
    # the report as text -- the one byte count in the output that is not a
    # number.
    try:
        landed = int(str(done.get("size") or size))
    except (TypeError, ValueError):
        landed = size
    return Sent(host=host.name, name=str(done.get("name") or path.name),
                size=landed, url=link)


def _filesyard_storage(url: str) -> str:
    """An upload link, refused unless it is https at FilesYard's own storage.

    The API hands these out and storage answers them: Cloudflare R2, or an
    `s3.<node>.filesyard.com`. Nothing else is where this file's bytes belong,
    and a link to somewhere else is a redirect this will not follow -- the same
    rule `filesyard_upload.py` states about its own PUTs.
    """
    parts = urllib.parse.urlsplit(str(url or ""))
    host = (parts.hostname or "").lower()
    trusted = host == "filesyard.com" or host.endswith(
        (".filesyard.com", ".r2.cloudflarestorage.com"))
    if parts.scheme != "https" or not trusted:
        raise Refused(f"FilesYard handed out an upload link for {host or str(url)[:60]}, "
                      f"which is not https on its own storage; refusing to send "
                      f"a part of this file there")
    return str(url)


def _filesyard(host: Host, path: Path, size: int, token: str, timeout: int,
               progress, parallel: int = PARALLEL) -> Sent:
    """An upload session, one `PUT` per part straight to storage, then complete.

    **The API answers the XFileSharing shape** -- `{status, msg, result}` with
    `status` 200 on success and the HTTP status on a refusal -- so every call
    below is read through `_json` and unwrapped here rather than returning the
    whole envelope to a caller that would then read `result` out of it.

    **Step 1 and the part links are form fields; the completion is JSON.** That
    looks inconsistent and it is what the API publishes: `-F name=... -F size=...`
    and `-F part_numbers=1,2,3` for the first two, `-H Content-Type:
    application/json -d '{"parts":[...]}'` for the last. A JSON body to a
    handler that reads POST fields is a request with no fields in it, which is
    the kind of failure that reads as a broken host.

    **The key never goes to a part.** The part URLs are answered by storage, not
    by the API, so the `PUT`s carry bytes and nothing else -- and a URL that is
    not https on FilesYard's own storage is refused instead of uploaded to.

    **The part plan is checked before a byte moves**, for the reason DropDrive and
    VikingFile state in their own senders: the count is declared up front, so a
    file that does not divide into the parts the API planned cannot be completed
    afterwards.
    """
    if not token:
        raise Refused(
            f"{host.name} has no anonymous uploads: its API is driven by an "
            f"account key. Paste the key from filesyard.com's API keys page "
            f"into the Keys view of `zaku web` (it is stored on this machine "
            f"and never read back), or set $ZAKU_UPLOAD_TOKEN, or pass --token")

    def call(route: str, fields: dict[str, Any] | None = None,
             payload: dict[str, Any] | None = None) -> Any:
        """One API call, answering its `result`; a refusal carries the host's `msg`."""
        data: bytes | None = None
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT,
                   "X-API-KEY": token}
        if fields is not None:
            data = urllib.parse.urlencode(fields).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        def build() -> urllib.request.Request:
            return urllib.request.Request(
                f"{host.url}/api{route}", data=data, headers=headers,
                method="POST" if data else "GET")

        _, raw = _once(build, host.name, timeout)
        answer = _json(raw, host.name)
        try:
            status = int(answer.get("status") or 0)
        except (TypeError, ValueError):
            status = 0
        if status != 200:
            said = str(answer.get("msg") or json.dumps(answer)[:160])
            raise Refused(f"{host.name} answered {status or 'no status'}: {said}")
        return answer.get("result")

    started = call("/upload/big/start",
                   fields={"name": path.name, "size": size})
    if not isinstance(started, dict):
        raise Refused(f"{host.name} started no upload: {json.dumps(started)[:160]}")
    upload_id = str(started.get("upload_id") or "")
    part_size = int(started.get("part_size") or 0)
    parts = int(started.get("parts_total") or 0)
    if not upload_id or part_size <= 0 or parts <= 0:
        raise Refused(f"{host.name} started no upload: {json.dumps(started)[:200]}")
    expected = max(1, -(-size // part_size))
    if parts != expected:
        raise Refused(f"{host.name} planned {parts} parts of {_size(part_size)} "
                      f"for a {_size(size)} file; that is {expected} parts, "
                      f"and completing it after sending {parts} would fail")

    # The API hands out links in pages of at most 100, so a 40 GB archive is
    # asked for in as many calls as it takes rather than in one that is refused.
    links: dict[str, str] = {}
    for first in range(1, parts + 1, 100):
        want = list(range(first, min(parts, first + 99) + 1))
        plan = call(f"/upload/big/{upload_id}/parts",
                    fields={"part_numbers": ",".join(str(n) for n in want)})
        listed = plan.get("urls") if isinstance(plan, dict) else None
        if not isinstance(listed, dict):
            raise Refused(f"{host.name} planned {len(want)} parts but listed no "
                          f"upload links; a part with nowhere to go is an "
                          f"upload that stops halfway")
        for number in want:
            link = str(listed.get(str(number)) or "")
            if not link:
                raise Refused(f"{host.name} planned {parts} parts and gave no "
                              f"link for part {number}; the upload would stop "
                              f"with {number - 1} of them sent")
            links[str(number)] = _filesyard_storage(link)

    etags: dict[int, str] = {}

    def task(number: int, offset: int, length: int) -> Callable[[], None]:
        def send_it() -> None:
            answered = _send_part(path, offset, length, links[str(number)],
                                  method="PUT", size=size, timeout=timeout,
                                  label=host.name, progress=progress)
            etag = _header(answered, "ETag")
            if not etag:
                raise Refused(f"{host.name}'s storage took part {number} of "
                              f"{parts} without answering an ETag; the "
                              f"completion cannot name a part it cannot "
                              f"identify")
            etags[number] = etag
        return send_it

    # The API numbers parts from 1, so the plan's index is shifted here rather
    # than the completion being written against 0.
    _in_parallel([(index + 1, task(index + 1, offset, length))
                  for index, offset, length in _part_plan(parts, part_size, size)],
                 parallel, host.name)

    done = call(f"/upload/big/{upload_id}/complete",
                payload={"parts": [{"part_number": n, "etag": etags[n]}
                                    for n in sorted(etags)]})
    link = str(done.get("url") if isinstance(done, dict) else "")
    if not link:
        raise Refused(f"{host.name} completed upload {upload_id} but returned "
                      f"no link: {json.dumps(done)[:200]}")
    notes: list[str] = []
    code = str((done or {}).get("file_code") or "")
    if code:
        notes.append(f"file code {code}")
    return Sent(host=host.name, name=path.name, size=size, url=link,
                notes=notes)


def _origrid(host: Host, path: Path, size: int, token: str, timeout: int,
             progress, parallel: int = PARALLEL) -> Sent:
    """A session, one presigned `PUT` per part, then the completion that names them.

    **This is the flow Origrid publishes for large files:** `create` opens a
    session and answers the part size, `part` answers a presigned URL for one
    part, `complete` names what was stored. Its own page is the reason it is
    here instead of a single POST -- "bytes go straight to storage, never
    through your server" -- because that is what makes several parts in flight
    worth anything at all.

    **The key goes on the three API calls and never on a part.** Those URLs are
    presigned over the host alone, so a header outside the signature is a part
    the node refuses -- the rule VikingFile and FilesYard state, and the reason
    the `PUT`s carry no `Authorization`.

    **The `parts` element is the one detail the published contract leaves out.**
    It names the field and not its contents; `{partNumber, etag}` is the shape
    every presigned multipart uses, the ETag is taken from the `PUT` that
    produced it, and it is left out when the node answers none rather than
    refusing a part the storage already accepted.
    """
    if not token:
        raise Refused(
            f"{host.name} has no anonymous upload: its API is driven by a key "
            f"from its console's API & Webhooks page. Paste it into the Keys "
            f"view of `zaku web` (it is stored on this machine and never read "
            f"back), or set $ZAKU_UPLOAD_TOKEN, or pass --token")

    def call(route: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")

        def build() -> urllib.request.Request:
            return urllib.request.Request(
                f"{host.url}/api/upload/{route}", data=body,
                headers={"Content-Type": "application/json",
                         "Accept": "application/json",
                         "Authorization": f"Bearer {token}",
                         "User-Agent": USER_AGENT},
                method="POST")

        _, raw = _once(build, host.name, timeout)
        return _json(raw, host.name)

    opened = call("create", {"name": path.name, "size": size,
                             "contentType": "application/octet-stream"})
    file_id = str(opened.get("fileId") or "")
    key = str(opened.get("key") or "")
    upload_id = str(opened.get("uploadId") or "")
    part_size = int(opened.get("partSize") or 0)
    if not file_id or not key or not upload_id or part_size <= 0:
        raise Refused(f"{host.name} opened no upload: {json.dumps(opened)[:200]}")

    parts = max(1, -(-size // part_size))
    etags: dict[int, str] = {}

    def task(number: int, offset: int, length: int) -> Callable[[], None]:
        def send_it() -> None:
            # One part per call, inside the worker: a presigned URL is
            # short-lived, so asking for all of them up front spends the last
            # one's life while the first one's bytes are still moving.
            step = call("part", {"key": key, "uploadId": upload_id,
                                 "partNumber": number})
            link = str(step.get("url") or "")
            if urllib.parse.urlsplit(link).scheme not in ("http", "https"):
                raise Refused(f"{host.name} presigned no usable URL for part "
                              f"{number} of {parts}: {link[:60] or 'nothing'}")
            answered = _send_part(path, offset, length, link, method="PUT",
                                  size=size, timeout=timeout, label=host.name,
                                  progress=progress)
            etags[number] = _header(answered, "ETag")
        return send_it

    _in_parallel([(index + 1, task(index + 1, offset, length))
                  for index, offset, length in _part_plan(parts, part_size, size)],
                 parallel, host.name)

    named: list[dict[str, Any]] = []
    for number in range(1, parts + 1):
        entry: dict[str, Any] = {"partNumber": number}
        if etags.get(number):
            entry["etag"] = etags[number]
        named.append(entry)
    done = call("complete", {"fileId": file_id, "uploadId": upload_id,
                             "parts": named})
    link = str(done.get("url") or "")
    if not link:
        raise Refused(f"{host.name} completed the upload but returned no link: "
                      f"{json.dumps(done)[:200]}")
    # **The console's own list answers `"url": "/d/9f24a"`**, so a relative
    # answer is joined onto the host: printed verbatim it is a link that goes
    # nowhere, which is the defect DropDrive's completion had.
    link = urllib.parse.urljoin(f"{host.url}/", link)
    return Sent(host=host.name, name=path.name, size=size, url=link)


_SENDERS = {"fileditch": _fileditch, "0807": _0807, "dropdrive": _dropdrive,
            "vikingfile": _vikingfile, "filesyard": _filesyard,
            "origrid": _origrid}


def send(path: Path | str, hosts: str | Iterable[str] | None = "",
         *, token: str = "", dry_run: bool = False, timeout: int = TIMEOUT,
         progress: Callable[[int, int], None] | None = None,
         parallel: int = PARALLEL) -> list[Sent]:
    """Upload `path` to each named host, and report every one of them.

    **A failure is one host's, not the run's.** The reason to send to three
    hosts is that one of them may be down; stopping at the first failure would
    undo exactly that, so each is attempted and its answer is a row.

    `dry_run` resolves the hosts, checks each limit, and says what would be
    sent without opening a socket.
    """
    source = Path(path).expanduser()
    if not source.is_file():
        raise Refused(f"{source} is not a file")
    size = source.stat().st_size
    if not size:
        raise Refused(f"{source} is empty; there is nothing to upload")
    picked = wanted(hosts)

    results: list[Sent] = []
    for host in picked:
        limit = host.limit(token)
        if limit and size > limit:
            results.append(Sent(host=host.name, name=source.name, size=size,
                                ok=False,
                                error=f"{_size(size)} is over {host.name}'s "
                                      f"limit of {_size(limit)}"
                                      + ("" if token else " for an anonymous "
                                         "upload")))
            continue
        if dry_run:
            log.say(f"would send {source.name} ({_size(size)}) to {host.name} "
                    f"-- {host.how}")
            results.append(Sent(host=host.name, name=source.name, size=size,
                                notes=[f"would upload via {host.how}"]))
            continue

        log.say(f"sending {source.name} ({_size(size)}) to {host.name} -- {host.how}")
        meter = progress or _Progress(host.name, size)
        started = time.time()
        try:
            sent = _SENDERS[host.key](host, source, size, token, timeout, meter,
                                      parallel)
        except Refused as exc:
            results.append(Sent(host=host.name, name=source.name, size=size,
                                ok=False, error=str(exc)))
            continue
        sent.notes.append(f"{time.time() - started:.1f}s")
        results.append(sent)
    return results


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is refused rather than followed with the key attached.

    `urllib` resends the request headers on a 3xx, and one of those headers is
    the credential -- the same reason `filesyard_upload.py` carries its own.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_KEY_OPENER = urllib.request.build_opener(_NoRedirect)

FILESYARD_ACCOUNT = "https://filesyard.com/api/account/info"


def check_token(token: str, *, opener=None, timeout: int = 20) -> dict[str, Any]:
    """Ask FilesYard whether an account key works. **Never raises.**

    The cheapest request that needs the key and changes nothing -- the rule
    `zaku_webapp.test_credential` applies to every other service -- and the same
    call its own documentation opens with. The key travels in `X-API-KEY` and
    nowhere in the address.

    Returns `{"ok": bool, "detail": str}` because that is the shape the other
    probes return and the page renders their `detail` verbatim: a 403 says what
    FilesYard said, and a timeout says it timed out rather than calling the key
    wrong.
    """
    if not token:
        return {"ok": False, "detail": "no FilesYard key is stored or exported"}
    request = urllib.request.Request(
        FILESYARD_ACCOUNT,
        headers={"X-API-KEY": token, "Accept": "application/json",
                 "User-Agent": USER_AGENT})
    started = time.time()
    try:
        with (opener or _KEY_OPENER).open(request, timeout=timeout) as response:
            code = int(getattr(response, "getcode", lambda: 200)() or 200)
            body = response.read()
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            return {"ok": False,
                    "detail": f"FilesYard answered with a redirect ({exc.code}); "
                              f"not following it with the key"}
        code = exc.code
        try:
            body = exc.read()
        except Exception:                  # noqa: BLE001 -- a status, no body
            body = b""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False,
                "detail": f"could not reach FilesYard: {getattr(exc, 'reason', exc)}"}
    try:
        answer = json.loads(body.decode("utf-8", "replace") or "{}")
    except ValueError:
        return {"ok": False,
                "detail": f"FilesYard answered {code} with something that is not "
                          f"JSON, so the page it serves is probably an error"}
    if not isinstance(answer, dict):
        return {"ok": False,
                "detail": f"FilesYard answered {code} with JSON that is not an "
                          f"object"}
    try:
        status = int(answer.get("status") or code)
    except (TypeError, ValueError):
        status = code
    if status == 200:
        return {"ok": True,
                "detail": f"accepted the key in "
                          f"{int((time.time() - started) * 1000)} ms"}
    said = str(answer.get("msg") or answer.get("message") or "").strip()
    return {"ok": False, "detail": f"{status} {said}".strip()}


# -------------------------------------------------------------- are they up

# **An outside watcher answers a question this machine cannot.** A host that
# refuses *this* box -- a Cloudflare interstitial, a region block, a stale DNS
# entry -- looks exactly like a host that is down, and the upload's own error
# message cannot tell the two apart. Matcha (`matchaup.my`) checks a hundred and
# one file hosts every three hours from somewhere else and publishes the result
# at `/api/status`, which is the second opinion `liveness` reads.
#
# Three properties of that feed were measured on 2026-11-03 rather than assumed:
#
# - **one response covers every host, and it is half a megabyte.** So `liveness`
#   asks once and indexes the answer, rather than making a request per host
#   against somebody's free dashboard;
# - **it is slow.** The fetch took over ten seconds and the page itself says it
#   takes a while, which is why `STATUS_TIMEOUT` is minutes and not the sixty
#   seconds one upload operation gets;
# - **`logs` is a rolling window** -- a thousand rows covering about a day. Five
#   of those hundred and one hosts had no row in it at all, so **a host the feed
#   has not checked is `unknown`, not `down`**. Calling it down would be a wrong
#   answer with a status word on it, and "is it down right now" is precisely
#   what that window cannot answer.
#
# Hosts are matched on **address rather than on slug**: the feed files 0807 as
# `0807st`, and a table keyed by slug would have quietly dropped the one entry
# whose key and slug disagree.

STATUS_URL = "https://www.matchaup.my/api/status"
STATUS_SOURCE = "matchaup.my"

# Seconds, for the whole feed. The slowest socket operation in this module by two
# orders of magnitude, and the reason is the document rather than the distance.
STATUS_TIMEOUT = 120

UP = "up"
DOWN = "down"
UNKNOWN = "unknown"


def _netloc(url: str) -> str:
    """The address in a URL: lowercased, and without a leading `www.`."""
    try:
        host = urllib.parse.urlsplit(str(url or "")).netloc.lower()
    except ValueError:                     # a malformed url is not an address
        return ""
    return host[4:] if host.startswith("www.") else host


def _seconds_since(stamp: str) -> int:
    """How long ago `stamp` was, or -1 when it is not a timestamp."""
    text = str(stamp or "").strip()
    if not text:
        return -1
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return -1
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    # A clock behind the feed's would otherwise print a negative age.
    return max(0, int((datetime.now(timezone.utc) - when).total_seconds()))


def _age_text(seconds: int) -> str:
    """A duration short enough for a table column."""
    if seconds < 0:
        return ""
    if seconds < 90:
        return f"{seconds}s"
    if seconds < 5400:
        return f"{seconds // 60}m"
    if seconds < 172800:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


@dataclass
class Liveness:
    """One host, as an outside watcher last saw it."""

    key: str = ""
    name: str = ""
    state: str = UNKNOWN
    response_ms: int = 0
    checked: str = ""
    age: int = -1
    reason: str = ""
    # Why the feed could not be read at all, empty when it answered. The caller
    # needs the difference between "nobody knows" and "this host is not watched",
    # because only one of them is worth a non-zero exit code.
    feed: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "state": self.state,
                "response_ms": self.response_ms, "checked": self.checked,
                "age": self.age, "reason": self.reason, "feed": self.feed}

    def describe(self) -> str:
        """One line's worth of why, for a table and for a job log."""
        if self.state == UNKNOWN:
            return f"unknown: {self.reason}" if self.reason else "unknown"
        when = f", checked {_age_text(self.age)} ago" if self.age >= 0 else ""
        if self.state == UP:
            took = (f"answered in {self.response_ms} ms" if self.response_ms
                    else "answered")
            return f"{took}{when}"
        return (f"offline at the last check{when}: "
                f"{self.reason or 'no reason given'}")


def _status_feed(timeout: int) -> tuple[dict[str, Any] | None, str]:
    """The feed's JSON, or why there is none. **Never raises.**

    Deliberately not `_send_full` and `_json`: both are built for an upload,
    where a refusal is the answer and `_json` treats an `error` key as one.
    Here the caller asked a question about the host table and a broken feed is one
    of the answers, so every failure comes back as a sentence.
    """
    request = urllib.request.Request(
        STATUS_URL, headers={"User-Agent": USER_AGENT,
                             "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        return None, f"the status feed answered {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        said = getattr(exc, "reason", exc)
        return None, f"could not read {STATUS_URL}: {said}"
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None, ("the status feed answered something that is not JSON, so "
                      "the page it serves is probably an error")
    if not isinstance(data, dict):
        return None, ("the status feed answered JSON that is not an object, "
                      "which is not the shape this reads")
    return data, ""


def liveness(hosts: str | Iterable[str] | None = None, *,
             timeout: int = STATUS_TIMEOUT) -> list[Liveness]:
    """Whether each host is up, as an outside watcher last saw it.

    One request for all of them, and **`unknown` is a state of its own**: a feed
    that could not be read and a host the feed does not watch are both different
    from a host that answered `OFFLINE`, and collapsing them would make an
    outage on somebody else's dashboard look like five dead hosts.

    Never raises. `hosts` names the same way `--to` does when it is given; with
    nothing named it covers every host in the registry, including the one that
    cannot be uploaded to, because "is Mocha up" is a fair question.
    """
    if hosts is None or (isinstance(hosts, str) and not hosts.strip()):
        picked = list(HOSTS)
    else:
        picked = wanted(hosts)

    data, why = _status_feed(timeout)
    by_address: dict[str, str] = {}
    newest: dict[str, dict[str, Any]] = {}
    if data is not None:
        for row in data.get("filehosts") or []:
            if not isinstance(row, dict):
                continue
            ident = str(row.get("id") or "")
            if not ident:
                continue
            for address in (_netloc(row.get("url")),
                            str(row.get("slug") or "").strip().lower()):
                if address:
                    by_address.setdefault(address, ident)
        # **Chosen by the stamp, not by position.** The feed happens to be
        # newest first; a reader that trusted that would answer with yesterday's
        # `OFFLINE` the day it stops being true.
        for entry in data.get("logs") or []:
            if not isinstance(entry, dict):
                continue
            ident = str(entry.get("filehost_id") or "")
            if not ident:
                continue
            stamp = str(entry.get("checked_at") or "")
            held = newest.get(ident)
            if held is None or stamp > str(held.get("checked_at") or ""):
                newest[ident] = entry

    out: list[Liveness] = []
    for host in picked:
        row = Liveness(key=host.key, name=host.name, feed=why)
        out.append(row)
        if why:
            row.reason = why
            continue
        ident = (by_address.get(_netloc(host.url))
                 or by_address.get(host.key.strip().lower()))
        if not ident:
            row.reason = f"{STATUS_SOURCE} does not watch {host.name}"
            continue
        entry = newest.get(ident)
        if entry is None:
            row.reason = (f"{STATUS_SOURCE} published no check for {host.name} "
                          f"in its latest window")
            continue
        row.checked = str(entry.get("checked_at") or "")
        row.age = _seconds_since(row.checked)
        try:
            row.response_ms = max(0, int(entry.get("response_time_ms") or 0))
        except (TypeError, ValueError):
            row.response_ms = 0
        state = str(entry.get("status") or "").strip().upper()
        if state == "ONLINE":
            row.state = UP
        elif state == "OFFLINE":
            row.state = DOWN
            row.reason = str(entry.get("error_message") or "").strip()
        else:
            row.reason = (f"{STATUS_SOURCE} answered {state or 'nothing'}, which "
                          f"is neither ONLINE nor OFFLINE")
    return out
