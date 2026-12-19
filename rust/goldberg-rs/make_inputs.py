import json
import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(ROOT, "fixtures")
REPO = os.path.dirname(os.path.dirname(ROOT))
VENDOR = os.path.join(REPO, "vendor", "gbe_fork")


def write(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if isinstance(data, str):
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)
    else:
        with open(path, "wb") as handle:
            handle.write(data)


def fresh(name):
    path = os.path.join(FIX, name)
    if os.path.isdir(path):
        shutil.rmtree(path)
    elif os.path.exists(path):
        os.remove(path)
    os.makedirs(path, exist_ok=True)
    return path


def P(name):
    return {"$path": os.path.join(FIX, name)}


def S(name):
    return os.path.join(FIX, name)


def J(name, data):
    write(os.path.join(FIX, name), json.dumps(data, indent=2, ensure_ascii=False) + "\n")


rows = []


def add(fn, args, kwargs=None):
    row = {"fn": fn, "args": args}
    if kwargs:
        row["kwargs"] = kwargs
    rows.append(row)


if os.path.isdir(FIX):
    shutil.rmtree(FIX)
os.makedirs(FIX, exist_ok=True)

# ---- read_journal / app_config / dlc_lines ----
j = fresh("jr_ok")
J("jr_ok/.zaku-fix.json", {"tool": "zaku", "tool_version": "0.1.0", "created": ["a.dll"]})
fresh("jr_legacy")
J("jr_legacy/steam_settings/.zaku-journal.json", {"tool": "zaku", "replaced": ["x.dll"]})
fresh("jr_corrupt")
write(os.path.join(FIX, "jr_corrupt", ".zaku-fix.json"), "{not json")
fresh("jr_list")
J("jr_list/.zaku-fix.json", ["not", "a", "dict"])
fresh("jr_empty")
write(os.path.join(FIX, "jr_empty", ".zaku-fix.json"), "{}")

for name in ("jr_ok", "jr_legacy", "jr_corrupt", "jr_list", "jr_empty", "absent"):
    add("read_journal", [P(name)])
    add("read_journal", [S(name)])
add("read_journal", [None])
add("read_journal", [5])
add("read_journal", [[]])

add("app_config", [])
add("app_config", [[]])
add("app_config", [[["100", "DLC One"], ["200", "DLC Two"]]])
add("app_config", [[{"$tuple": [123, "Name With Spaces"]}, {"$tuple": [456, "Unicode \u00e9"]}]])
add("app_config", [[["0", "Zero"], ["-5", "Neg"], ["abc", "Bad"], [12, "Int id"]]])
add("app_config", [], {"version": "1.2.3"})
add("app_config", [[], {"version": "(none)"}])
add("app_config", [], {"version": ""})

for dlcs in ([], (), [["1", "A"]], [[1, "A"]], [["1", ""]], [[1, None]], [[1, 0]],
             [[True, "B"]], [[" 7 ", "Padded"]], [["1", "A\nB"]], [["1", "A=B"]],
             ["12", "Name"], {"$tuple": [9, "Tuple"]}, [[9]], [[9, "X", "extra"]],
             [["1_0", "Underscore"]], [["+5", "Plus"]], [["1", "\u00e9\u00e9"]],
             [[None, "NoId"]], [[[], "ListId"]]):
    add("dlc_lines", [dlcs])
add("dlc_lines", [None])
add("dlc_lines", [5])

# ---- scan_interfaces / interfaces_for ----
d = fresh("dlls")
write(os.path.join(d, "basic.dll"),
      b"junk SteamUser018 more SteamUtils007 STEAMAPPS_INTERFACE_VERSION001 end STEAMCONTROLLER_INTERFACE_VERSION")
write(os.path.join(d, "prefixes.dll"),
      b"SteamMatchMakingServers002 SteamMatchMaking009 SteamClient017 STEAMHTMLSURFACE_INTERFACE_VERSION_003 "
      b"STEAMINVENTORY_INTERFACE_V001 STEAMVIDEO_INTERFACE_V001 STEAMREMOTEPLAY_INTERFACE_VERSION001")
