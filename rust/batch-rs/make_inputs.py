import json

prefix = "C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku/rust/batch-rs/fixtures/"
cases = []


def add(fn, *args, **kwargs):
    row = {"fn": fn, "args": list(args)}
    if kwargs:
        row["kwargs"] = kwargs
    cases.append(row)


# read_apps
for name in ["apps.txt", "apps_crlf.txt", "apps_exotic.txt", "apps_empty.txt", "apps_bytes.txt"]:
    add("read_apps", prefix + name)
add("read_apps", 123)
add("read_apps", None)

# human
for n in [0, 1, -1, -5, 999, 1000, 1023, 1024, 1025, 1152, 1536, 2047, 100000, 1024000,
          1048575, 1048576, 1048577, 1572864, 1073741823, 1073741824, 1099511627775,
          1099511627776, 1125899906842624, 9223372036854775807, -9223372036854775808]:
    add("human", n)

# bar
neg = {"$num": "NaN"}
posinf = {"$num": "Infinity"}
neginf = {"$num": "-Infinity"}
for frac, width in [
    (0.0, 18), (0.5, 18), (1.0, 18), (0.25, 18), (0.0555, 18), (0.1, 18), (0.999, 18),
    (0.9999, 18), (0.3333333333333333, 18), (0.0001, 18),
    (0.0, 0), (0.0, 1), (0.5, 1), (1.0, 1), (0.5, 2), (0.5, 5), (0.5, 19), (0.5, 80),
    (-0.0, 18), (-0.0, 5), (-0.0001, 18), (-1.0, 18), (-1.0, 5), (-1.0, 0), (-1.0, -3),
    (-1.0, 4), (-1.0, 19), (-100.0, 4), (1.0001, 18), (2.0, 10), (-2.0, 10),
    (1, 5), (0, 5),
    (neg, 18), (neg, 0), (neg, -3), (posinf, 18), (neginf, 18), (neginf, 5),
    (neginf, -5), (posinf, -5),
]:
    add("bar", frac, width)
for frac in [0.0, 0.5, 1.0, -1.0, neg]:
    add("bar", frac)


def job(**attrs):
    return {"$object": "Job", "attrs": attrs}


title = "My Title"
base = dict(id="a", index=1, title=title)

# render_table
add("render_table", [], 80)
add("render_table", [], 0)
add("render_table", [job(**base)], 80)
ladder_phases = [
    "building the plan", "scanning", "fetching the package", "resolving depot keys",
    "asking Steam for depot keys", "would download", "downloading 12 depot(s)",
    "depot 1234 (public)", "verifying", "app_update", "3 depot(s) on public", "done",
    "fixing", "checking for another patcher", "detecting what needs fixing",
    "checking the engines", "unpacking steamless.exe", "removing SteamStub by proxy",
    "re-detecting", "applying gbe_fork", "deploying the proxy", "restoring",
    "7 files for appid 620", "dry run: no zip was written", "patching", "custom phase", "",
    "unpacking ", "unpacking", "depot 1 (beta) extra", "downloading x depot(s) trailing",
]
for phase in ladder_phases:
    add("render_table", [job(**base, state="running", phase=phase, done=3, total=10)], 80)

for state, phase, done, total in [
    ("running", "depot 123 (public)", 5, 10),
    ("running", "depot 99 (public)", 10, 5),
    ("running", "depot 1 (public)", -5, 10),
    ("running", "downloading 3 depot(s)", 5, 10),
    ("running", "downloading 3 depot(s)", 5, 0),
    ("running", "downloading 3 depot(s)", 5, -10),
    ("running", "downloading 3 depot(s)", 1.5, 3.0),
    ("running", "downloading 3 depot(s)", 0, 10),
    ("running", "downloading 3 depot(s)", 10, 10),
    ("running", "depot 123 (public)", 0, 0),
    ("running", "depot 123 (public)", 1, 3),
    ("running", "depot 123 (public)", 2, 3),
]:
    add("render_table", [job(**base, state=state, phase=phase, done=done, total=total)], 80)

long_title = "A very long game title that is definitely longer than thirty-two characters"
add("render_table", [job(id="b", index=2, title=long_title, state="running", payload={"name": "😀" * 35})], 80)
add("render_table", [job(**base, state="running", payload={"name": ""})], 80)
add("render_table", [job(**base, state="running", payload={"name": None})], 80)
add("render_table", [job(**base, state="running", payload={"name": 0})], 80)
add("render_table", [job(**base, state="running", payload={"name": 123})], 80)
add("render_table", [job(**base, state="running", payload={})], 80)
add("render_table", [job(**base, state="running", payload={"name": "line1\nline2"})], 80)
add("render_table", [job(**base, state="done", result="2 depot(s), 1.00 GiB in 12s", done=5, total=10)], 80)
add("render_table", [job(**base, state="done", result="", done=5, total=10)], 80)
add("render_table", [job(**base, state="failed", error="x" * 100, done=5, total=10)], 80)
add("render_table", [job(**base, state="failed", error="", done=5, total=10)], 80)
add("render_table", [job(**base, state="cancelled", phase="depot 1 (public)", done=5, total=10)], 80)
add("render_table", [job(**base, state="abcdefghijklmno", phase="some phase")], 80)
for width in [0, -5, 120]:
    add("render_table", [job(**base, state="running", done=1, total=2, phase="depot 1 (public)")], width)
