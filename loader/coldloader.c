/*
 * coldloader.c -- the loader the vendored proxy pulls into a game process.
 *
 * Built by loader/build.py into vendor/loader/{x86,x64}/coldloader.dll.
 *
 * **The file name is not ours to choose.** coldloader-proxy's source hardcodes
 *
 *     const DLLS: [&str; 1] = ["coldloader.dll"];
 *
 * and joins it against its own directory. A loader of ours called anything else
 * loads never, and fails silently: the proxy logs "Failed to load library" to
 * nothing and carries on forwarding winmm, so the game starts and behaves as
 * unpatched. Renaming either side breaks the pair with no error anywhere.
 *
 * What the proxy does with it: LoadLibrary, and nothing else. There is no init
 * export to call and no return value to check -- the proxy imports
 * GetProcAddress but no string in either binary names an entry point. So the
 * entire contract is what this DLL does on attach.
 *
 * Which is: load the emulated Steam *client* into the process. A game with no
 * steam_api.dll anywhere in its tree cannot be served by swapping one -- that is
 * the whole reason the proxy path exists -- and this is how the emulated client
 * gets in instead. It happens as a side effect of the winmm/version proxy the
 * game already imports, so it is in the process before the game's first
 * instruction and before any runtime Steam lookup can miss it.
 *
 * Three deliberate omissions, each because building it now would be building it
 * on a guess:
 *
 *   - **No registry writes.** Upstream coldloader sets two HKCU values under
 *     `Software\Valve\Steam\ActiveProcess\<pid>` and then spends a second process
 *     watching the game to put them back, because DLL_PROCESS_DETACH never fires
 *     on a hard kill. Whether those values are load-bearing at all is a
 *     measurement this repository has not taken yet, and zaku's journal restores
 *     registry state without a watchdog. If a title turns out to need them the
 *     diff is three Reg* calls and a value in the journal.
 *   - **No watchdog process.** Follows from the above: a process whose only job
 *     is undoing writes that are not being made is a process doing nothing.
 *   - **No GameOverlayRenderer.** The overlay is not how the Steamworks API gets
 *     answered, it is 1.9 MB per arch, and loading a component nothing asked for
 *     is the kind of speculative addition this repository does not make.
 *   - **No TerminateProcess on failure.** If the client will not load, the game
 *     is unpatched rather than broken, and the log says which. Killing the game
 *     turns a patch that did not apply into one that looks hostile.
 *
 * Dependencies: kernel32 only, with the CRT linked statically (/MT) so there is
 * no VC runtime to be missing on the machine the game runs on. zaku_check reads
 * the import table of the built DLL, so "nothing external" is checked rather
 * than claimed -- and advapi32 is absent from that table because the registry
 * code above is absent, not because its header was unavailable. (This machine's
 * Windows SDK genuinely has no advapi32.h, which is what made the choice
 * concrete rather than theoretical: it would have taken hand-declared Win32
 * prototypes to keep it, and hand-declared prototypes in a DLL injected into
 * somebody's game is not a trade worth making for an unmeasured feature.)
 *
 * Threading: DllMain runs under the loader lock, and LoadLibrary from inside it
 * is the documented way to deadlock a process. So DllMain starts one thread and
 * returns TRUE immediately, and the thread does the work. The race with the
 * game's own startup is the right way round -- the game's imports are already
 * bound by the time any DllMain runs, so nothing here can unbind them, and what
 * this has to beat is a runtime GetProcAddress, which happens far later.
 */

#include <windows.h>

#define ZAKU_PATH_MAX 512

/* Append `a` + `b` + `c` to steam_settings\zaku-loader.log beside the DLL.
 *
 * Under steam_settings/ because that is where the rest of the journal lives; a
 * log loose beside the DLL would be one more file `restore` has to reason about.
 * Three fixed parts rather than a printf-style format: no formatting means no
 * varargs to get wrong, and every line in here is a fixed shape.
 */