write(os.path.join(d, "controller.dll"), b"xSTEAMCONTROLLER_INTERFACE_VERSIONy")
write(os.path.join(d, "dup.dll"), b"SteamUser018SteamUser019SteamUser018SteamClient017")
write(os.path.join(d, "nonascii.dll"), b"\xff\xfeSteamUser018\x00SteamUtils007\x80")
write(os.path.join(d, "empty.dll"), b"")
write(os.path.join(d, "plain.dll"), b"MZ this is not a pe")
os.makedirs(os.path.join(d, "adir"), exist_ok=True)
vendor_dll = os.path.join(VENDOR, "steam_api.dll")

for name in ("basic.dll", "prefixes.dll", "controller.dll", "dup.dll", "nonascii.dll",
             "empty.dll", "plain.dll", "adir", "missing.dll"):
    add("scan_interfaces", [P("dlls/" + name)])
    add("scan_interfaces", [S("dlls/" + name)])
add("scan_interfaces", [{"$path": vendor_dll}])
add("scan_interfaces", [None])
add("scan_interfaces", [5])

for name in ("basic.dll", "empty.dll", "plain.dll", "missing.dll", "adir"):
    add("interfaces_for", [P("dlls/" + name)])
    add("interfaces_for", [P("dlls/" + name)], {"force": True})
    add("interfaces_for", [P("dlls/" + name)], {"force": False})
    add("interfaces_for", [S("dlls/" + name)], {"force": True})
add("interfaces_for", [{"$path": vendor_dll}])
add("interfaces_for", [{"$path": vendor_dll}], {"force": True})
add("interfaces_for", [None])
add("interfaces_for", [5])

# ---- api_dlls ----
g = fresh("api_g1")
write(os.path.join(g, "game.exe"), b"MZ")
write(os.path.join(g, "steam_api.dll"), b"fake root")
write(os.path.join(g, "sub", "steam_api64.dll"), b"fake sub")
write(os.path.join(g, "sub", "game.exe"), b"MZ")
write(os.path.join(g, "sub", "nested", "game.exe"), b"MZ")
write(os.path.join(g, "sub", "nested", "steam_api.dll"), b"fake nested")
write(os.path.join(g, "steam_settings", "steam_api.dll"), b"fake settings")
write(os.path.join(g, "STEAM_API64.DLL"), b"fake upper")
write(os.path.join(g, "steam_api.dll.zaku.bak"), b"bak")
write(os.path.join(g, "readme.txt"), "text")
write(os.path.join(g, "sub", "notdll.dll"), b"other")

fresh("api_g2")
write(os.path.join(FIX, "api_g2", "sub", "game.exe"), b"MZ")
write(os.path.join(FIX, "api_g2", "sub", "steam_api.dll"), b"fake")
write(os.path.join(FIX, "api_g2", "steam_api.dll"), b"root dll, no exe at root")

fresh("api_g3")
write(os.path.join(FIX, "api_g3", "steam_api.dll"), b"only dll")
write(os.path.join(FIX, "api_g3", "steam_api64.dll"), b"only dll64")

fresh("api_g4")
write(os.path.join(FIX, "api_g4", "game.exe"), b"MZ")
write(os.path.join(FIX, "api_g4", "a", "steam_api.dll"), b"a")
write(os.path.join(FIX, "api_g4", "b", "steam_api.dll"), b"b")
write(os.path.join(FIX, "api_g4", "b", "steam_api64.dll"), b"b64")
write(os.path.join(FIX, "api_g4", "Game.exe"), b"MZ")

fresh("api_empty")
write(os.path.join(FIX, "api_file.txt"), "file")

for name in ("api_g1", "api_g2", "api_g3", "api_g4", "api_empty", "api_missing"):
    add("api_dlls", [P(name)])
    add("api_dlls", [S(name)])
add("api_dlls", [P("api_file.txt")])
add("api_dlls", [P("api_g1/sub/steam_api64.dll")])
add("api_dlls", [None])
add("api_dlls", [5])

# ---- appid_of / infer_appid ----
for name, text in (("a_valid", "12345\n"), ("a_space", " 42 \n"), ("a_zero", "0"),
                   ("a_neg", "-5"), ("a_bad", "abc"), ("a_empty", ""),
                   ("a_bom", "\ufeff123"), ("a_plus", "+7"), ("a_underscore", "1_000")):
    fresh(name)
    write(os.path.join(FIX, name, "steam_appid.txt"), text)