multi = [
    job(id="j1", index=1, title="Queued", state="queued", phase="waiting", payload={}),
    job(id="j2", index=2, title="Running", state="running", phase="downloading 1 depot(s)", done=1, total=4, payload={"name": "Running Game"}),
    job(id="j3", index=3, title="Done", state="done", result="finished", payload={"name": "Done Game"}),
    job(id="j4", index=4, title="Failed", state="failed", error="bad refusal", payload={"name": "Failed Game"}),
    job(id="j5", index=5, title="Stopped", state="cancelled", payload={"name": "Stopped Game"}),
    job(id="j6", index=6, title="running", state="running", phase="depot 5 (public)", done=-1, total=4, payload={"name": ""}),
]
add("render_table", multi, 80)
add("render_table", [job(**base, state="running", payload=[])], 80)
add("render_table", [job(**base, state=5)], 80)
add("render_table", [job(**base, state="failed", error=5)], 80)


# outcome_for
def outcome(j, app="620"):
    add("outcome_for", j, app)


outcome(job(**base, appid=620, state="running", phase="depot 123 (public)", done=5, total=10,
            started=0.0, finished=0.0, payload={"name": "Portal 2"}), "portal")
outcome(job(**base, appid=620, state="done", phase="done", done=1234, total=2000,
            started=100.0, finished=105.0, result="2 depot(s)", log=["l1", "l2"],
            payload={"name": "Portal 2", "dest": "C:/Games/Portal 2", "depots": [1, 2, 3]}), "portal")
outcome(job(**base, appid=0, state="failed", done=99, started=100.0, finished=0.0,
            error="refused: no license", result="",
            log=[f"line {i}" for i in range(15)],
            payload={
                "name": "Failed Game", "dest": "C:/Games/Failed", "depots": [5, 6],
                "fix_state": "failed", "fix_detail": "patched", "fix_reason": "boom",
                "detected": "steamstub", "unpacked": ["a.exe"], "emulated": ["steam_api64.dll"],
                "fixes_found": 3, "fixes_applied": ["f1", "f2"], "fixes_reason": "",
            }), "failed")
outcome(job(**base, appid=7, state="cancelled", done=1, started=0.0, finished=0.0,
            log=["one"], payload={"name": "Stopped"}), "")
outcome(job(**base, state="queued"), "q")
outcome(job(**base, state="weird", started=10, finished=25, payload={"name": "Weird"}), "w")
outcome(job(**base, state="running", started=10, finished=25), "int-seconds")
outcome(job(**base, state="running", started=100.5, finished=0), "pinned-seconds")
outcome(job(**base, state="running", started=0), "zero-start")
outcome(job(**base, state="done", started="bad"), "done-no-seconds")
outcome(job(**base, state="done", payload={}), "empty-payload")
for val in [None, False, 0, 0.0, [], [1, 2], {}, {"a": 1}, 5, 1.5, True, "text", "straße",
            "😀", "'quote'", "both ' and \"", "line\nbreak"]:
    outcome(job(**base, state="done", payload={"name": val, "dest": val, "fix_state": val,
                                               "fix_detail": val, "fix_reason": val,
                                               "detected": val, "fixes_reason": val}), "str")
for found in [0, 1, -1, 2.9, -2.9, True, False, "12", " 7 ", "+4", "-3", "1_000", "０９",
              "abc", "", 5.5, None]:
    outcome(job(**base, state="done", payload={"fixes_found": found}), "found")
for seq in [[], [1], [1, 2], "ab", None, 0, {"k": 1}, {"k": 1, "j": 2}, True, 5]:
    outcome(job(**base, state="done", payload={"depots": seq, "unpacked": seq, "emulated": seq,
                                               "fixes_applied": seq}), "seq")
for logval in [[], ["a"], "abcdefghijklmnop", ["x"] * 12, ["x"] * 13, {"$tuple": ["a", "b"] * 8}]:
    outcome(job(**base, state="failed", error="e", log=logval), "log")
outcome(job(**base, state="failed", log=None), "log-none")
outcome(job(**base, state="done", payload=None), "payload-none")
outcome(job(**base, state="done", payload="text"), "payload-str")
outcome(job(**base, state="done", payload={"fixes_found": "abc"}), "bad-int")
outcome(job(**base, state="done", payload={"fixes_found": [1]}), "bad-int2")
outcome(job(**base, state="running", started="bad"), "bad-seconds")
outcome({"$object": "Job", "attrs": {"id": "x", "index": 1, "title": "Only"}}, "minimal")
outcome({"state": "done", "payload": {}}, "dict-job")
outcome(5, "num-job")

# summarise
add("summarise", [])
add("summarise", [{"$object": "Outcome", "attrs": {"state": s}} for s in
                  ["done", "failed", "cancelled", "queued", "running"]])
add("summarise", [{"$object": "Outcome", "attrs": {"state": s}} for s in
                  ["done", "done", "weird", "", "DONE", "done", "weird"]])
add("summarise", [{"$object": "Outcome", "attrs": {}}])
add("summarise", [{"$object": "Outcome", "attrs": {"state": "done"}},
                  {"$object": "Outcome", "attrs": {"state": "done"}},
                  {"$object": "Outcome", "attrs": {"state": "queued"}}])
add("summarise", [{"$object": "Outcome", "attrs": {"state": "failed"}}])
add("summarise", [{}])
add("summarise", [None])
add("summarise", [{"$object": "Outcome", "attrs": {"state": ["x"]}}])
add("summarise", [{"$object": "Outcome", "attrs": {"state": 5}}])
add("summarise", [5])
add("summarise", [{"$object": "Job", "attrs": {"state": "done"}}])

with open("rust/batch-rs/batch_inputs.jsonl", "w", encoding="utf-8", newline="\n") as f:
    for row in cases:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
print("wrote", len(cases), "cases")
