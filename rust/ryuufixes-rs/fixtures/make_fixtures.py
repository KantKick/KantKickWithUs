"""Reset ryuufixes-rs fixtures and regenerate inputs.jsonl.

Run before `rust-anything record`, `diff` and `gate`, with
PYTHONPATH=rust/ryuufixes-rs/fixtures/offline. Every value here is fake:
no real Ryuu credential, no real fix archive, no network.
"""

from __future__ import annotations

import json
import os
import stat
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"
OUT = HERE.parent / "inputs.jsonl"

W = WORK.as_posix()


def line(fn, *args, **kwargs):
    item = {"fn": fn, "args": list(args)}
    if kwargs:
        item["kwargs"] = kwargs
    return json.dumps(item, ensure_ascii=False)


def fix(**attrs):
    return {"$object": "RyuuFix", "attrs": attrs}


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
    (WORK / "existing_dir").mkdir()
    (WORK / "afile.txt").write_bytes(b"not a directory")


def main() -> None:
    reset()
    rows = []

    entries = [
        {
            "appid": " 3768760 ",
            "name": "  007 First Light  ",
            "fixes": [
                {
                    "href": " https://generator.ryuu.lol/fixes/007.zip ",
                    "filename": " 007.first.light.zip ",
                    "size": " 210.5 MB ",
                    "badges": [" Bypass ", "", 5, None, " Fix "],
                    "extra_steps": "  Install the patch first  ",
                },
                {
                    "href": "https://generator.ryuu.lol/fixes/rare.rar",
                    "filename": "rare.RAR",
                },
                {
                    "href": "h",
                    "filename": "f.zip",
                    "extra_steps": "   ",
                    "badges": "ab",
                },
            ],
        },
        {
            "appid": 440,
            "name": 123,
            "fixes": [{"href": "h", "filename": "f.zip", "extra_steps": 5, "badges": {"k": 1}}],
        },
        {
            "appid": " 77 ",
            "name": None,
            "fixes": [{"href": "h", "filename": "f.zip", "extra_steps": True, "badges": []}],
        },
        {"appid": "88", "name": "Empty fixes", "fixes": []},
        {"appid": "99", "name": "Null fix", "fixes": [None]},
        {"appid": "11", "fixes": ["x"]},
        {"appid": "12", "fixes": [{}]},
        {"appid": "13", "fixes": [{"href": "  ", "filename": "f.zip"}]},
        {"appid": "14", "fixes": [{"href": "h", "filename": "  "}]},
        {"appid": "15", "fixes": [{"href": 5, "filename": "f.zip"}]},
        {"appid": "16", "fixes": [{"href": "h", "filename": "f.zip", "badges": 5}]},
        {"appid": "17", "fixes": [{"href": "h", "filename": "f.zip", "badges": []}]},
        {"appid": "18", "fixes": [{"href": "h", "filename": "f.zip", "badges": None}]},
        {"appid": "19", "fixes": [{"href": "h", "filename": "f.zip", "badges": False}]},
        {"appid": "20", "fixes": [{"href": "h", "filename": "f.zip", "badges": True}]},
        {"appid": "21", "fixes": [{"href": "h", "filename": "f.zip", "badges": {"x": 1, "y": 2}}]},
        {"appid": "22", "fixes": [{"href": "h", "filename": "f.zip", "extra_steps": "   "}]},
        {"appid": "23", "fixes": [{"href": "h", "filename": "f.zip", "extra_steps": " note "}]},
        {"appid": "24", "fixes": [{"href": "h", "filename": "f.zip", "extra_steps": 5}]},
        {"appid": "25", "fixes": [{"href": "h", "filename": "f.zip", "extra_steps": None}]},
        {"appid": "26", "fixes": [{"href": "h", "filename": "f.zip", "extra_steps": []}]},
        {"appid": "27", "fixes": [{"href": "h", "filename": "f.zip", "extra_steps": [0]}]},
    ]
    rows.append(line("parse_catalogue", entries))
    rows.append(line("parse_catalogue", []))
    rows.append(line("parse_catalogue", [
        {"appid": "1", "name": "üñî", "fixes": [{"href": "ü", "filename": "f.zip", "size": "  1 KB  "}]}
    ]))
    for bad in [
        {},
        {"appid": "1", "fixes": []},
        "x",
        "",
        5,
        0,
        None,
        True,
        1.5,
        {"$tuple": []},
        {"$bytes": [1, 2]},
        {"$set": []},
        {"$dict": []},
        {"$path": "x"},
        {"$object": "RyuuFix", "attrs": {"filename": "f.zip"}},
        [None],
        [1],
        ["x"],
        [[]],
        [{}],
        [{"appid": "", "fixes": []}],
        [{"appid": "   ", "name": "n", "fixes": []}],
        [{"appid": "1", "fixes": {}}],
        [{"appid": "1"}],
        [{"appid": "1", "fixes": "nope"}],
        [{"appid": "1", "fixes": []}, "bad"],
        [{"appid": "١٢", "fixes": []}],
    ]:
        rows.append(line("parse_catalogue", bad))
    for fixes in [
        [None], [1], ["x"], [[]], [{}],
        [{"href": "", "filename": "f.zip"}],
        [{"href": "h", "filename": ""}],
        [{"href": "  ", "filename": "  "}],
        [{"href": 5, "filename": "f.zip"}],
        [{"href": "h"}],
        [{"filename": "f.zip"}],
        [{"href": "h", "filename": "f.zip", "badges": 5}],
        [{"href": "h", "filename": "f.zip", "badges": None}],
        [{"href": "h", "filename": "f.zip", "badges": True}],
        [{"href": "h", "filename": "f.zip", "badges": {"x": 1, "y": 2}}],
        [{"href": "h", "filename": "f.zip", "badges": {"$tuple": ["a", 5]}}],
        [{"href": "h", "filename": "f.zip", "badges": {"$set": ["a"]}}],
        [{"href": "h", "filename": "f.zip", "extra_steps": ["n"]}],
        [{"href": "h", "filename": "f.zip", "extra_steps": {"a": 1}}],
        [{"href": "h", "filename": "f.zip", "extra_steps": 0}],
        [{"href": "h", "filename": "f.zip", "size": 12}],
        [{"href": "h", "filename": "f.zip"}, {"href": "", "filename": "g.zip"}],
    ]:
        rows.append(line("parse_catalogue", [{"appid": " 9 ", "name": " n ", "fixes": fixes}]))

    # request_url
    for kind, appid, branch in [
        ("game", "123", ""),
        ("update", 123, ""),
        ("branch", " 123 ", "beta"),
        ("game", " 123 ", ""),
        ("game", "١٢٣", ""),
        ("game", 0, ""),
        ("game", -5, ""),
        ("game", True, ""),
        ("game", None, ""),
        ("game", 1.5, ""),
        ("game", ["1"], ""),
        ("game", {"a": 1}, ""),
        ("game", "12a", ""),
        ("game", "", ""),
        ("game", "  ", ""),
        ("game", "123\n", ""),
        ("game", {"$int": "10000000000000000000000000"}, ""),
        ("update", "200", "public"),
        ("update", "200", "  "),
        ("branch", "200", "beta branch"),
        ("branch", "200", "  beta branch  "),
        ("branch", "200", "a&b=c?d/e"),
        ("branch", "200", "üñî+%"),
        ("branch", "200", "a/b.c_d-e~f"),
        ("branch", "200", "  "),
        ("branch", "200", ""),
        ("branch", "200", "x"),
        ("", "200", ""),
        ("Game", "200", ""),
        ("fork", "200", "beta"),
        ("requests", "200", ""),
        ("update ", "200", ""),
        ("branch", "200\x00", ""),
    ]:
        rows.append(line("request_url", kind, appid, branch))
    rows.append(line("request_url", "game", "5"))
    rows.append(line("request_url", "update", "5"))

    # listings
    rows.append(line("listings"))
    rows.append(line("listings", ""))
    rows.append(line("listings", "cookie-value"))
    rows.append(line("listings", "  spaced  "))
    rows.append(line("listings", "üñî"))

    # for_appid
    for appid in [
        "100", 100, " 100 ", "200", " 200 ", "300", "999", " 300 ", "abc", "", "  ",
        1.5, True, None, "001", ["1"], {"a": 1},
    ]:
        rows.append(line("for_appid", appid))
    rows.append(line("for_appid", "100", "cookie"))
    rows.append(line("for_appid", "999", ""))

    # check
    for cookie, key in [
        ("", ""),
        ("   ", ""),
        ("", "   "),
        ("good-cookie", ""),
        ("", "good-key"),
        ("good-cookie", "good-key"),
        ("down-cookie", ""),
        ("", "down-key"),
        ("timeout-cookie", ""),
        ("oserr-cookie", ""),
        ("html-cookie", ""),
        ("bad401-cookie", ""),
        ("ok200err-cookie", ""),
        ("ok200-cookie", ""),
        ("err500-cookie", ""),
        ("list404-cookie", ""),
        ("list500-cookie", ""),
        ("badjson-cookie", ""),
        ("utf8-cookie", ""),
        ("white-cookie", ""),
        ("nul-cookie", ""),
        ("num-cookie", ""),
        ("ok200-cookie", "good-key"),
        ("html-key", ""),
    ]:
        rows.append(line("check", cookie, key))

    # request
    for kind, appid, branch, cookie, key in [
        ("game", "200", "", "", ""),
        ("game", "200", "", "cookie", ""),
        ("game", "200", "", "", "test-key"),
        ("game", "200", "", "cookie", "test-key"),
        ("update", "200", "public", "", "test-key"),
        ("branch", "200", "beta", "", "test-key"),
        ("branch", "200", "β & =?/", "", "test-key"),
        ("game", "400", "", "", "test-key"),
        ("game", "500", "", "", "test-key"),
        ("game", "429", "", "", "test-key"),
        ("game", "502", "", "", "test-key"),
        ("game", "١٢٣", "", "", "test-key"),
        ("game", " 200 ", "", "", "test-key"),
        ("game", 200, "", "", "test-key"),
        ("game", "", "", "", "test-key"),
        ("game", "abc", "", "", "test-key"),
        ("branch", "200", "", "", "test-key"),
        ("branch", "200", "  ", "", "test-key"),
        ("", "200", "", "", "test-key"),
        ("fork", "200", "", "", "test-key"),
        ("game", "200", "", "", "bad-401"),
        ("game", "200", "", "cookie", "bad-401"),
        ("game", "200", "", "", "bad-err"),
        ("game", "200", "", "", "bad-json"),
        ("game", "200", "", "", "bad-empty"),
        ("game", "200", "", "", "bad-list"),
        ("game", "200", "", "", "bad-err-empty"),
        ("game", "200", "", "", "bad-ws"),
        ("game", "200", "", "", "down"),
        ("game", "200", "", "", "timeout"),
        ("game", "200", "", "", "oserr"),
    ]:
        rows.append(line("request", kind, appid, branch=branch, cookie=cookie, key=key))
    rows.append(line("request", "game", "200", key="test-key"))
    rows.append(line("request", "game", "200", branch="b", key="test-key", cookie="c"))

    # fetch
    f = "https://generator.ryuu.lol/fixes/"
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), W + "/dry/a.zip", "", True))
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), W + "/drydir", "", True, dest_is_dir=True))
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), W + "/dryslash/", "", True))
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), W + "/dryback\\", "", True))
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), W + "/existing_dir", "", True))
    rows.append(line("fetch", fix(filename="X.RAR", url=f + "X.RAR"), W + "/dry/x.zip", "", True))
    rows.append(line("fetch", fix(filename="a.RaR", url=f + "a.zip"), W + "/dry/x.zip", "", True))
    rows.append(line("fetch", fix(filename="a.rar ", url=f + "a.zip"), W + "/dry/x.zip", "", True))
    rows.append(line("fetch", fix(filename="", url=f + "a.zip"), W + "/dry/no_name", "", True))
    rows.append(line("fetch", fix(filename="", url=f + "a.zip"), W + "/existing_dir", "", True))
    rows.append(line("fetch", fix(filename="nocreds.zip", url=f + "nocreds.zip"), W + "/real/nocreds.zip"))
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), W + "/real/cookie/a.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="b.zip", url=f + "b.zip"), W + "/real/key/b.zip", key="good-key"))
    rows.append(line("fetch", fix(filename="c.zip", url=f + "c.zip"), W + "/real/both/c.zip", "good-cookie", key="good-key"))
    rows.append(line("fetch", fix(filename="c.zip", url=f + "c.zip"), W + "/realdir", "good-cookie", dest_is_dir=True))
    rows.append(line("fetch", fix(filename="d.zip", url=f + "nolen/d.zip"), W + "/real/nolen/d.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="e.zip", url=f + "badlen/e.zip"), W + "/real/badlen/e.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="f.zip", url=f + "trunc/f.zip"), W + "/real/trunc/f.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="g.zip", url=f + "html/g.zip"), W + "/real/html/g.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="h.zip", url=f + "empty/h.zip"), W + "/real/empty/h.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="i.zip", url=f + "badzip/i.zip"), W + "/real/badzip/i.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="j.zip", url=f + "401json/j.zip"), W + "/real/401j/j.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="k.zip", url=f + "401json/k.zip"), W + "/real/401k/k.zip", key="good-key"))
    rows.append(line("fetch", fix(filename="l.zip", url=f + "401html/l.zip"), W + "/real/401l/l.zip", key="good-key"))
    rows.append(line("fetch", fix(filename="m.zip", url=f + "404/m.zip"), W + "/real/404/m.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="n.zip", url=f + "500/n.zip"), W + "/real/500/n.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="o.zip", url=f + "403/o.zip"), W + "/real/403/o.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="p.zip", url=f + "down/p.zip"), W + "/real/down/p.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="q.zip", url=f + "timeout/q.zip"), W + "/real/timeout/q.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="r.zip", url=f + "oserror/r.zip"), W + "/real/oserror/r.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="rel.zip", url=f + "rel.zip"), W + "/real/rel.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="üñî.zip", url=f + "uni/üñî.zip"), W + "/real/uni/üñî.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="zz.zip", url="not-a-url"), W + "/real/badurl/zz.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="zz.zip", url="ftp://x/y/zz.zip"), W + "/real/badurl/zz.zip", "good-cookie"))
    rows.append(line("fetch", {"filename": "a.zip"}, W + "/real/dict/a.zip", "good-cookie"))
    rows.append(line("fetch", None, W + "/real/none/a.zip", "good-cookie"))
    rows.append(line("fetch", "x", W + "/real/str/a.zip", "good-cookie"))
    rows.append(line("fetch", [1], W + "/real/list/a.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename=5, url=f + "a.zip"), W + "/real/int/a.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename=["a.zip"], url=f + "a.zip"), W + "/real/listname/a.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename=None, url=f + "a.zip"), W + "/real/nonename/a.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), None, "", True))
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), 123, "", True))
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), {"$path": W + "/dry/path/a.zip"}, "", True))
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), W + "/afile.txt/sub/x.zip", "good-cookie"))
    rows.append(line("fetch", fix(filename="a.zip", url=f + "a.zip"), W + "/existing_dir", "good-cookie", dest_is_dir=True))

    OUT.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    print("wrote", len(rows), "inputs to", OUT)


if __name__ == "__main__":
    main()
