import json
import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
SEED = os.path.join(ROOT, "seed", "sites")


def mk(rel):
    path = os.path.join(SEED, rel)
    os.makedirs(path, exist_ok=True)
    return path


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def record_dict(overrides=None):
    base = {
        "version": 1,
        "appid": 999,
        "name": "JSON Only",
        "branch": "public",
        "buildid": 1234,
        "fetched_at": "2025-01-01T00:00:00+00:00",
        "dest": "C:/games/json",
        "depots": [
            {
                "depot": 111,
                "manifest": 22222222,
                "size_on_disk": 1024,
                "built": "01/02/2025 03:04:05",
                "name": "Core",
                "source": "manifest",
            }
        ],
        "size_on_disk": 2048,
        "transferred": 1000,
        "key_origins": {"lua": 1},
        "tool_version": "1.2.3",
    }
    if overrides:
        base.update(overrides)
    return base


TEXT_SAMPLE = """Handmade Game -- fetched by zakuro-cli 0.4.2

  Fetched       2024-02-03T04:05:06+00:00
  App id        777
  Branch        beta
  Steam build   555   <- what the store points at now, NOT this folder's identity; see below

  Build identity -- depot and manifest ids. These are what this
  folder holds, and they are stable: asking for the same manifest
  id again is how you get the same bytes. A Steam buildid is not,
  because it moves whenever a new build ships.

    depot    manifest  built                  size
          123   88787727931606958  10/06/2026 13:55:17  1.50 GiB
                          from manifest
                          Base Game
    (no more)

  On disk       1.50 GiB (1073741824 bytes)
  Transferred   1500.00 KiB (1536000 bytes over the network)
  Depot keys    2 from lua, 1 from provider

  Re-fetch or verify exactly this build with
    zaku verify 777 --folder "C:/games/handmade"
  which reads this file and checks the manifests recorded
  here, rather than whatever the store ships today.
"""

OTHER_TEXT = """Other Text Game -- fetched by zakuro-cli 9.9.9

  Fetched       2020-01-01T00:00:00+00:00
  App id        321
  Branch        other
  Steam build   654   <- what the store points at now, NOT this folder's identity; see below

    depot    manifest  built                  size
          456   12345678  01/01/2020 00:00:00  1.00 KiB
"""


