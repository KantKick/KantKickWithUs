import json
import os

ROOT = os.path.dirname(os.path.abspath(__file__))

rows = []


def add(fn, args):
    rows.append({"fn": fn, "args": args})


# forum_url
add("forum_url", [])
add("forum_url", ["20"])
add("forum_url", ["20", 1])
add("forum_url", ["", 2])
add("forum_url", ["0", 0])
add("forum_url", ["a b&c=1", -1])
add("forum_url", ["форум", 3])
# search_url
add("search_url", ["Far Cry"])
add("search_url", ["Far Cry", "22", 0])
add("search_url", ["a&b=c+ d?", "20", 2])
add("search_url", ["", "", 0])
add("search_url", ["игра", "", 1])
# topic_url
add("topic_url", ["123456", 0])
add("topic_url", ["123456", 50])
add("topic_url", [123456, 0])
add("topic_url", [True, 0])
add("topic_url", [None, 0])
add("topic_url", [["a"], 0])
add("topic_url", ["", -5])
# absolute
add("absolute", ["viewtopic.php?t=1&sid=abc"])
add("absolute", ["viewtopic.php?t=1&sid=abc", "https://cs.rin.ru/forum/viewforum.php?f=22"])
add("absolute", ["/forum/viewtopic.php?t=2&start=25", "https://cs.rin.ru/forum/"])
add("absolute", ["https://example.com/x?sid=1&a=2&sid=3"])
add("absolute", ["//example.com/x"])
add("absolute", ["", "https://cs.rin.ru/forum/"])
add("absolute", ["  a b?x=1  ", "https://cs.rin.ru/forum/"])
add("absolute", ["a%20b?q=1&q=2", "https://example.com/base/page"])
add("absolute", ["x", None])
add("absolute", ["viewtopic.php?t=5", "https://cs.rin.ru/forum/viewforum.php?f=22"])
# topic_id_of
add("topic_id_of", ["12345"])
add("topic_id_of", ["https://cs.rin.ru/forum/viewtopic.php?f=22&t=12345&sid=zz"])
add("topic_id_of", ["viewtopic.php?t=12345"])
add("topic_id_of", ["  https://cs.rin.ru/forum/viewtopic.php?t=99  "])
add("topic_id_of", ["https://cs.rin.ru/forum/viewtopic.php?t=abc"])
add("topic_id_of", ["https://cs.rin.ru/forum/viewtopic.php?t=12x"])
add("topic_id_of", ["https://cs.rin.ru/forum/viewforum.php?f=22"])
add("topic_id_of", [""])
add("topic_id_of", ["https://cs.rin.ru/forum/viewtopic.php?t=%31%32"])
add("topic_id_of", ["https://cs.rin.ru/forum/viewtopic.php?t=1&t=2"])
add("topic_id_of", ["https://cs.rin.ru/forum/viewtopic.php?t="])
add("topic_id_of", ["https://cs.rin.ru/forum/viewtopic.php?t=²"])
add("topic_id_of", ["https://cs.rin.ru/forum/viewtopic.php?t=١٢"])
# text_of
add("text_of", ["<b>Hello</b> &amp; <i>world</i>"])
add("text_of", ["  a\n b\tc  "])
add("text_of", ["<a href=\"x\">one</a><br/>two"])
add("text_of", ["&nbsp;&#x27;&quot;&lt;&gt;&#39;"])
add("text_of", ["<p>a &amp; b &UnknownEntity; c</p>"])
add("text_of", ["plain text"])
add("text_of", [""])
add("text_of", ["<div>a<!-- c -->b</div>"])
add("text_of", ["<span>&copy; 2026</span>"])
add("text_of", ["<b>unclosed"])
# anchors
add("anchors", ['<a href="viewtopic.php?t=1&sid=abc" class="topictitle">Topic <b>One</b></a>'])
add("anchors", ['<A HREF="one" CLASS="TopTitle">One</A><a href="two">Two</a>'])
add("anchors", ['<a name="x">no href</a><a href="">empty</a>'])
add("anchors", ['<a href="one" class="topictitle" class="other">Last class</a>'])
add("anchors", ['<a\nhref="multi\nline"\nclass="foo"> Body </a>'])
add("anchors", ['<a href="a&amp;b">x &amp; y</a>'])
add("anchors", ['<a href="x" class="TOPIC TITLE">Hi</a>'])
add("anchors", ['<a href="x" class="ΤΟΠ">Greek</a>'])
# topic_rows
row_html = (
    '<dl class="row-item"><dt><a href="viewtopic.php?f=22&t=123&sid=abc" '
    'class="topictitle">Game <b>Name</b></a></dt>'
    '<dd class="posts">5</dd><dd class="views">1,234</dd></dl>'
    '<dl class="row-item"><dt><a href="https://cs.rin.ru/forum/viewtopic.php?t=456" '
    'class="topictitle">Other</a></dt>'
    '<dd class="posts">1.2</dd><dd class="views">9</dd></dl>'
)
add("topic_rows", [row_html])
add("topic_rows", [row_html, "https://cs.rin.ru/forum/viewforum.php?f=22"])
add("topic_rows", ['<a href="viewtopic.php?t=789" class="topictitle">Search Row</a>'])
add("topic_rows", ['<dl class="row-item"><dt><a href="viewtopic.php?t=1" class="topictitle">A</a></dt><dd class="posts">10</dd><dd class="views">20</dd></dl><dl class="row-item"><dt><a href="viewtopic.php?t=1" class="topictitle">B</a></dt><dd class="posts">30</dd><dd class="views">40</dd></dl>'])
add("topic_rows", ['<dl class="row-item"><dt>No anchor</dt></dl><dl class="row-item"><dt><a href="viewtopic.php?t=x" class="topictitle">Bad id</a></dt></dl>'])
add("topic_rows", ['<dl class="row-item"><dt><a href="viewtopic.php?t=9" class="TITLE toptitle">T</a></dt><dd class="POSTS">١٢</dd><dd class="views">3,4</dd></dl>'])
add("topic_rows", ['<dl class="row-item"><dt><a href="viewtopic.php?t=5" class="topictitle">T</a></dt></dl>', "https://example.com/forum/page"])
add("topic_rows", [""])
# thread_title
add("thread_title", ["<h2>Game <b>Title</b></h2>"])
add("thread_title", ["<H2 class=x>One &amp; Two</H2><h2>Second</h2>"])
add("thread_title", ["no title"])
add("thread_title", ["<h2></h2>"])
add("thread_title", ["<h2><span> spaced </span></h2>"])
# downloads_of
download_html = (
    '<div id="p100"></div><a href="download/file.php?id=55&sid=abc">fix.zip</a>'
    '<div id="p200"></div><a href="./download/file.php?id=55">dup</a>'
    '<a href="/forum/download/file.php?id=56">  </a>'
    '<a href="download/file.php?id=57">name &amp; more</a>'
    '<a href="download/file.php?mode=view&id=58">view</a>'
)
add("downloads_of", [download_html])
add("downloads_of", [download_html, "https://cs.rin.ru/forum/viewtopic.php?t=1"])
add("downloads_of", ['<a href="download/file.php">no id</a>'])
add("downloads_of", ['<a href="x/download/file.php?id=1">A</a><a href="download/file.php?id=1">B</a>'])
add("downloads_of", ['<a href="download/file.php?id=7"><b>File</b></a>'])
add("downloads_of", [""])
# links_of
links_html = (
    '<div id="p300"></div><a href="https://pixeldrain.com/u/abc">Mirror <b>1</b></a>'
    '<a href="https://cs.rin.ru/forum/viewtopic.php?t=2">internal</a>'
    '<a href="https://sub.rin.ru/x">rin</a>'
    '<a href="https://pixeldrain.com/u/abc">dup</a>'
    '<a href="https://example.com/ucp.php">ucp</a>'
    '<a href="HTTP://Example.COM/x?sid=1"> Example </a>'
    '<a href="ftp://example.com/a">ftp</a>'
    '<a href="//example.com/proto">proto</a>'
    '<a href="relative">rel</a>'
)
add("links_of", [links_html])
add("links_of", [links_html, "https://cs.rin.ru/forum/viewtopic.php?t=10"])
add("links_of", ['<a href="https://example.com/path">   </a>'])
add("links_of", ['<a href="https://example.com/faq.php">faq</a>'])
add("links_of", ['<a href="https://other.org/x">x</a>', "https://example.com/page"])
add("links_of", [""])
# page_count
add("page_count", ['<a href="viewtopic.php?t=1&start=0">1</a><a href="viewtopic.php?t=1&start=25">2</a><a href="viewtopic.php?t=1&start=100">5</a>'])
add("page_count", ['<a href="viewtopic.php?t=1">only</a>'])
add("page_count", ['<a href="viewforum.php?start=999">x</a>'])
add("page_count", ['<a href="viewtopic.php?start=abc">x</a><a href="viewtopic.php?start=50">x</a>'])
add("page_count", ['<a href="https://cs.rin.ru/forum/viewtopic.php?t=2&start=50">x</a>'])
add("page_count", ['<a href="viewtopic.php?t=2&start=²">x</a>'])
add("page_count", [""])
# is_login_wall
add("is_login_wall", ["<html>You must be logged in</html>"])
add("is_login_wall", ["clean page"])
add("is_login_wall", ["nothing", 401])
add("is_login_wall", ["nothing", 403])
add("is_login_wall", ["nothing", 500])
add("is_login_wall", ["YOU NEED TO BE LOGGED IN"])
add("is_login_wall", ["Information\n\n  You are not logged in"])
add("is_login_wall", ["not authorised to read this forum", 200])
# safe_name
add("safe_name", ["fix.zip"])
add("safe_name", [r"..\..\Start Menu"])
add("safe_name", ["a/b\\c:d*e?f\"g<h>i|j"])
add("safe_name", ["\x00\x01\x1fname.txt"])
add("safe_name", ["  .hidden.  "])
add("safe_name", [""])
add("safe_name", ["...  "])
add("safe_name", ["", "fallback.bin"])
add("safe_name", ["dir/", "fallback"])
add("safe_name", ["игра.zip"])
add("safe_name", ["a/b/c"])
# decode
add("decode", [{"$bytes": list("hello".encode("utf-8"))}])
add("decode", [{"$bytes": list("привет".encode("cp1251"))}])
add("decode", [{"$bytes": list("привет".encode("cp1251"))}, "windows-1251"])
add("decode", [{"$bytes": [0xff, 0xfe]}, ""])
add("decode", [{"$bytes": list("café".encode("utf-8"))}, "latin-1"])
add("decode", [{"$bytes": [0x98]}])
add("decode", [{"$bytes": [0x98]}, "cp1251"])
add("decode", [{"$bytes": [0xc3, 0x28]}, "ascii"])
add("decode", [{"$bytes": []}])
add("decode", [{"$bytes": [0x41, 0x42]}, "bogus-codec"])

path = os.path.join(ROOT, "csrin_inputs.jsonl")
with open(path, "w", encoding="utf-8", newline="\n") as handle:
    for row in rows:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
print("inputs:", len(rows))
