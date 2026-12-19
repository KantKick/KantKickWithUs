import json
import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
SEED = os.path.join(ROOT, "seed")
SITES = os.path.join(ROOT, "sites")


def seed_dir(rel):
    path = os.path.join(SEED, rel)
    os.makedirs(path, exist_ok=True)
    return path


def seed_file(rel, text="x"):
    path = os.path.join(SEED, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def reset():
    if os.path.exists(SEED):
        shutil.rmtree(SEED)
    if os.path.exists(SITES):
        shutil.rmtree(SITES)
    os.makedirs(SEED, exist_ok=True)
    seed_file("blocked", "not a directory\n")
    seed_dir("write_impl_fail/steamcmd_impl.py")
    seed_file("write_impl_fail/steamcmd_impl.py/keep", "x")
    seed_dir("write_launch_fail/steamcmd.cmd")
    seed_file("write_launch_fail/steamcmd.cmd/keep", "x")
    seed_dir("write_dd_fail/DepotDownloader_impl.py")
    seed_file("write_dd_fail/DepotDownloader_impl.py/keep", "x")
    shutil.copytree(SEED, SITES)


def build_inputs():
    base = SITES

    def sp(*parts):
        return os.path.join(base, *parts)

    inputs = [
        {"fn": "stack", "args": [{"$path": sp("a")}]},
        {"fn": "stack", "args": [sp("nested", "b")]},
        {"fn": "stack", "args": [{"$path": sp("Ünicode 中文")}]},
        {"fn": "stack", "args": [{"$path": sp("blocked")}]},
        {"fn": "stack", "args": [{"$path": sp("write_impl_fail")}]},
        {"fn": "stack", "args": [{"$path": sp("write_launch_fail")}]},
        {"fn": "stack", "args": [{"$path": sp("write_dd_fail")}]},
        {"fn": "app_plan", "args": [620]},
        {
            "fn": "app_plan",
            "args": [
                730,
                "Counter-Strike 2",
                "Counter-Strike Global Offensive",
                None,
                "999",
            ],
        },
        {
            "fn": "app_plan",
            "args": [
                440,
                "Team Fortress 2",
                "",
                {
                    "200": {"name": "empty"},
                    "100": {
                        "branches": {"beta": ["9"], "public": ["1", "2"]},
                        "maxsize": "42",
                    },
                },
                "77",
            ],
        },
        {"fn": "app_plan", "args": [123, "Café 游戏", "", None, "build"]},
        {"fn": "app_plan", "args": [-1, "", "dir", {}, ""]},
        {"fn": "app_plan", "args": [5, "x", "", [1, 2], "3"]},
        {
            "fn": "app_plan",
            "args": [],
            "kwargs": {
                "appid": 77,
                "name": "Keyword",
                "installdir": "kwdir",
                "buildid": "kw",
            },
        },
    ]
    path = os.path.join(os.path.dirname(ROOT), "fakestack_inputs.jsonl")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for item in inputs:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    return inputs


if __name__ == "__main__":
    reset()
    print("inputs:", len(build_inputs()))
