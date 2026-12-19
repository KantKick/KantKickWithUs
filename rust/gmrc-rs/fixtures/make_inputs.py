import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parents[1]
fixtures = HERE / "fixtures"
cache_out = fixtures / "out"
cache_dir = cache_out / ".zaku" / "depotcache"
cache_dir.mkdir(parents=True, exist_ok=True)
raw = (ROOT / "real_658621.manifest").read_bytes()
(cache_dir / "658621_2378265908064537538.manifest").write_bytes(raw)
wrong = cache_dir / "1_2.manifest"
wrong.write_bytes(raw)

out_str = str(cache_out)
wrong_out = str(fixtures / "wrong")
(Path(wrong_out) / ".zaku" / "depotcache").mkdir(parents=True, exist_ok=True)
(Path(wrong_out) / ".zaku" / "depotcache" / "1_2.manifest").write_bytes(raw)

lines = [
    {"fn": "manifest_url", "args": [1, 2, "abc"]},
    {"fn": "manifest_url", "args": [1, 2, "abc", "https://example.test"]},
    {"fn": "request_code", "args": [1, -1]},
    {"fn": "request_code", "args": [1, 2147483647]},
    {"fn": "request_code", "args": [1, 0]},
    {"fn": "request_code", "args": [1, 1]},
    {"fn": "request_code", "args": [-5]},
    {"fn": "fetch_manifest", "args": [658621, 2378265908064537538, out_str]},
    {"fn": "fetch_manifest", "args": [658621, 2378265908064537538, {"$path": out_str}]},
    {"fn": "fetch_manifest", "args": [1, 2, wrong_out]},
    {"fn": "fetch_manifest", "args": [1, 2, "C:/nonexistent-out-xyz"]},
    {"fn": "fetch_manifest", "args": [1, 2, ""]},
    {"fn": "fetch_manifest", "args": [1, 2, 123]},
    {"fn": "fetch_manifest", "args": [1, 2, []]},
    {"fn": "fetch_manifest", "args": [1, 2, out_str, -1]},
]
(HERE / "inputs.jsonl").write_text(
    "\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n", encoding="utf-8"
)
print("wrote", len(lines), "rows; out:", out_str, "wrong:", wrong_out)
