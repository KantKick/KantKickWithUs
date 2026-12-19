import json
import os

ROOT = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(ROOT, "..", "..", ".."))


def build_inputs():
    with open(os.path.join(REPO, "real_620_appdetails.json"), encoding="utf-8") as handle:
        real = json.load(handle)

    moved = {
        "916000": {
            "success": True,
            "data": {
                "steam_appid": 367520,
                "name": "Hollow Knight",
                "type": "",
                "is_free": False,
                "developers": ["Team Cherry"],
                "price_overview": {"is_free": False},
                "dlc": [1234],
            },
        }
    }
    fallback_payload = {
        "620": {"success": False},
        "999": {
            "success": 1,
            "data": {
                "steam_appid": "730",
                "name": "Counter-Strike 2",
                "type": "game",
                "is_free": True,
                "developers": [123, "Valve", None],
            },
        },
    }
    free_payload = {
        "500": {
            "success": "yes",
            "data": {
                "name": "Free Game",
                "type": "demo",
                "is_free": False,
                "price_overview": {"is_free": True},
                "developers": [],
            },
        }
    }
    inputs = [
        {"fn": "store_app_from", "args": [real, 620]},
        {"fn": "store_app_from", "args": [moved, 367520]},
        {"fn": "store_app_from", "args": [fallback_payload, 620]},
        {"fn": "store_app_from", "args": [free_payload, 500]},
        {"fn": "store_app_from", "args": [{"620": {"success": False}}, 620]},
        {"fn": "store_app_from", "args": [{}, 620]},
        {"fn": "store_app_from", "args": [[], 620]},
        {
            "fn": "store_app_from",
            "args": [
                {
                    "42": {
                        "success": True,
                        "data": {"steam_appid": 0, "name": "", "type": None},
                    }
                },
                42,
            ],
        },
        {
            "fn": "store_app_from",
            "args": [
                {
                    "7": {
                        "success": True,
                        "data": {
                            "steam_appid": "not-a-number",
                            "name": "Odd Id",
                            "type": "game",
                        },
                    }
                },
                7,
            ],
        },
        {"fn": "is_valid_game_candidate", "args": ["abc"]},
        {"fn": "is_valid_game_candidate", "args": [""]},
        {"fn": "is_valid_game_candidate", "args": ["  "]},
        {"fn": "is_valid_game_candidate", "args": ["12x"]},
        {"fn": "is_valid_game_candidate", "args": ["1.5"]},
        {"fn": "is_valid_game_candidate", "args": ["0x10"]},
        {"fn": "is_valid_game_candidate", "args": [None]},
        {"fn": "is_valid_game_candidate", "args": [[1]]},
        {"fn": "is_valid_game_candidate", "args": [{"appid": 620}]},
        {"fn": "app_details", "args": [620]},
        {"fn": "app_details", "args": [323180]},
        {"fn": "app_details", "args": [999999999]},
        {"fn": "dlc_ids", "args": [620]},
        {"fn": "dlc_ids", "args": [999999999]},
        {"fn": "dlc_entries", "args": [620]},
        {"fn": "is_valid_game_candidate", "args": ["620"]},
        {"fn": "is_valid_game_candidate", "args": ["323180"]},
        {"fn": "search", "args": ["Portal", 2]},
        {"fn": "search", "args": ["zzz", 1]},
        {"fn": "search", "args": ["yyy", 1]},
        {"fn": "search", "args": ["json", 1]},
        {"fn": "resolve", "args": ["620"]},
        {"fn": "resolve", "args": ["Portal 2"]},
        {"fn": "search", "args": [""]},
        {"fn": "search", "args": ["   "]},
        {"fn": "search", "args": ["\t\n", 0]},
        {"fn": "search", "args": ["", -3]},
        {"fn": "resolve", "args": [""]},
        {"fn": "resolve", "args": ["   "]},
        {"fn": "resolve", "args": ["\t\n"]},
    ]
    path = os.path.join(os.path.dirname(ROOT), "steamapi_inputs.jsonl")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for item in inputs:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    return inputs


if __name__ == "__main__":
    print("inputs:", len(build_inputs()))
