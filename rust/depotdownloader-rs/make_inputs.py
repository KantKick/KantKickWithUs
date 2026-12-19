import json
from pathlib import Path

root = Path(__file__).resolve().parent
fix = root.joinpath("fixtures").as_posix()
cases = []
def add(fn, args, kwargs=None):
    c = {"fn": fn, "args": args}
    if kwargs is not None:
        c["kwargs"] = kwargs
    cases.append(c)

for lines in [
    [],
    ["Manifest 88787727931606958 (10/06/2026 13:55:17)"],
    ["  Manifest 123 (01/02/2026 03:04:05)  "],
    ["Already have manifest 999 for depot 3768761.", "Manifest 42 (22/11/2025 01:02:03)"],
    ["manifest 7 ()", "Manifest 8 (x)", "Manifest 9 (  padded date  )"],
    ["Manifest 00012 (d)", "Manifest 12 (new)"],
    ["Manifest 123456789012345678901234567890 (huge)"],
    ["Manifest 5 (a) trailing", "Manifest6 (b)", "Manifest 10 (c"],
    ["\tManifest\n 77 (multi\tdate)  "],
]:
    add("manifest_dates", [lines])

for lines in [
    [],
    ["Depot 1 - Downloaded 54456030224 bytes (57291721105 bytes uncompressed)"],
    ["Downloaded 10 bytes", "Total downloaded: 10 bytes"],
    ["downloaded 5 bytes", "Downloaded 00012 bytes"],
    ["NotDownloaded 5 bytes", "Downloaded 5 bytesx", "downloaded 99 bytes"],
    ["Downloaded\t77\n bytes", "Downloaded 3 bytes"],
]:
    add("transferred_bytes", [lines])

for argv in [
    [],
    ["--password", "hunter2", "-app", "620"],
    ["-pw", "secret", "-pw", "other"],
    ["--password=abc=def", "-password=xyz"],
    ["-PASSWORD=TopSecret", "-Password", "x"],
    ["--passwd", "x", "-password="],
    ["-app", "620", "--password"],
]:
    add("redact", [argv])

for path in [
    fix + "/managed.dll",
    fix + "/plain.bin",
    fix + "/late.dll",
    fix + "/odd.dll",
    fix + "/missing.dll",
    fix,
]:
    add("flags_in_binary", [{"$path": path}])

depot = lambda i, m=100, idx=0, branch="public", name="Content", oslist="windows", lang="", cbt=False: {
    "$object": "Depot", "attrs": {
        "depot_id": i, "manifest_id": m, "branch": branch, "index": idx,
        "name": name, "maxsize": 0, "oslist": oslist, "osarch": "",
        "language": lang, "encrypted": False, "language_source": "",
        "content_below_threshold": cbt,
    }
}
creds_anon = {"$object": "Credentials", "attrs": {"user": "", "password": "", "source": "anonymous", "guard_code": ""}}
creds_user = {"$object": "Credentials", "attrs": {"user": "alice", "password": "pw", "source": "test", "guard_code": ""}}
ver = lambda flags, fork=False, known=True, raw="DepotDownloader v3.4.0": {
    "$object": "Version", "attrs": {"raw": raw, "fork": fork, "known": known, "via": "--version", "flags": {"$set": flags}, "thread_flag": ""}
}
base = dict(appid=620, depots=[depot(1000, 111), depot(2000, 222, name="Lang English")], dest="C:/tmp/out", creds=creds_anon)
add("build_argv", [["dotnet", "DD.dll"]], base)
add("build_argv", [["DD.exe"]], {**base, "creds": creds_user, "branch": "beta", "language": "english", "max_threads": 8, "validate": True, "filelist": "files.txt", "app_token": "tok", "extra": ["-os", "linux", "-bogus", "-all-platforms"], "version": ver(["-validate", "-branch", "-max-downloads"])})
add("build_argv", [["DD"]], {**base, "depots": [depot(2000, 0), depot(5, 50, name="Runtime"), depot(3000, 333)], "max_threads": 4, "branch": "b", "language": "l", "validate": True, "extra": ["-cellid", "12", "-verify-all"], "manifest_files": {"$dict": [[3000, {"$path": "C:/tmp/m.manifest"}], [1000, {"$path": "C:/tmp/unused.manifest"}]]}, "keys_file": {"$path": "C:/tmp/keys.txt"}, "version": ver(["-validate", "-branch", "-maxthreads"])})
add("build_argv", [["DD"]], {**base, "depots": [], "creds": {"$object": "Credentials", "attrs": {"user": "", "password": "", "source": "anonymous", "guard_code": ""}}, "version": ver([], fork=False, known=False, raw="")})
add("build_argv", [["DD"]], {**base, "depots": [depot(4000, 444, name=""), depot(5000, 555, name="DLC"), depot(6000, 666, name="English Language", cbt=True)], "version": ver(["-branch", "-validate"], fork=True, known=False)})

