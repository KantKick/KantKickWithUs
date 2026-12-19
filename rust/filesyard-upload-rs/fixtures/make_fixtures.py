"""Reset the filesyard-upload-rs fixtures and regenerate inputs.jsonl.

Run before `rust-anything record`, `diff` and `gate`. Every value here is fake:
no real FilesYard key, no real upload host, no real credential.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"
OUT = HERE.parent / "inputs.jsonl"


def P(name: str) -> str:
    return (WORK / name).as_posix()


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def quoted(data: bytes) -> str:
    return '"%s"' % md5(data)


def line(fn, *args, **kwargs):
    item = {"fn": fn, "args": list(args)}
    if kwargs:
        item["kwargs"] = kwargs
    return json.dumps(item, ensure_ascii=False)


def bytes_marker(data: bytes):
    return {"$bytes": list(data)}


def dict_marker(pairs):
    return {"$dict": [[k, v] for k, v in pairs]}


def reset() -> None:
    if WORK.exists():
        for root, dirs, files in os.walk(WORK):
            for name in files:
                target = Path(root) / name
                try:
                    os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)


def main() -> None:
    reset()
    data = b"hello world"
    empty = b""
    big = bytes(range(256)) * 3
    text = b"abcdefghij"
    (WORK / "data.bin").write_bytes(data)
    (WORK / "empty.bin").write_bytes(empty)
    (WORK / "big.bin").write_bytes(big)
    (WORK / "text.txt").write_bytes(text)

    rows = []

    # checked_url
    for url in [
        "https://filesyard.com",
        "https://filesyard.com/api",
        "HTTPS://FILESYARD.COM/api",
        "https://filesyard.com:443/x",
        "https://user:pw@filesyard.com/x",
        "https://sub.filesyard.com/bucket/part",
        "https://foo.r2.cloudflarestorage.com/bucket/part",
        "https://x.y.filesyard.com/p?q=1",
        "https://filesyard.com/api/upload",
        "http://filesyard.com/x",
        "ftp://filesyard.com/x",
        "//filesyard.com/x",
        "https://evil.com/x",
        "https://filesyard.com.evil/x",
        "https://evilfilesyard.com/x",
        "https://foo.r2.cloudflarestorage.com.evil/x",
        "https://filesyard.com@evil.com/x",
        "https://filesyard.com./x",
        "https://[::1]/x",
        "https://[bad/x",
        "https://127.0.0.1/x",
        "",
        "   ",
        "filesyard.com",
        "https://filesyard.com/\u00fcnicode",
        None,
        123,
        True,
        ["a"],
        {"a": 1},
        bytes_marker(b"https://filesyard.com/x"),
        bytes_marker(b""),
        bytes_marker(b"https://evil.com/x"),
    ]:
        rows.append(line("checked_url", url))

    # md5_hex
    h = md5(data)
    for etag in [
        quoted(data),
        quoted(data).upper(),
        h,
        "  " + quoted(data).upper() + "  \n\t",
        h.upper(),
        '"' + h,
        h + '"',
        '"' + h + '""',
        "not-a-md5",
        '"' + h[:-1] + '"',
        '"' + h + 'g"',
        '"' * 4,
        "",
        "   ",
        None,
        0,
        0.0,
        False,
        [],
        {},
        [1],
        {"a": 1},
        5,
        1.5,
        True,
        bytes_marker(quoted(data).encode()),
        bytes_marker(b""),
        {"$num": "NaN"},
        {"$int": "123456789012345678901234567890"},
    ]:
        rows.append(line("md5_hex", etag))

    # human
    for n in [
        0, 1, -1, 2, 3, 10, 42, 100, 1000, 1023, 1024, 1536, 1048575,
        1048576, 1073741824, 1099511627776, 1125899906842624,
        1.5, 0.5, -2.5, -1024, -1024.5, 0.1, 0.30000000000000004,
        1024 ** 4, 1024 ** 5, 10 ** 6,
        {"$num": "NaN"}, {"$num": "Infinity"}, {"$num": "-Infinity"}, {"$num": "-0"},
        1e21, 1e-7, 1e300, 1e-300,
        {"$int": str(10 ** 30)},
        True, False,
        "x", "", None, [], {}, [1], {"a": 1},
    ]:
        rows.append(line("human", n))

    # put_part
    put_urls = [
        "https://foo.r2.cloudflarestorage.com/bucket/part1",
        "https://foo.r2.cloudflarestorage.com/bucket/storage-noetag",
        "https://foo.r2.cloudflarestorage.com/bucket/storage-emptyetag",
        "https://foo.r2.cloudflarestorage.com/bucket/storage-badetag",
        "https://foo.r2.cloudflarestorage.com/bucket/storage-unquoted",
        "https://foo.r2.cloudflarestorage.com/bucket/storage-redirect",
        "https://foo.r2.cloudflarestorage.com/bucket/storage-500",
        "https://foo.r2.cloudflarestorage.com/bucket/storage-404",
    ]
    for url in put_urls:
        rows.append(line("put_part", url, bytes_marker(b"hello world")))
    rows.append(line("put_part", put_urls[0], bytes_marker(b"")))
    rows.append(line("put_part", put_urls[0], bytes_marker(b"\x00\x01\xff")))
    rows.append(line("put_part", put_urls[0], "abc"))
    rows.append(line("put_part", put_urls[0], [1, 2]))
    rows.append(line("put_part", put_urls[0], bytes_marker(b"x"), timeout=5))
    rows.append(line("put_part", "not-a-url", bytes_marker(b"x")))
    rows.append(line("put_part", 123, bytes_marker(b"x")))
    rows.append(line("put_part", None, bytes_marker(b"x")))

    # api
    api_paths = [
        "/upload/big/start", "/upload/big/1/parts", "/upload/big/1/complete",
        "/redirect", "/retry429", "/retry500", "/retry503",
        "/error400", "/error401", "/error418", "/error403-nojson",
        "/ok-status403", "/ok-status403-none", "/ok-status201",
        "/ok-empty", "/ok-nojson", "/ok-list", "/ok-nan",
        "/ok-resultnull", "/ok-resultstr", "/ok-unicode",
        "/urlerror", "/timeout", "/connection", "/oserror",
    ]
    for path in api_paths:
        rows.append(line("api", "GET", path, "fake-key-1"))
    rows.append(line("api", "POST", "/upload/big/start", "fake-key-2", {"name": "big.bin", "size": 12345}))
    rows.append(line("api", "POST", "/upload/big/start", "fake-key-2", {"name": "big \u00fc.bin", "size": 12345, "fld_id": 7}))
    rows.append(line("api", "POST", "/upload/big/1/complete", "fake-key-3", {"parts": [{"part_number": 1, "etag": '"' + h + '"'}]}, json_body=True))
    rows.append(line("api", "POST", "/upload/big/1/complete", "fake-key-3", {"parts": []}, json_body=True))
    rows.append(line("api", "POST", "/upload/big/start", None, {"name": "x", "size": 1}))
    rows.append(line("api", "POST", "/upload/big/start", "fake-key", {"name": "x", "size": 1}, timeout=7))
    rows.append(line("api", "GET", "/upload/big/1", "fake-key", None))
    rows.append(line("api", "GET", "/upload/big/1", "fake-key", "", False, True))
    rows.append(line("api", "GET", "/upload/big/1", "fake-key", {"a": "b c", "n": 2}, False, True))
    rows.append(line("api", "POST", "/upload/big/1/complete", "fake-key", [1, 2], False, 7, True))
    rows.append(line("api", 123, "/x", "fake-key"))
    rows.append(line("api", "GET", 123, "fake-key"))
    rows.append(line("api", "GET", None, "fake-key"))
    rows.append(line("api", "GET", "/ok-default", 123))

    # verify_stored_parts
    d_parts = [data[i:i + 4] for i in range(0, len(data), 4)]
    d_pairs = [(i + 1, quoted(p)) for i, p in enumerate(d_parts)]
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker(d_pairs), 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(3, quoted(d_parts[2])), (1, quoted(d_parts[0])), (2, quoted(d_parts[1]))]), 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, md5(d_parts[0]).upper()), (2, md5(d_parts[1])), (3, quoted(d_parts[2]))]), 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), {}, 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), [], 4, len(data)))
    rows.append(line("verify_stored_parts", P("empty.bin"), {}, 4, 0))
    rows.append(line("verify_stored_parts", P("text.txt"), dict_marker([(1, quoted(text))]), 10, len(text)))
    b_parts = [big[i:i + 100000] for i in range(0, len(big), 100000)]
    rows.append(line("verify_stored_parts", P("big.bin"), dict_marker([(i + 1, quoted(p)) for i, p in enumerate(b_parts)]), 100000, len(big)))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, quoted(d_parts[0])), (2, quoted(b"nope")), (3, quoted(d_parts[2]))]), 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, "not-md5")]), 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, None)]), 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, 5)]), 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), {"1": quoted(d_parts[0])}, 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), "ab", 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), [1, 2], 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, quoted(d_parts[0])), ("a", "x")]), 4, len(data)))
    rows.append(line("verify_stored_parts", P("missing.bin"), {}, 4, len(data)))
    rows.append(line("verify_stored_parts", P("."), {}, 4, len(data)))
    rows.append(line("verify_stored_parts", P("bad\x00name"), {}, 4, len(data)))
    for bad_path in [None, 123, True, ["x"], {"a": 1}]:
        rows.append(line("verify_stored_parts", bad_path, {}, 4, len(data)))
    for bad_done in [None, 123, True]:
        rows.append(line("verify_stored_parts", P("data.bin"), bad_done, 4, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, quoted(d_parts[0]))]), 0.5, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, quoted(d_parts[0])), (2, quoted(d_parts[1])), (3, quoted(d_parts[2]))]), 4, float(len(data))))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker(d_pairs), 4, {"$num": "NaN"}))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, quoted(data))]), -2, len(data)))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, quoted(d_parts[0]))]), 4, "11"))
    rows.append(line("verify_stored_parts", P("data.bin"), dict_marker([(1, quoted(d_parts[0]))]), {"$num": "NaN"}, len(data)))
    rows.append(line("verify_stored_parts", {"$path": P("data.bin")}, dict_marker(d_pairs), 4, len(data)))
    rows.append(line("verify_stored_parts", bytes_marker(os.fsencode(P("data.bin"))), dict_marker(d_pairs), 4, len(data)))

    OUT.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    print("wrote", len(rows), "inputs to", OUT)


if __name__ == "__main__":
    main()