fresh("a_dir")
os.makedirs(os.path.join(FIX, "a_dir", "steam_appid.txt"), exist_ok=True)
write(os.path.join(FIX, "a_file.txt"), "x")
for name in ("a_valid", "a_space", "a_zero", "a_neg", "a_bad", "a_empty", "a_bom",
             "a_plus", "a_underscore", "a_dir", "a_missing"):
    add("appid_of", [P(name)])
    add("appid_of", [S(name)])
add("appid_of", [P("a_file.txt")])
add("appid_of", [None])
add("appid_of", [5])

# infer_appid
fresh("inf_all")
write(os.path.join(FIX, "inf_all", "steam_appid.txt"), "111")
write(os.path.join(FIX, "inf_all", "steam_settings", "steam_appid.txt"), "222")
write(os.path.join(FIX, "inf_all", "steam_settings", "appinfo.vdf"), '"appid"  "333"\n')
write(os.path.join(FIX, "inf_all", "steam_settings", "configs.app.ini"), "  appid = 444\n")
J("inf_all/.zaku/build.json", {"appid": 555, "depots": []})

fresh("inf_settings")
write(os.path.join(FIX, "inf_settings", "steam_settings", "appid.vdf"), "x")
write(os.path.join(FIX, "inf_settings", "steam_settings", "steam_appid.txt"), "222")
write(os.path.join(FIX, "inf_settings", "steam_settings", "appinfo.vdf"), '"appid" "333"\n')
write(os.path.join(FIX, "inf_settings", "steam_settings", "configs.app.ini"), "appid=444\n")

fresh("inf_appinfo")
write(os.path.join(FIX, "inf_appinfo", "steam_settings", "appinfo.vdf"), '"appid" "333"\n')

fresh("inf_appcache")
write(os.path.join(FIX, "inf_appcache", "steam_settings", "appcache", "appinfo.vdf"),
      '"appid" "334"\n')

fresh("inf_ini")
write(os.path.join(FIX, "inf_ini", "steam_settings", "configs.app.ini"), "other=1\nappid = 444\n")

fresh("inf_build")
J("inf_build/.zaku/build.json", {"appid": 777, "depots": []})

fresh("inf_build_text")
write(os.path.join(FIX, "inf_build_text", "Zakuinfo.txt"),
      "MyGame -- fetched by zakuro-cli 0.1.0\napp id: 778\n")

fresh("inf_bad_build")
write(os.path.join(FIX, "inf_bad_build", ".zaku", "build.json"), "{bad")

fresh("inf_emoji")
write(os.path.join(FIX, "inf_emoji", "steam_appid.txt"), "999")
write(os.path.join(FIX, "inf_emoji", "steam_settings", "steam_appid.txt"), "notanumber")

# manifests
mroot = fresh("lib1/steamapps/common/MyGame")
write(os.path.join(FIX, "lib1", "steamapps", "appmanifest_888.acf"),
      '"AppState"\n{\n\t"appid"\t\t"888"\n\t"installdir"\t\t"MyGame"\n}\n')
for x in ("inf_all", "inf_settings", "inf_appinfo", "inf_appcache", "inf_ini",
          "inf_build", "inf_build_text", "inf_bad_build", "inf_emoji"):
    add("infer_appid", [P(x)])
    add("infer_appid", [S(x)])
add("infer_appid", [P("lib1/steamapps/common/MyGame")])
add("infer_appid", [S("lib1/steamapps/common/MyGame")])

fresh("lib2/steamapps/common/OtherGame")
write(os.path.join(FIX, "lib2", "steamapps", "appmanifest_999.acf"),
      '"AppState"\n{\n\t"appid"\t\t"999"\n\t"installdir"\t\t"SomethingElse"\n}\n')
add("infer_appid", [P("lib2/steamapps/common/OtherGame")])

fresh("lib3/steamapps/common/MyGame")
write(os.path.join(FIX, "lib3", "steamapps", "appmanifest_101.acf"),
      '"AppState"\n{\n\t"appid"\t\t"101"\n\t"installdir"\t\t"MyGame"\n}\n')
