#!/usr/bin/env python3
"""
FilesYard big-file uploader: several parts at once, resumable.

  python3 filesyard_upload.py BIGFILE.bin                 # new upload, 8 parts at once
  python3 filesyard_upload.py BIGFILE.bin --parallel 12   # more parts at once
  python3 filesyard_upload.py BIGFILE.bin --resume 117    # continue upload 117
  python3 filesyard_upload.py BIGFILE.bin --folder 12     # into folder 12 (new uploads only)

The API key is read from the FILESYARD_KEY environment variable, or asked
for (hidden, never saved). Only the Python standard library is used.

How it works: FilesYard hands out a short-lived upload link per 64 MB part;
each part goes straight from this computer to the storage (Cloudflare R2 or a
FilesYard storage server; never through the FilesYard web server). Several
parts travel at once, which fills a line that one connection alone cannot.
If the run stops (Ctrl+C, network, sleep), run it again with --resume <id>
and THE SAME FILE: before sending anything, every part already stored is
checked against the file on disk (the storage keeps each part's MD5), and the
script refuses to continue if even one differs.

Safety: no request ever follows a redirect, so the API key is only ever sent
to https://filesyard.com, and file bytes only to https://*.r2.cloudflarestorage.com
or https://*.filesyard.com.
"""

import argparse
import getpass
import hashlib
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://filesyard.com/api"
# Upload links must point over https at Cloudflare R2 or at a FilesYard
# storage server (s3.<name>.filesyard.com); anything else is refused.
TRUSTED_HOST_SUFFIXES = (".r2.cloudflarestorage.com", ".filesyard.com")
TRUSTED_HOSTS = ("filesyard.com",)
PART_ATTEMPTS = 6


class ApiError(Exception):
    """A failure worth retrying (network, 429, 5xx)."""


class Fatal(Exception):
    """A failure that retrying cannot fix: stop the whole run."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # Returning None makes urllib raise the 3xx as an HTTPError instead of
    # following it (urllib would otherwise resend our headers, the API key
    # included, to wherever the Location points).
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def api(method, path, key, data=None, timeout=60, json_body=False):
    """Call the FilesYard API; returns the 'result' field.

    `data` goes as a form, not as JSON, because that is the shape the API
    documents for step 1 and for the part links (`-F name=... -F size=...`); a
    JSON body reaches a handler that reads POST fields and finds none. Only the
    completion takes JSON, and only because its own example sends it.
    """
    url = API + path
    body = None
    headers = {"X-API-KEY": key, "Accept": "application/json", "User-Agent": "filesyard-upload/1.2"}
    if data is not None:
        if json_body:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        else:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
    last = None
    for attempt in range(5):
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with _opener.open(req, timeout=timeout) as res:
                payload = json.loads(res.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                raise Fatal(f"the API answered with a redirect ({e.code}); not following it with your key")
            try:
                payload = json.loads(e.read().decode() or "{}")
            except ValueError:
                payload = {"status": e.code, "msg": e.reason}
            # 429 (too many requests) and 5xx are worth a retry; the rest are final.
            if e.code == 429 or e.code >= 500:
                last = ApiError(f"{e.code} {payload.get('msg', '')}")
                time.sleep(2 ** attempt)
                continue
            raise Fatal(f"{payload.get('status', e.code)} {payload.get('msg', e.reason)}")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = ApiError(f"network: {e}")
            time.sleep(2 ** attempt)
            continue
        if payload.get("status") != 200:
            raise Fatal(f"{payload.get('status')} {payload.get('msg')}")
        return payload.get("result")
    raise last or ApiError("request failed")


def checked_url(url):
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    trusted = host in TRUSTED_HOSTS or host.endswith(TRUSTED_HOST_SUFFIXES)
    if parts.scheme != "https" or not trusted:
        raise Fatal(f"refusing an upload link to an unexpected host: {host or url[:60]}")
    return url


def put_part(url, data, timeout=600):
    req = urllib.request.Request(url, data=data, method="PUT",
                                 headers={"Content-Type": "application/octet-stream"})
    try:
        with _opener.open(req, timeout=timeout) as res:
            etag = res.headers.get("ETag")
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            raise Fatal(f"storage answered with a redirect ({e.code}); not following it")
        raise ApiError(f"storage answered {e.code}")
    if not etag:
        raise ApiError("storage answered without an ETag")
    return etag


def md5_hex(etag):
    """R2 keeps each part's MD5 as its ETag ("<32 hex>"); None if it is not that shape."""
    m = re.fullmatch(r'"?([0-9a-fA-F]{32})"?', (etag or "").strip())
    return m.group(1).lower() if m else None


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def verify_stored_parts(path, done, part_size, size):
    """Refuse to resume unless every stored part has exactly this file's bytes."""
    print(f"Checking the {len(done)} stored parts against {os.path.basename(path)}...")
    with open(path, "rb") as fh:
        for i, n in enumerate(sorted(done), 1):
            want = md5_hex(done[n])
            if want is None:
                raise Fatal(f"part {n}: the stored fingerprint cannot be checked; start a new upload instead")
            fh.seek((n - 1) * part_size)
            got = hashlib.md5(fh.read(min(part_size, size - (n - 1) * part_size))).hexdigest()
            if got != want:
                raise Fatal(f"part {n} already stored is NOT the same as this file's part {n}. This is not the file "
                            "the upload was started with; resuming would mix two files. Start a new upload instead.")
            print(f"\r  {i}/{len(done)} checked", end="", flush=True)
    print("\r  all stored parts match this file.          ")


