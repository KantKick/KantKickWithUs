"""Write rust/upload-rs/inputs.jsonl for recording upload-rs cases."""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "inputs.jsonl"


def bytes_marker(data):
    return {"$bytes": list(data)}


def line(fn, *args, **kwargs):
    item = {"fn": fn, "args": list(args)}
    if kwargs:
        item["kwargs"] = kwargs
    return json.dumps(item, ensure_ascii=False)


rows = []
# leading_zero_bits
for digest in [
    b"",
    b"\x00",
    b"\x00\x00\x00",
    b"\x01",
    b"\x80",
    b"\xff",
    b"\x00\x01",
    b"\x00\x00\x40",
    b"\x00\x00\x00\x00\x00\x00\x00\x00",
    b"\x00\x00\x01\xff",
]:
    rows.append(line("leading_zero_bits", bytes_marker(digest)))

# solve
rows.append(line("solve", "abc", 0))
rows.append(line("solve", "abc", -5))
rows.append(line("solve", "abc", 33))
rows.append(line("solve", "abc", 100))
rows.append(line("solve", "abc", 8))
rows.append(line("solve", "abc", 12, ""))
rows.append(line("solve", "abc", 16, "-"))
rows.append(line("solve", "", 4))
rows.append(line("solve", "prefix", 1, "::"))
rows.append(line("solve", "unicode-\u00fc", 10))
rows.append(line("solve", "abc", 17, "."))

# available
rows.append(line("available"))

# find
for want in [
    "fileditch",
    "0807",
    " FILEDITCH ",
    "DropDrive",
    "vikingfile",
    "filesyard",
    "origrid",
    "mocha",
    "",
    "   ",
    "fileditchh",
    "all",
    "*",
]:
    rows.append(line("find", want))

# wanted
rows.append(line("wanted", None))
rows.append(line("wanted", ""))
rows.append(line("wanted", "   "))
rows.append(line("wanted", "fileditch"))
rows.append(line("wanted", "FILEDITCH "))
rows.append(line("wanted", "fileditch,0807"))
rows.append(line("wanted", "fileditch 0807"))
rows.append(line("wanted", "fileditch, fileditch"))
rows.append(line("wanted", "all"))
rows.append(line("wanted", "*"))
rows.append(line("wanted", "fileditch,all"))
rows.append(line("wanted", "all,fileditch"))
rows.append(line("wanted", ["dropdrive", "origrid"]))
rows.append(line("wanted", ["fileditch,0807", "origrid"]))
rows.append(line("wanted", ["all"]))
rows.append(line("wanted", ["fileditch", "fileditch"]))
rows.append(line("wanted", "mocha"))
rows.append(line("wanted", "nope"))
rows.append(line("wanted", ","))
rows.append(line("wanted", ["", " "]))
rows.append(line("wanted", [123, "fileditch"]))
rows.append(line("wanted", []))
rows.append(line("wanted", {"a": 1}))
rows.append(line("wanted", 5))
rows.append(line("wanted", True))

# check_token
for token in [
    "",
    "   ",
    " good-key ",
    "good-key",
    "nested-good",
    "server-msg",
    "message-field",
    "redirect-key",
    "html-key",
    "list-key",
    "empty-msg",
    "nonint-status",
    "offline-key",
    "timeout-key",
    "oserror-key",
    "unknown-key",
    "\u043a\u043b\u044e\u0447",
]:
    rows.append(line("check_token", token))
rows.append(line("check_token", "good-key", timeout=7))

# liveness
rows.append(line("liveness"))
rows.append(line("liveness", ""))
rows.append(line("liveness", "   "))
rows.append(line("liveness", "all"))
rows.append(line("liveness", "*"))
rows.append(line("liveness", "fileditch"))
rows.append(line("liveness", "0807,fileditch"))
rows.append(line("liveness", ["origrid", "filesyard"]))
rows.append(line("liveness", "mocha"))
rows.append(line("liveness", "unknown"))
rows.append(line("liveness", None, timeout=503))
rows.append(line("liveness", None, timeout=418))
rows.append(line("liveness", None, timeout=409))
rows.append(line("liveness", None, timeout=499))
rows.append(line("liveness", None, timeout=408))
rows.append(line("liveness", None, timeout=204))
rows.append(line("liveness", "fileditch", timeout=204))
rows.append(line("liveness", "0807,filesyard,dropdrive", timeout=204))

OUT.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
print("wrote", len(rows), "inputs to", OUT)