write(os.path.join(FIX, "lib3", "steamapps", "appmanifest_102.acf"),
      '"AppState"\n{\n\t"appid"\t\t"102"\n\t"installdir"\t\t"MyGame"\n}\n')
write(os.path.join(FIX, "lib3", "steamapps", "appmanifest_103.acf"),
      '"AppState"\n{\n\t"appid"\t\t"103"\n\t"installdir"\t\t"Third"\n}\n')
add("infer_appid", [P("lib3/steamapps/common/MyGame")])

fresh("lib4/steamapps/common/MyGame")
write(os.path.join(FIX, "lib4", "steamapps", "appmanifest_104.acf"), "not an acf")
write(os.path.join(FIX, "lib4", "steamapps", "appmanifest_105.acf"),
      '"AppState"\n{\n\t"appid"\t\t"105"\n\t"installdir"\t\t"Different"\n}\n')
add("infer_appid", [P("lib4/steamapps/common/MyGame")])

fresh("inf_manifest_self")
write(os.path.join(FIX, "inf_manifest_self", "steam_appid.txt"), "12")
add("infer_appid", [P("inf_manifest_self")])
add("infer_appid", [P("absent")])
add("infer_appid", [P("a_file.txt")])
add("infer_appid", [None])
add("infer_appid", [5])

# ---- verify fixtures ----
def journal(game, data):
    J(os.path.join(game, ".zaku-fix.json"), data)


# clean root-level replacement
v = fresh("ver_clean")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ old")
write(os.path.join(v, "steam_settings", "steam_appid.txt"), "123\n")
write(os.path.join(v, "steam_settings", "steam_interfaces.txt"), "SteamUser018\n")
write(os.path.join(v, "steam_appid.txt"), "123\n")
journal(v, {"tool": "zaku", "tool_version": "0.1.0", "gbe_dir": "x",
            "created": ["steam_settings/steam_appid.txt", "steam_settings/steam_interfaces.txt"],
            "replaced": ["steam_api.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"}]})

# no settings beside replacement
v = fresh("ver_nosettings")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ old")
journal(v, {"tool": "zaku", "replaced": ["steam_api.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"}]})

# missing appid in settings, root declares appid
v = fresh("ver_missing_appid")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ old")
write(os.path.join(v, "steam_appid.txt"), "321\n")
os.makedirs(os.path.join(v, "steam_settings"), exist_ok=True)
journal(v, {"tool": "zaku", "replaced": ["steam_api.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"}]})

# missing appid in settings, no declared appid
v = fresh("ver_missing_appid_nodecl")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ old")
os.makedirs(os.path.join(v, "steam_settings"), exist_ok=True)
journal(v, {"tool": "zaku", "replaced": ["steam_api.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"}]})

# empty appid in settings
v = fresh("ver_empty_appid")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ old")
write(os.path.join(v, "steam_appid.txt"), "555\n")
write(os.path.join(v, "steam_settings", "steam_appid.txt"), "  \n")
journal(v, {"tool": "zaku", "replaced": ["steam_api.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"}]})

# empty interfaces file
v = fresh("ver_empty_interfaces")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ old")
write(os.path.join(v, "steam_appid.txt"), "555\n")
write(os.path.join(v, "steam_settings", "steam_appid.txt"), "555\n")
write(os.path.join(v, "steam_settings", "steam_interfaces.txt"), "  \n\n")
journal(v, {"tool": "zaku", "replaced": ["steam_api.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"}]})

# missing interfaces file, old backup containing interfaces
v = fresh("ver_missing_interfaces_old")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ SteamUser018 SteamUtils007")
write(os.path.join(v, "steam_appid.txt"), "555\n")
write(os.path.join(v, "steam_settings", "steam_appid.txt"), "555\n")
journal(v, {"tool": "zaku", "replaced": ["steam_api.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"}]})

# missing interfaces file, backup names no interfaces
v = fresh("ver_missing_interfaces_none")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ no names")
write(os.path.join(v, "steam_appid.txt"), "555\n")
write(os.path.join(v, "steam_settings", "steam_appid.txt"), "555\n")
journal(v, {"tool": "zaku", "replaced": ["steam_api.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"}]})