def main():
    ap = argparse.ArgumentParser(description="Upload a big file to FilesYard, several parts at once.")
    ap.add_argument("file")
    ap.add_argument("--parallel", type=int, default=8, help="parts at once (default 8, 1-16)")
    ap.add_argument("--resume", type=int, help="upload id to continue (same file only)")
    ap.add_argument("--folder", type=int, help="folder id (new uploads only)")
    args = ap.parse_args()

    if not os.path.isfile(args.file):
        sys.exit(f"Not a file: {args.file}")
    parallel = max(1, min(16, args.parallel))
    size = os.path.getsize(args.file)
    if not size:
        sys.exit(f"{args.file} is empty; there is nothing to upload")
    key = os.environ.get("FILESYARD_KEY") or getpass.getpass("FilesYard API key (hidden, never saved): ").strip()
    if not key:
        sys.exit("No API key.")

    done = {}  # part number -> etag
    try:
        if args.resume:
            upload_id = args.resume
            st = api("GET", f"/upload/big/{upload_id}", key) or {}
            state = str(st.get("status") or "")
            if state != "pending":
                sys.exit(f"Upload {upload_id} is {state or 'not reporting a state'}"
                         + (f" (file code {st['file_code']})" if st.get("file_code") else ""))
            part_size, parts_total = int(st.get("part_size") or 0), int(st.get("parts_total") or 0)
            if part_size <= 0 or parts_total <= 0:
                sys.exit(f"Upload {upload_id} reported no part plan; start a new upload")
            if -(-size // part_size) != parts_total:
                sys.exit(f"This file does not match upload {upload_id} (different size). Use the same file.")
            done = {int(n): e for n, e in (st.get("etags") or {}).items()}
            print(f"Resuming upload {upload_id}: {len(done)}/{parts_total} parts already stored. Expires {st['expires_at']} UTC.")
            verify_stored_parts(args.file, done, part_size, size)
        else:
            data = {"name": os.path.basename(args.file), "size": size}
            if args.folder:
                data["fld_id"] = args.folder
            st = api("POST", "/upload/big/start", key, data) or {}
            upload_id = int(st.get("upload_id") or 0)
            part_size, parts_total = int(st.get("part_size") or 0), int(st.get("parts_total") or 0)
            if not upload_id or part_size <= 0 or parts_total <= 0:
                sys.exit(f"Stopped: the API started no upload: {json.dumps(st)[:160]}")
            print(f"Upload {upload_id} started: {human(size)} in {parts_total} parts. Expires {st['expires_at']} UTC.")
            print(f"If it stops, continue with:  --resume {upload_id}  (same file)")
    except (Fatal, ApiError) as e:
        sys.exit(f"Stopped: {e}")

    todo = queue.Queue()
    for n in range(1, parts_total + 1):
        if n not in done:
            todo.put(n)
    remaining = todo.qsize()
    lock = threading.Lock()
    stop = threading.Event()
    errors = []
    sent_bytes = [0]
    started = time.time()

    def part_length(n):
        return min(part_size, size - (n - 1) * part_size)

    def worker():
        with open(args.file, "rb") as fh:
            while not stop.is_set():
                try:
                    n = todo.get_nowait()
                except queue.Empty:
                    return
                fh.seek((n - 1) * part_size)
                data = fh.read(part_length(n))
                local_md5 = hashlib.md5(data).hexdigest()
                last = None
                for attempt in range(PART_ATTEMPTS):
                    if stop.is_set():
                        return
                    try:
                        # A fresh link for every try: links live 15 minutes.
                        res = api("POST", f"/upload/big/{upload_id}/parts", key, {"part_numbers": str(n)})
                        urls = res.get("urls") if isinstance(res, dict) else None
                        link = str((urls or {}).get(str(n)) or "")
                        if not link:
                            # A missing entry here used to raise KeyError inside a
                            # worker thread: a traceback on stderr, and the run
                            # then reporting "not finished" with no reason at all.
                            raise Fatal(f"part {n}: the API answered no upload link "
                                        f"({json.dumps(res)[:120]})")
                        etag = put_part(checked_url(link), data)
                        stored = md5_hex(etag)
                        if stored is not None and stored != local_md5:
                            raise ApiError(f"part {n} arrived damaged (checksum differs)")
                        with lock:
                            done[n] = etag
                            sent_bytes[0] += len(data)
                        break
                    except Fatal as e:
                        errors.append(f"part {n}: {e}")
                        stop.set()
                        return
                    except ApiError as e:
                        last = str(e)
                    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                        last = f"network: {e}"
                    time.sleep(min(60, 2 ** attempt))
                else:
                    errors.append(f"part {n}: gave up after {PART_ATTEMPTS} tries ({last})")
                    stop.set()
                    return

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(parallel)]
    print(f"Sending {remaining} parts, {parallel} at a time...")
    for t in threads:
        t.start()
    try:
        while any(t.is_alive() for t in threads):
            time.sleep(2)
            with lock:
                got, sent = len(done), sent_bytes[0]
            secs = max(1, time.time() - started)
            rate = sent / secs
            left = size - min(size, got * part_size)
            eta = left / rate if rate > 0 else 0
            print(f"\r{got}/{parts_total} parts  {human(rate)}/s  ~{int(eta // 3600)}h{int(eta % 3600 // 60):02d}m left   ",
                  end="", flush=True)
    except KeyboardInterrupt:
        stop.set()
        print(f"\nStopped. Parts already stored are kept; continue with:  --resume {upload_id}  (same file)")
        sys.exit(1)
    print()

    if errors or len(done) != parts_total:
        print("Upload not finished:", *errors[:5], sep="\n  ")
        print(f"Continue later with:  --resume {upload_id}  (same file)")
        sys.exit(1)

    print("All parts stored, finishing...")
    parts = [{"part_number": n, "etag": done[n]} for n in sorted(done)]
    try:
        res = api("POST", f"/upload/big/{upload_id}/complete", key, {"parts": parts},
                  timeout=600, json_body=True)
    except (Fatal, ApiError) as e:
        sys.exit(f"Finishing failed: {e}")
    print(f"Done: {res['url']}")


if __name__ == "__main__":
    main()
