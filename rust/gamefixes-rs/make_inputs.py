import json
import os

ROOT = os.path.dirname(os.path.abspath(__file__))


def b(text):
    if isinstance(text, str):
        text = text.encode("utf-8")
    return {"$bytes": list(text)}


def add(rows, fn, args, note):
    del note
    rows.append({"fn": fn, "args": args})


catalogue = {
    "games": [
        {
            "appid": "2161700",
            "name": "Persona 3 Reload",
            "header_image": "https://cdn.example/2161700.jpg",
            "fixCount": "3",
            "tags": [{"id": "t1"}, {"id": "t2", "name": "Raw"}, 7, {"id": ""}],
        },
        {"appid": 440, "name": 123, "fixCount": "bad", "tags": "not-a-list"},
        {
            "appid": "bad",
            "name": "No Tags",
            "fixCount": 2.7,
            "header_image": None,
            "tags": [123, {"id": ""}, "x", {}, {"id": "missing"}],
        },
        {"appid": "unknown", "name": "Unknown", "fixCount": -5, "tags": [{"id": "missing"}]},
        "not-a-game",
        None,
        [],
    ],
    "tags": [
        {"id": "t1", "name": "Online Fix", "slug": "online-fix", "color": "#fff"},
        {"id": "t2", "name": "Generic", "slug": "generic", "color": "red"},
        {"id": "", "name": "Empty", "slug": "empty", "color": ""},
        {"id": "t1", "name": "Duplicate", "slug": "dup", "color": "blue"},
        {"id": "t3"},
        {"id": 5, "name": None, "slug": [], "color": {}},
        "bad",
    ],
}

fixes_body = {
    "appid": "999",
    "fixes": [
        {
            "id": "f1",
            "title": "22672075",
            "description": "Voices fix",
            "tags": [{"id": "t1", "name": "Online Fix", "slug": "online-fix", "color": "#f00"}, 3],
            "hasManifest": True,
            "hasFix": " true ",
            "manifestFilename": "m.zip",
            "fixFilename": "x_fix.zip",
            "createdAt": "2026-01-02T03:04:05Z",
        },
        {
            "id": "f2",
            "title": "123",
            "tags": [],
            "hasManifest": "YES",
            "hasFix": 1,
        },
        {
            "id": "f3",
            "hasManifest": "0",
            "hasFix": "no",
        },
        {
            "id": "f4",
            "hasManifest": -1,
            "hasFix": 0,
        },
        {
            "id": "f5",
            "hasManifest": 2.5,
            "hasFix": [],
        },
        {
            "hasManifest": {},
            "hasFix": None,
        },
        "not-a-fix",
        None,
    ],
}

rows = []
add(rows, "parse_catalogue", [b(json.dumps(catalogue))], "full catalogue with mixed tags")
add(rows, "parse_catalogue", [b("{}")], "empty object")
add(rows, "parse_catalogue", [b(json.dumps({"games": "nope", "tags": {}}))], "wrong collection types")
add(rows, "parse_catalogue", [b(json.dumps({"games": [], "tags": []}))], "empty lists")
add(rows, "parse_catalogue", [b(json.dumps({"games": [{"tags": [{"id": "t1"}]}], "tags": [{"id": "t1", "slug": "s"}]}, ensure_ascii=False).encode("utf-8"))], "minimal game")
add(rows, "parse_catalogue", [b("not json")], "invalid json")
add(rows, "parse_catalogue", [b("[]")], "json array")
add(rows, "parse_catalogue", [b('"hello"')], "json string")
add(rows, "parse_catalogue", [b("123")], "json number")
add(rows, "parse_catalogue", [b("true")], "json bool")
add(rows, "parse_catalogue", [b("null")], "json null")
add(rows, "parse_catalogue", [b(b"\xff\xfe\x00bad")], "bad utf8")
add(rows, "parse_catalogue", [b("")], "empty bytes")
add(rows, "parse_catalogue", [b('{"games": [}')], "trailing syntax error")

add(rows, "parse_fixes", [b(json.dumps(fixes_body)), "440"], "full fixes with flags")
add(rows, "parse_fixes", [b(json.dumps({"appid": "", "fixes": fixes_body["fixes"][:2]})), " 77 "], "empty data appid")
add(rows, "parse_fixes", [b(json.dumps({"appid": 5, "fixes": fixes_body["fixes"][:1]})), "10"], "non-string data appid")
add(rows, "parse_fixes", [b(json.dumps({"fixes": [{"id": "x", "hasManifest": "TRUE", "hasFix": "Yes"}]})), ""], "flag spellings")
add(rows, "parse_fixes", [b(json.dumps({"fixes": [{"id": "x", "hasManifest": 0.0, "hasFix": "2"}]})), "20"], "falsy flags")
add(rows, "parse_fixes", [b("{}"), "30"], "missing fixes")
add(rows, "parse_fixes", [b('{"fixes": "nope"}'), "30"], "fixes not list")
add(rows, "parse_fixes", [b('{"fixes": [], "appid": "55"}'), "30"], "empty fixes override")
add(rows, "parse_fixes", [b("not json"), "1"], "invalid json")
add(rows, "parse_fixes", [b("[]"), "1"], "json array")
add(rows, "parse_fixes", [b("null"), "1"], "json null")
add(rows, "parse_fixes", [b("true"), "1"], "json bool")

def fix(attrs):
    return {"$object": "Fix", "attrs": attrs}

add(rows, "describe", [fix({
    "id": "f1", "appid": "2161700", "title": "22672075", "description": "d",
    "tags": [
        {"$object": "Tag", "attrs": {"id": "t1", "name": "Online Fix", "slug": "online-fix", "color": "#f00"}},
        {"$object": "Tag", "attrs": {"id": "t2", "name": "Generic", "slug": "generic", "color": "red"}},
    ],
    "has_manifest": True, "has_fix": True, "manifest_filename": "m.zip",
    "fix_filename": "x_fix.zip", "created_at": "2026-01-02",
})], "both slots with tags")
add(rows, "describe", [fix({
    "title": "123", "tags": [], "has_manifest": True, "has_fix": False,
})], "manifest only no tags")
add(rows, "describe", [fix({
    "title": "", "tags": [{"$object": "Tag", "attrs": {"name": "Only"}}],
    "has_manifest": False, "has_fix": True,
})], "fix only empty title")
add(rows, "describe", [fix({"has_manifest": False, "has_fix": False})], "no slots no title")
add(rows, "describe", [fix({"has_manifest": "yes", "has_fix": 0})], "truthy strings in flags")
add(rows, "describe", [fix({"title": "b", "tags": [{"$object": "Tag", "attrs": {}}], "has_manifest": 1, "has_fix": 1})], "empty tag name")
add(rows, "describe", [{"has_manifest": True}], "plain dict")
add(rows, "describe", [None], "none")

path = os.path.join(ROOT, "gamefixes_inputs.jsonl")
with open(path, "w", encoding="utf-8", newline="\n") as handle:
    for row in rows:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
print("inputs:", len(rows))