static void zaku_log(const wchar_t *dir, const wchar_t *a, const wchar_t *b,
                     const wchar_t *c)
{
    wchar_t settings[ZAKU_PATH_MAX];
    wchar_t path[ZAKU_PATH_MAX];
    wchar_t line[ZAKU_PATH_MAX * 3];

    if (lstrcpyn(settings, dir, ZAKU_PATH_MAX) == NULL ||
        lstrcatW(settings, L"\\steam_settings") == NULL)
        return;
    CreateDirectoryW(settings, NULL); /* already there is the normal case */

    if (lstrcpyn(path, settings, ZAKU_PATH_MAX) == NULL ||
        lstrcatW(path, L"\\zaku-loader.log") == NULL)
        return;

    if (lstrcpyn(line, a, ZAKU_PATH_MAX * 3) == NULL)
        return;
    if (b != NULL && lstrcatW(line, b) == NULL)
        return;
    if (c != NULL && lstrcatW(line, c) == NULL)
        return;
    if (lstrcatW(line, L"\r\n") == NULL)
        return;

    HANDLE out = CreateFileW(path, FILE_APPEND_DATA,
                             FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                             OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (out == INVALID_HANDLE_VALUE)
        return;
    DWORD written = 0;
    WriteFile(out, line, lstrlenW(line) * sizeof(wchar_t), &written, NULL);
    CloseHandle(out);
}

/* Decimal, by hand. swprintf would pull in the CRT's formatting machinery for
 * one number, and this file's whole claim is that it needs almost nothing. */
static void zaku_u32(DWORD value, wchar_t *out, size_t cap)
{
    wchar_t digits[12];
    size_t n = 0;

    if (cap == 0)
        return;
    do {
        digits[n++] = (wchar_t)(L'0' + (value % 10));
        value /= 10;
    } while (value != 0 && n < 11);
    size_t i = 0;
    while (n > 0 && i + 1 < cap)
        out[i++] = digits[--n];
    out[i] = L'\0';
}

static BOOL zaku_copy(wchar_t *out, size_t cap, const wchar_t *a,
                      const wchar_t *b)
{
    if (lstrcpyn(out, a, (int)cap) == NULL)
        return FALSE;
    if (b != NULL && lstrcatW(out, b) == NULL)
        return FALSE;
    return TRUE;
}

/* The appid beside the loader, or FALSE. `steam_appid.txt` is what the patch
 * writes, so reading it is how the loader learns the appid without being
 * configured -- there is nothing to keep in step with anything. */
static BOOL zaku_read_appid(const wchar_t *dir, wchar_t *out, size_t cap)
{
    wchar_t path[ZAKU_PATH_MAX];
    wchar_t buf[64];
    size_t chars = 0;

    if (!zaku_copy(path, ZAKU_PATH_MAX, dir, L"\\steam_appid.txt"))
        return FALSE;
    HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE)
        return FALSE;
    DWORD got = 0;
    BOOL ok = ReadFile(f, buf, (DWORD)((cap - 1) * sizeof(wchar_t)), &got, NULL);
    CloseHandle(f);
    if (!ok || got < sizeof(wchar_t))
        return FALSE;

    chars = (size_t)(got / sizeof(wchar_t));
    buf[chars] = L'\0';
    while (chars > 0) {
        wchar_t c = buf[chars - 1];
        if (c == L'\r' || c == L'\n' || c == L' ' || c == L'\t')
            buf[--chars] = L'\0';
        else
            break;
    }
    if (buf[0] == L'\0')
        return FALSE;
    return zaku_copy(out, cap, buf, NULL);
}

static DWORD WINAPI zaku_worker(LPVOID unused)
{
    wchar_t dir[ZAKU_PATH_MAX];
    wchar_t appid[32];
    wchar_t pid_text[12];
    wchar_t error_text[12];

    (void)unused;

    if (GetModuleFileNameW(NULL, dir, ZAKU_PATH_MAX) == 0)
        return 1;
    /* NULL, not the module handle: this is the *game's* path, which is the
     * directory the client and the log belong in. Using our own module handle
     * would silently use a different folder the moment anyone deployed the
     * loader into a subdirectory. */
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash == NULL)
        return 1;
    *slash = L'\0'; /* the game directory */

#ifdef _WIN64
    const wchar_t *client_name = L"steamclient64.dll";
#else
    const wchar_t *client_name = L"steamclient.dll";
#endif

    wchar_t client[ZAKU_PATH_MAX];
    if (lstrcpyn(client, dir, ZAKU_PATH_MAX) == NULL ||
        lstrcatW(client, L"\\") == NULL ||
        lstrcatW(client, client_name) == NULL) {
        zaku_log(dir, L"could not build a path from ", dir, NULL);
        return 1;
    }

    DWORD pid = GetCurrentProcessId();
    zaku_u32(pid, pid_text, 12);
    zaku_log(dir, L"coldloader.dll running as pid ", pid_text, L"");
    zaku_log(dir, L"game directory ", dir, L"");

    if (zaku_read_appid(dir, appid, 32)) {
        SetEnvironmentVariableW(L"SteamAppId", appid);
        SetEnvironmentVariableW(L"SteamGameId", appid);
        zaku_log(dir, L"SteamAppId=", appid, L"");
    } else {
        zaku_log(dir, L"no steam_appid.txt beside the loader; SteamAppId not set",
                 NULL, NULL);
    }

    HMODULE loaded = LoadLibraryW(client);
    if (loaded == NULL) {
        zaku_u32(GetLastError(), error_text, 12);
        zaku_log(dir, L"FAILED to load ", client_name, L" (error ");
        zaku_log(dir, L"", error_text,
                 L") -- the game runs unpatched rather than broken");
        return 2;
    }
    zaku_log(dir, L"loaded ", client_name, L" -- done");
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE self, DWORD reason, LPVOID reserved)
{
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(self);
        /* Under the loader lock, so: one thread, and return immediately. */
        HANDLE worker = CreateThread(NULL, 0, zaku_worker, NULL, 0, NULL);
        if (worker != NULL)
            CloseHandle(worker);
    }
    return TRUE;
}