def build_seed():
    if os.path.exists(os.path.join(ROOT, "seed")):
        shutil.rmtree(os.path.join(ROOT, "seed"))
    os.makedirs(SEED, exist_ok=True)

    write(
        os.path.join(mk("json_only"), ".zaku", "build.json"),
        json.dumps(record_dict(), indent=2, ensure_ascii=False) + "\n",
    )
    write(os.path.join(mk("text_only"), "Zakuinfo.txt"), TEXT_SAMPLE)
    write(
        os.path.join(mk("both"), ".zaku", "build.json"),
        json.dumps(record_dict({"appid": 1111, "name": "From JSON"}), indent=2) + "\n",
    )
    write(os.path.join(mk("both"), "Zakuinfo.txt"), TEXT_SAMPLE)
    write(
        os.path.join(mk("bad_json_good_text"), ".zaku", "build.json"),
        "{ not valid json\n",
    )
    write(os.path.join(mk("bad_json_good_text"), "Zakuinfo.txt"), TEXT_SAMPLE)
    write(
        os.path.join(mk("json_bad_fields_good_text"), ".zaku", "build.json"),
        json.dumps({"depots": [], "appid": "not-an-int"}) + "\n",
    )
    write(os.path.join(mk("json_bad_fields_good_text"), "Zakuinfo.txt"), OTHER_TEXT)
    write(
        os.path.join(mk("json_missing_depots_good_text"), ".zaku", "build.json"),
        json.dumps({"appid": 5, "name": "No depots key"}) + "\n",
    )
    write(os.path.join(mk("json_missing_depots_good_text"), "Zakuinfo.txt"), OTHER_TEXT)
    write(
        os.path.join(mk("json_odd"), ".zaku", "build.json"),
        json.dumps(
            {
                "appid": 42,
                "name": 123,
                "depots": "abc",
                "key_origins": {
                    "a": "5",
                    "b": "x",
                    "c": -7,
                    "d": 1.5,
                    "e": True,
                },
            }
        )
        + "\n",
    )
    write(
        os.path.join(mk("json_depot_mix"), ".zaku", "build.json"),
        json.dumps(
            {
                "appid": 43,
                "depots": [
                    1,
                    "x",
                    {
                        "depot": "7",
                        "manifest": 8,
                        "built": 99,
                        "name": None,
                        "source": False,
                    },
                ],
            }
        )
        + "\n",
    )
    write(
        os.path.join(mk("bad_text"), "Zakuinfo.txt"),
        "just a note\nnot a build record\n",
    )
    write(os.path.join(mk("whitespace"), "Zakuinfo.txt"), "   \n\t\n  \n")
    mk("empty")
    mk("write_fail_json/.zaku/build.json")
    write(
        os.path.join(SEED, "write_fail_json", ".zaku", "build.json", "keep"),
        "x",
    )
    mk("write_fail_text")
    write(
        os.path.join(SEED, "write_fail_text", "Zakuinfo.txt", "keep"),
        "x",
    )
    write(os.path.join(mk("existing"), "Zakuinfo.txt"), "OLD TEXT\n")
    write(
        os.path.join(mk("existing"), ".zaku", "build.json"),
        '{"old": true}\n',
    )

    sites = os.path.join(ROOT, "sites")
    if os.path.exists(sites):
        shutil.rmtree(sites)
    shutil.copytree(SEED, sites)


def depot(depot_id=0, manifest_id=0, size_on_disk=0, built="", name="", source=""):
    return {
        "$object": "DepotEntry",
        "attrs": {
            "depot_id": depot_id,
            "manifest_id": manifest_id,
            "size_on_disk": size_on_disk,
            "built": built,
            "name": name,
            "source": source,
        },
    }


def rec(**kw):
    attrs = {
        "appid": 440,
        "name": "Team Fortress 2",
        "branch": "public",
        "buildid": 777,
        "fetched_at": "2025-01-02T03:04:05+00:00",
        "dest": "C:/games/tf2",
        "depots": [],
        "size_on_disk": 0,
        "transferred": 0,
        "key_origins": {},
        "tool_version": "1.0.0",
    }
    attrs.update(kw)
    return {"$object": "Record", "attrs": attrs}