p1 = {"$object": "Depot", "attrs": {"depot_id": 1000, "manifest_id": 10, "branch": "public", "index": 0, "name": "Game", "maxsize": 100, "oslist": "windows", "osarch": "", "language": "", "encrypted": False, "language_source": "", "content_below_threshold": False}}
p2 = {"$object": "Depot", "attrs": {"depot_id": 1000, "manifest_id": 20, "branch": "public", "index": 2, "name": "Game", "maxsize": 200, "oslist": "windows", "osarch": "", "language": "", "encrypted": False, "language_source": "", "content_below_threshold": False}}
pold = {"$object": "Depot", "attrs": {"depot_id": 1000, "manifest_id": 11, "branch": "public", "index": 1, "name": "Game", "maxsize": 150, "oslist": "windows", "osarch": "", "language": "", "encrypted": False, "language_source": "", "content_below_threshold": False}}
depots_plan = [
    p2, pold,
    depot(5, 55, name="Runtime"),
    depot(500, 500, name="Config"),
    depot(1010, 1110, name="English Language", lang="english"),
    depot(1020, 1120, name="Mystery"),
    depot(1030, 0, name="NoManifest"),
    depot(1040, 1140, name="", oslist=""),
    depot(1050, 1150, branch="beta", name="BetaGame"),
    depot(1060, 1160, name="Old", cbt=True),
]
add("build_plan", [620, depots_plan, "C:/tmp/out"])
add("build_plan", [620, depots_plan, "C:/tmp/out", "public", True, True, None, None])
add("build_plan", [620, depots_plan, "C:/tmp/out", "public", False, True, [1000, 1010, 1020], [1030]])
add("build_plan", [620, depots_plan, "C:/tmp/out", "beta", True, False, None, []])
add("build_plan", [620, [], "C:/tmp/out", "", True, True, [], None])

def result(code, all_lines, refused=""):
    return {"$object": "DepotResult", "attrs": {"appid": 620, "ok": code == 0, "code": code, "cancelled": False, "stuck": False, "depots": [], "manifests": {}, "bytes_on_disk": 0, "transferred": 0, "seconds": 0.0, "refused": refused, "tail": "", "all_lines": all_lines, "argv": [], "log_path": ""}}
add("refused_a_credential", [result(0, ["No manifest request code was returned"])])
add("refused_a_credential", [result(3, ["No manifest request code was returned"])])
add("refused_a_credential", [result(3, ["Using anonymous account", "No manifest request code was returned"])])
add("refused_a_credential", [result(3, ["Unable to download manifest 123", "Access token was rejected"])])
add("refused_a_credential", [result(3, ["No valid depot key"])])
add("refused_a_credential", [result(3, ["Encountered error downloading manifest"])])
add("refused_a_credential", [{"$object": "DepotResult", "attrs": {"code": 1, "all_lines": ["Encountered manifest problem", "Insufficient privileges to get access token"]}}])
add("refused_a_credential", [result(3, [])])

for flags in [
    [],
    ["-os", "linux", "-validate", "-bogus", "value", "-app", "-cellid", "5"],
    ["-OS", "windows", "-Max-Downloads", "4", "-maxthreads", "8"],
    ["value", "-unknown", "other", "--version", "--help", "-debug", "x"],
    ["-qr", "-branch", "beta", "-branchpassword", "pw", "-verify-all"],
]:
    add("filtered_flags", [flags])

with open(root / "depot_inputs.jsonl", "w", encoding="utf-8") as f:
    for c in cases:
        f.write(json.dumps(c) + "\n")
print("wrote", len(cases))