# EMU_MISSING_INTERFACE with detail
v = fresh("ver_emu_missing")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ old")
write(os.path.join(v, "steam_settings", "steam_appid.txt"), "555\n")
write(os.path.join(v, "steam_settings", "steam_interfaces.txt"), "SteamUser018\n")
write(os.path.join(v, "EMU_MISSING_INTERFACE.txt"), "SteamRemoteStorage012 could not bind\n")
journal(v, {"tool": "zaku", "replaced": ["steam_api.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"}]})

# EMU_MISSING_INTERFACE empty
v = fresh("ver_emu_missing_empty")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ old")
write(os.path.join(v, "steam_settings", "steam_appid.txt"), "555\n")
write(os.path.join(v, "steam_settings", "steam_interfaces.txt"), "SteamUser018\n")
write(os.path.join(v, "EMU_MISSING_INTERFACE.txt"), "\n  \n")
journal(v, {"tool": "zaku", "replaced": ["steam_api.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"}]})

# subdirectory replacement clean
v = fresh("ver_sub")
write(os.path.join(v, "game.exe"), b"MZ")
write(os.path.join(v, "sub", "steam_api.dll"), b"new")
write(os.path.join(v, "sub", "steam_api.dll.zaku.bak"), b"MZ old")
write(os.path.join(v, "sub", "steam_settings", "steam_appid.txt"), "777\n")
write(os.path.join(v, "sub", "steam_settings", "steam_interfaces.txt"), "SteamUser018\n")
journal(v, {"tool": "zaku", "replaced": ["sub/steam_api.dll"],
            "backups": [{"name": "sub/steam_api.dll", "backup": "sub/steam_api.dll.zaku.bak"}]})

# subdirectory replacement missing settings (root has settings)
v = fresh("ver_sub_missing")
write(os.path.join(v, "game.exe"), b"MZ")
write(os.path.join(v, "sub", "steam_api.dll"), b"new")
write(os.path.join(v, "sub", "steam_api.dll.zaku.bak"), b"MZ old")
write(os.path.join(v, "steam_settings", "steam_appid.txt"), "777\n")
write(os.path.join(v, "steam_settings", "steam_interfaces.txt"), "SteamUser018\n")
journal(v, {"tool": "zaku", "replaced": ["sub/steam_api.dll"],
            "backups": [{"name": "sub/steam_api.dll", "backup": "sub/steam_api.dll.zaku.bak"}]})

# two replacements one missing settings and emu missing
v = fresh("ver_two")
write(os.path.join(v, "steam_api.dll"), b"new")
write(os.path.join(v, "steam_api.dll.zaku.bak"), b"MZ old")
write(os.path.join(v, "sub", "steam_api64.dll"), b"new")
write(os.path.join(v, "sub", "steam_api64.dll.zaku.bak"), b"MZ old")
write(os.path.join(v, "steam_settings", "steam_appid.txt"), "1\n")
write(os.path.join(v, "steam_settings", "steam_interfaces.txt"), "SteamUser018\n")
write(os.path.join(v, "sub", "EMU_MISSING_INTERFACE.txt"), "detail here\n")
journal(v, {"tool": "zaku", "replaced": ["steam_api.dll", "sub/steam_api64.dll"],
            "backups": [{"name": "steam_api.dll", "backup": "steam_api.dll.zaku.bak"},
                        {"name": "sub/steam_api64.dll", "backup": "sub/steam_api64.dll.zaku.bak"}]})

# gbe_dir only, no replacements
v = fresh("ver_gbe_only")
journal(v, {"tool": "zaku", "gbe_dir": "C:/x/gbe"})
fresh("ver_empty")
fresh("ver_norecord")
write(os.path.join(FIX, "ver_norecord", "steam_api.dll"), b"x")
write(os.path.join(FIX, "ver_file.txt"), "x")

for name in ("ver_clean", "ver_nosettings", "ver_missing_appid",
             "ver_missing_appid_nodecl", "ver_empty_appid", "ver_empty_interfaces",
             "ver_missing_interfaces_old", "ver_missing_interfaces_none",
             "ver_emu_missing", "ver_emu_missing_empty", "ver_sub", "ver_sub_missing",
             "ver_two", "ver_gbe_only", "ver_empty", "ver_norecord", "ver_missing"):
    add("verify", [P(name)])
    add("verify", [S(name)])