def build_inputs():
    base = os.path.join(ROOT, "sites")

    def sp(*parts):
        return os.path.join(base, *parts)

    rich = rec(
        appid=2215260,
        name="Scott Pilgrim — Game",
        branch="beta",
        buildid=10135169,
        fetched_at="2025-06-01T00:00:00+00:00",
        dest='C:/Games/app "quoted"',
        depots=[
            depot(
                1716751,
                88787727931606958,
                1073741824,
                "10/06/2026 13:55:17",
                "Base Game",
                "from manifest",
            ),
            depot(1716752, 12345678, 1536000, "", "", ""),
            depot(1716753, 999999, 512, "(unknown)", "Odd Name", "from lua"),
        ],
        size_on_disk=123456789,
        transferred=1048576,
        key_origins={"zz": 2, "aa": 10, "lua": 1},
        tool_version="0.9.1",
    )
    minimal = {
        "$object": "Record",
        "attrs": {
            "appid": 0,
            "name": "",
            "branch": "",
            "buildid": 0,
            "fetched_at": "",
            "dest": "",
            "depots": [],
            "size_on_disk": 0,
            "transferred": 0,
            "key_origins": {},
            "tool_version": "",
        },
    }
    no_build = rec(
        appid=440,
        name="  My Game  ",
        buildid=0,
        branch="public",
        fetched_at="",
        dest="D:/x",
        depots=[],
        size_on_disk=1023,
        transferred=1536,
        key_origins={"zz": 2, "aa": 10},
        tool_version="",
    )
    tib = rec(
        appid=0,
        name="",
        buildid=0,
        branch="",
        fetched_at="",
        dest="",
        depots=[depot(1, 123456, 1099511627776, "", "", "")],
        size_on_disk=1099511627776,
        transferred=0,
        key_origins={},
        tool_version="x",
    )
    unicode_rec = rec(
        appid=7,
        name="Café — 游戏",
        buildid=1,
        dest="C:/Games/Ünicode",
        depots=[depot(9, 999999, 2048, "01/02/2025", "名字", "source")],
        size_on_disk=2048,
        transferred=2048,
        key_origins={"k": 1},
        tool_version="2.0",
    )
    depots_rec = rec(
        depots=[
            depot(123, 456789),
            depot(0, 111111),
            depot(222, 0),
            depot(333, 999999),
            depot("444", "888888"),
        ]
    )
    inputs = [
        {"fn": "render", "args": [rich]},
        {"fn": "render", "args": [minimal]},
        {"fn": "render", "args": [no_build]},
        {"fn": "render", "args": [tib]},
        {"fn": "render", "args": [unicode_rec]},
        {"fn": "path_for", "args": [{"$path": sp("empty")}]},
        {"fn": "path_for", "args": [sp("empty")]},
        {"fn": "json_path_for", "args": [{"$path": sp("empty")}]},
        {"fn": "json_path_for", "args": [sp("empty")]},
        {"fn": "find_depots", "args": [None]},
        {"fn": "find_depots", "args": [depots_rec]},
        {"fn": "find_depots", "args": [rec(depots=[])]},
        {"fn": "read", "args": [{"$path": sp("empty")}]},
        {"fn": "read", "args": [{"$path": sp("missing")}]},
        {"fn": "read", "args": [{"$path": sp("missing", "nested")}]},
        {"fn": "read", "args": [{"$path": sp("json_only")}]},
        {"fn": "read", "args": [sp("json_only")]},
        {"fn": "read", "args": [{"$path": sp("text_only")}]},
        {"fn": "read", "args": [{"$path": sp("both")}]},
        {"fn": "read", "args": [{"$path": sp("bad_json_good_text")}]},
        {"fn": "read", "args": [{"$path": sp("json_bad_fields_good_text")}]},
        {"fn": "read", "args": [{"$path": sp("json_missing_depots_good_text")}]},
        {"fn": "read", "args": [{"$path": sp("json_odd")}]},
        {"fn": "read", "args": [{"$path": sp("json_depot_mix")}]},
        {"fn": "read", "args": [{"$path": sp("bad_text")}]},
        {"fn": "read", "args": [{"$path": sp("whitespace")}]},
        {"fn": "read", "args": [{"$path": sp("existing")}]},
        {"fn": "write", "args": [{"$path": sp("write_fail_json")}, rich]},
        {"fn": "write", "args": [{"$path": sp("write_fail_text")}, rich]},
        {"fn": "write", "args": [{"$path": sp("new")}, rich]},
        {"fn": "read", "args": [{"$path": sp("new")}]},
        {"fn": "write", "args": [{"$path": sp("new")}, unicode_rec]},
        {"fn": "read", "args": [{"$path": sp("new")}]},
        {"fn": "write", "args": [{"$path": sp("existing")}, unicode_rec]},
        {"fn": "read", "args": [{"$path": sp("existing")}]},
        {"fn": "write", "args": [{"$path": sp("new_minimal")}, minimal]},
        {"fn": "read", "args": [{"$path": sp("new_minimal")}]},
    ]
    with open(
        os.path.join(os.path.dirname(ROOT), "buildinfo_inputs.jsonl"),
        "w",
        encoding="utf-8",
        newline="\n",
    ) as handle:
        for item in inputs:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    return inputs


if __name__ == "__main__":
    build_seed()
    print("inputs:", len(build_inputs()))
