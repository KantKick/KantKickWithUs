import json
import os

ROOT = os.path.dirname(os.path.abspath(__file__))

rows = []


def add(fn, args):
    rows.append({"fn": fn, "args": args})


def linkfix(**attrs):
    base = {
        "source": "crakfiles",
        "name": "Far Cry 5",
        "buildid": "123456",
        "url": "https://pixeldrain.com/u/AbC_123-x",
        "filename": "fix.zip",
        "size_text": "",
        "badges": ["Crack Only"],
        "source_crack": [],
        "original_download": [],
    }
    base.update(attrs)
    return {"$object": "LinkFix", "attrs": base}


def entry(payload_entry, source="hvauto"):
    return [source, payload_entry]


valid_entry = {
    "name": "  Far Cry 5  ",
    "buildid": " 10359962 ",
    "fixes": [
        {
            "href": " https://pixeldrain.com/u/abc123 ",
            "filename": " fix.zip ",
            "size": " 1.2 GB ",
            "badges": [" Online ", "", 5, None, " Fix "],
        }
    ],
    "source_crack": [" post1 ", "", 7, None, " post2 "],
    "original_download": ["https://example/a", "  ", 3],
}

for source in ("hvauto", "crakfiles"):
    add("parse", [source, [valid_entry]])
add("parse", ["hvauto", [{"name": "Empty Fixes", "buildid": "", "fixes": []}]])
add("parse", ["crakfiles", [{"name": "No Build", "fixes": [{"href": "https://x", "name": "fallback name"}]}]])
add("parse", ["hvauto", [{"name": "Badges Not List", "buildid": "1", "fixes": [{"href": "h", "filename": "", "badges": "nope"}]}]])
add("parse", ["hvauto", [{"name": "No Filename Name", "buildid": "1", "fixes": [{"href": "h", "name": "Named", "filename": ""}]}]])
add("parse", ["hvauto", [{"name": "No Filename No Name", "buildid": "1", "fixes": [{"href": "h"}]}]])
add("parse", ["hvauto", [{"name": "Missing Href", "buildid": "1", "fixes": [{"filename": "x.zip"}]}]])
add("parse", ["hvauto", [{"name": "Fix Not Object", "buildid": "1", "fixes": ["bad"]}]])
add("parse", ["hvauto", [{"name": "No Fixes List", "buildid": "1", "fixes": {}}]])
add("parse", ["hvauto", [{"name": "", "fixes": []}]])
add("parse", ["hvauto", [{"name": "Bad Build", "buildid": "12x", "fixes": []}]])
add("parse", ["hvauto", [{"name": "Long Build", "buildid": "1234567890123", "fixes": []}]])
add("parse", ["hvauto", [{"name": "Neg Build", "buildid": "-5", "fixes": []}]])
add("parse", ["hvauto", [{"name": "Spaces Build", "buildid": "  ", "fixes": []}]])
add("parse", ["hvauto", [{"name": "Entry Not Object", "buildid": "1", "fixes": []}, 5]])
add("parse", ["hvauto", [{"name": "Fixes Entries", "buildid": "", "fixes": [{"href": "a", "filename": "f.zip", "badges": [1, 2]}]}]])
add("parse", ["hvauto", []])
add("parse", ["hvauto", {}])
add("parse", ["hvauto", "str"])
add("parse", ["hvauto", None])
add("parse", ["hvauto", 5])
add("parse", ["bogus", []])
add("parse", ["", []])
add("parse", ["CRAK", [valid_entry]])

add("file_url", [linkfix()])
add("file_url", [linkfix(url="http://pixeldrain.com/u/abc123")])
add("file_url", [linkfix(url="https://www.pixeldrain.com/u/abc123/")])
add("file_url", [linkfix(url="https://pixeldrain.com/u/abc123?x=1")])
add("file_url", [linkfix(url="https://pixeldrain.com/u/")])
add("file_url", [linkfix(url="https://pixeldrain.com/d/abc123")])
add("file_url", [linkfix(url="https://buzzheavier.com/xyz")])
add("file_url", [linkfix(url="https://vikingfile.com/f/xyz")])
add("file_url", [linkfix(url="https://example.com/x")])
add("file_url", [linkfix(url="")])
add("file_url", [linkfix(url="https://PIXELDRAIN.COM/u/abc123")])
add("file_url", [linkfix(url="https://pixeldrain.com/u/a.b")])

add("describe", [linkfix()])
add("describe", [linkfix(filename="", buildid="", source="hvauto", url="https://buzzheavier.com/x", badges=[], size_text="")])
add("describe", [linkfix(filename="fix.rar", buildid="", source="hvauto", url="https://vikingfile.com/x", badges=["Fix", "Online"], size_text="12 MB")])
add("describe", [linkfix(filename="fix.7z", buildid="1", badges=["Crack Only"], url="https://pixeldrain.com/u/x")])
add("describe", [linkfix(filename="", buildid="999", url="https://pixeldrain.com/u/x", badges=["One", "Two"])])
add("describe", [linkfix(filename=".zip", buildid="0", url="", badges=[], size_text="  ")])
add("describe", [linkfix(filename="archive.ZIP", buildid="42", url="not-a-url", badges=["badge"])])

path = os.path.join(ROOT, "linkfixes_inputs.jsonl")
with open(path, "w", encoding="utf-8", newline="\n") as handle:
    for row in rows:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
print("inputs:", len(rows))
