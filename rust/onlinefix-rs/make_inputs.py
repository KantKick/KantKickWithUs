import json
import os

ROOT = os.path.dirname(os.path.abspath(__file__))


def b(text):
    if isinstance(text, str):
        text = text.encode("utf-8")
    return {"$bytes": list(text)}


def hit(title, url, ratio=0.0):
    return {"$object": "Hit", "attrs": {"title": title, "url": url, "ratio": ratio}}


rows = []


def add(fn, args):
    rows.append({"fn": fn, "args": args})


cp1251 = "Привет мир".encode("cp1251")
add("decode", [b("hello мир"), "utf-8"])
add("decode", [b(cp1251), "windows-1251"])
add("decode", [b(cp1251), "cp1251"])
add("decode", [b(cp1251), "unknown-charset"])
add("decode", [b("\xff\xfe"), "utf-8"])
add("decode", [b("\xff\xfe"), "cp1251"])
add("decode", [b("abc"), ""])
add("decode", [b("\x00\x01\x80"), "latin-1"])
add("decode", [b("hello"), "ucs-2"])
add("decode", [b("\x00h\x00i"), "utf-16"])
add("decode", [b(""), "utf-8"])

html_anchors = """
<a href="/games/123-Portal.html" title="x"><img src="a.png"></a>
<a class="title" HREF="/games/123-Portal.html#comment">Portal &amp; Friends</a>
<A HREF='/single'>single quotes</A>
<a href="/games/a?x=1&amp;y=2"><b>Bold</b>   spaced
 text &#1080; &copy; &bogus; &amp</a>
<a href="">empty</a>
<a href="/no-close">broken
"""
add("anchors", [html_anchors])
add("anchors", ["<a href=\"x\">one</a><a href=\"y\">two</a>"])
add("anchors", [""])
add("anchors", ["<a href=\"/a>b\">text</a>"])
add("anchors", ["<a href=\"1\"><span>hello</span> <span>world</span></a>"])

for want, got in [
    ("", ""),
    ("", "x"),
    ("Portal", "portal"),
    ("  Portal  2 ", "portal 2"),
    ("Hello World", "Hello WOrld!"),
    ("abc", "xyz"),
    ("abc", "abc"),
    ("Persona 3 Reload", "Persona 4 Golden"),
    ("Ünïcode 日本", "ünïcode 日本"),
    ("a" * 250 + "b", "a" * 250 + "c"),
    ("ab" * 120, "ba" * 120),
]:
    add("ratio", [want, got])
    add("ratio", [got, want])

search_html = """
<a href="/games/100-Foo-Game.html"><img src="thumb.jpg"></a>
<a href="/games/100-Foo-Game.html">Foo Game</a>
<a href="/games/100-Foo-Game.html#comment">Comment</a>
<a href="https://online-fix.me/games/200-Bar.html">Bar &amp; Baz</a>
<a href="/games/200-Bar.html">Second</a>
<a href="/other/100">Other</a>
<a href="/games/300-Relative.html">Relative</a>
<a href="//online-fix.me/games/400-Proto.html">Proto</a>
"""
add("search_hits", [search_html, "Foo"])
add("search_hits", [search_html, "Bar & Baz"])
add("search_hits", [search_html, ""])
add("search_hits", [search_html, "  foo   game "])
add("search_hits", ["", "x"])

page = """
<html><body>
<a href="https://uploads.online-fix.me/fix/123/">download fix from server</a>
<a href="/files">other</a>
</body></html>
"""
add("fix_link", [page, "https://online-fix.me/games/100-Foo-Game.html"])
add("fix_link", ["<a href='rel/fix'>Скачать фикс с сервера</a>", "https://online-fix.me/games/1.html"])
add("fix_link", ["<a href='/dl'>СКАЧАТЬ ФИКС С СЕРВЕРА</a>", "https://online-fix.me/games/1.html"])
add("fix_link", ["<a href='/dl'>download</a>", "https://online-fix.me/games/1.html"])
add("fix_link", ["", "https://online-fix.me/"])
add("fix_link", ["<a href=\"https://other.example/x\">Скачать фикс с сервера</a>", "https://online-fix.me/a/b.html"])

listing = """
<a href="../">Parent</a>
<a href="Fix%20Repair/">Fix Repair/</a>
<a href="Root.rar">Root rar</a>
<a href="sub/dir">Dir link</a>
<a href="dir2/">dir2/</a>
<a href="file.ZIP">zip</a>
<a href="archive.7z?x=1#frag">7z</a>
<a href="notes.txt">txt</a>
<a href="https://uploads.online-fix.me/a/b.rar">abs</a>
"""
add("listing_links", [listing, "https://uploads.online-fix.me/fix/"])
add("listing_links", [listing, "https://uploads.online-fix.me/fix/index.html"])
add("listing_links", ["", "https://uploads.online-fix.me/"])
add("listing_links", ["<a href='/x/'>d</a><a href='/x.tar.gz'>not</a>", "http://h/base"])

fixes = [
    hit("Portal", "https://online-fix.me/games/1.html", 0.9),
    hit("Portal 2", "https://online-fix.me/games/2.html", 0.5),
    hit("Portal Stories", "https://online-fix.me/games/3.html", 0.5),
    hit("Other", "https://online-fix.me/games/4.html", 0.1),
]
add("best", [fixes, ""])
add("best", [fixes, "Portal"])
add("best", [fixes, "Nothing"])
add("best", [[], ""])
add("best", [[], "x"])
add("best", [fixes[:2], "2"])
add("best", [[{"$object": "Hit", "attrs": {"title": "A", "url": "u", "ratio": 0.0}}], ""])
add("best", [[{"$object": "Hit", "attrs": {"title": "A", "url": "u", "ratio": 0.499}}], ""])
add("best", [[{"ratio": 0.9}], ""])
add("best", [fixes, ""])

fixture = os.path.join(ROOT, "fixtures", "applied")
os.makedirs(fixture, exist_ok=True)
with open(os.path.join(fixture, ".onlinefix_applied"), "w", encoding="utf-8") as handle:
    handle.write("online-fix.me\nPortal\nhttps://example/archive.rar\n")
add("applied", [{"$path": fixture}])
add("applied", [fixture])
add("applied", [{"$path": os.path.join(fixture, "missing")}])
add("applied", [""])

path = os.path.join(ROOT, "onlinefix_inputs.jsonl")
with open(path, "w", encoding="utf-8", newline="\n") as handle:
    for row in rows:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
print("inputs:", len(rows))