add("verify", [P("ver_file.txt")])
add("verify", [None])
add("verify", [5])

# ---- apply fixtures (last: these mutate) ----
gbe = fresh("gbe")
for dll in ("steam_api.dll", "steam_api64.dll"):
    shutil.copyfile(os.path.join(VENDOR, dll), os.path.join(gbe, dll))
write(os.path.join(gbe, "steam_settings", "configs.main.ini"), "; main\n")
write(os.path.join(gbe, "steam_settings", "configs.app.ini"), "[app::dlcs]\n1234=DLCNAME\n")
write(os.path.join(gbe, "steam_settings", "steam_appid.txt"), "1337\n")
for asset in ("controller", "sounds", "fonts"):
    os.makedirs(os.path.join(gbe, "steam_settings", asset), exist_ok=True)
    write(os.path.join(gbe, "steam_settings", asset, "marker.txt"), asset)

gbe_no_api = fresh("gbe_no_api")
shutil.copyfile(os.path.join(VENDOR, "steam_api.dll"), os.path.join(gbe_no_api, "steam_api.dll"))
os.makedirs(os.path.join(gbe_no_api, "steam_settings"), exist_ok=True)
gbe_no_api64 = fresh("gbe_no_api64")
shutil.copyfile(os.path.join(VENDOR, "steam_api.dll"), os.path.join(gbe_no_api64, "steam_api.dll"))
os.makedirs(os.path.join(gbe_no_api64, "steam_settings"), exist_ok=True)
gbe_no_settings = fresh("gbe_no_settings")
shutil.copyfile(os.path.join(VENDOR, "steam_api.dll"), os.path.join(gbe_no_settings, "steam_api.dll"))
shutil.copyfile(os.path.join(VENDOR, "steam_api64.dll"), os.path.join(gbe_no_settings, "steam_api64.dll"))
gbe_empty = fresh("gbe_empty")

# game 1: one fake root DLL
a1 = fresh("app1")
write(os.path.join(a1, "game.exe"), b"MZ")
write(os.path.join(a1, "steam_api.dll"), b"MZ fake old dll")
# game 2: two DLLs, root + sub
a2 = fresh("app2")
write(os.path.join(a2, "game.exe"), b"MZ")
write(os.path.join(a2, "steam_api.dll"), b"MZ fake root")
write(os.path.join(a2, "sub", "game.exe"), b"MZ")
write(os.path.join(a2, "sub", "steam_api64.dll"), b"MZ fake sub")
# game 3: declares appid different from supplied
a3 = fresh("app3")
write(os.path.join(a3, "game.exe"), b"MZ")
write(os.path.join(a3, "steam_api.dll"), b"MZ fake")
write(os.path.join(a3, "steam_appid.txt"), "100\n")
# game 4: existing settings + configs.main.ini, supplied appid
a4 = fresh("app4")
write(os.path.join(a4, "game.exe"), b"MZ")
write(os.path.join(a4, "steam_api.dll"), b"MZ fake")
write(os.path.join(a4, "steam_settings", "configs.main.ini"), "; existing\n")
write(os.path.join(a4, "steam_settings", "steam_appid.txt"), "55\n")
# game 5: backup already present, existing interfaces
a5 = fresh("app5")
write(os.path.join(a5, "game.exe"), b"MZ")
write(os.path.join(a5, "steam_api.dll"), b"MZ replaced before")
write(os.path.join(a5, "steam_api.dll.zaku.bak"), b"MZ SteamUser018 old")
write(os.path.join(a5, "steam_settings", "steam_appid.txt"), "42\n")
write(os.path.join(a5, "steam_settings", "steam_interfaces.txt"), "OldInterface001\n")
# game 6: no DLL at all
a6 = fresh("app6")
write(os.path.join(a6, "game.exe"), b"MZ")
# game 7: backup old with interfaces and force_interfaces
a7 = fresh("app7")
write(os.path.join(a7, "game.exe"), b"MZ")
write(os.path.join(a7, "steam_api.dll"), b"MZ new")
write(os.path.join(a7, "steam_api.dll.zaku.bak"), b"MZ SteamUser018 old")
write(os.path.join(a7, "steam_settings", "steam_appid.txt"), "9\n")

for name in ("app1", "app2", "app3", "app4", "app5", "app6", "app7"):
    add("apply", [P(name)], {"gbe": P("gbe")})
add("apply", [P("app1")], {"gbe": P("gbe"), "appid": 123})
add("apply", [P("app2")], {"gbe": P("gbe"), "appid": 123, "dlcs": [[100, "DLC One"], {"$tuple": [200, "DLC Two"]}]})
add("apply", [P("app3")], {"gbe": P("gbe"), "appid": 200})
add("apply", [P("app4")], {"gbe": P("gbe"), "appid": 777, "dlcs": []})
add("apply", [P("app5")], {"gbe": P("gbe"), "force_interfaces": True})
add("apply", [P("app7")], {"gbe": P("gbe"), "force_interfaces": True})
add("apply", [P("app7")], {"gbe": P("gbe")})
add("apply", [P("app1")], {"gbe": P("gbe"), "force_interfaces": True})
add("apply", [P("app6")], {"gbe": P("gbe")})
add("apply", [S("app6")], {"gbe": S("gbe")})
add("apply", [P("app1")], {"gbe": P("gbe_no_settings")})
add("apply", [P("app1")], {"gbe": P("gbe_empty")})
add("apply", [P("app1")], {"gbe": P("gbe_no_api")})
add("apply", [P("app1")], {"gbe": P("gbe_no_api64")})
add("apply", [P("app_missing")], {"gbe": P("gbe")})
add("apply", [P("ver_file.txt")], {"gbe": P("gbe")})
add("apply", [None], {"gbe": P("gbe")})
add("apply", [5], {"gbe": P("gbe")})
add("apply", [P("app6")], {"gbe": P("gbe"), "appid": 0, "dlcs": []})
add("apply", [P("app6"), ], {"gbe": None})
add("apply", [P("app6")], {"force_interfaces": True})
add("apply", [], {"gbe": P("gbe")})
add("apply", ["."], {"gbe": P("gbe")})

# ---- apply_proxy ----
lroot = os.path.join(VENDOR, "loader")
os.makedirs(os.path.join(FIX, "proxy_empty"), exist_ok=True)
os.makedirs(os.path.join(FIX, "proxy_exe", "sub"), exist_ok=True)
write(os.path.join(FIX, "proxy_exe", "game.exe"), b"MZ fake exe")
write(os.path.join(FIX, "proxy_exe", "sub", "other.exe"), b"MZ fake exe")
write(os.path.join(FIX, "proxy_exe", "steam_api.dll"), b"fake dll")
write(os.path.join(FIX, "proxy_file.txt"), "x")

for name in ("proxy_empty", "proxy_exe", "absent", "proxy_file.txt"):
    add("apply_proxy", [P(name)])
    add("apply_proxy", [S(name)])
add("apply_proxy", [P("proxy_exe")], {"proxy": P("proxy_empty"), "loader": {"$path": lroot}, "gbe": P("gbe")})
add("apply_proxy", [P("proxy_exe")], {"proxy": {"$path": os.path.join(VENDOR, "coldloader_proxy")},
                                      "loader": {"$path": lroot}, "gbe": P("gbe")})
add("apply_proxy", [P("proxy_exe")], {"proxy": P("proxy_empty")})
add("apply_proxy", [P("proxy_exe")], {"loader": P("proxy_empty")})
add("apply_proxy", [P("proxy_exe")], {"gbe": P("gbe_empty")})
add("apply_proxy", [P("proxy_exe")], {"gbe": P("gbe_no_settings")})
add("apply_proxy", [P("proxy_exe")], {"proxy": None, "loader": None, "gbe": None})
add("apply_proxy", [], {})
add("apply_proxy", [None], {})
add("apply_proxy", [5], {})
add("apply_proxy", [P("proxy_file.txt")], {})
add("apply_proxy", ["./"], {})

out = os.path.join(ROOT, "goldberg_inputs.jsonl")
with open(out, "w", encoding="utf-8", newline="\n") as handle:
    for row in rows:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
print("wrote", len(rows), "inputs ->", out)
