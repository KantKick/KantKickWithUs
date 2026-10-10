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

    /* A UTF-16 byte-order mark, written only when the file is new. Without it
     * `type`, `Get-Content` and every text editor read this as pairs of NUL and
     * one character each -- which is what the first run of the acceptance test
     * produced. UTF-16 rather than UTF-8 because a game directory can have a
     * Japanese or Korean path in it, and mangling that would make the log lie
     * about the one thing it exists to record. */
    if (GetFileSize(out, NULL) == 0) {
        const BYTE bom[2] = {0xFF, 0xFE};
        DWORD bom_written = 0;
        WriteFile(out, bom, sizeof(bom), &bom_written, NULL);
    }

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

/* The appid beside the loader, or FALSE. `found` receives the path of the last
 * file that was opened and read, whether or not it held an app id, or the empty
 * string when none was.
 *
 * **`found` is a buffer, and it was a `const wchar_t **`.** It pointed at `path`,
 * declared inside the loop body below, and `return TRUE` took that stack frame
 * with it: the caller was handed a dangling pointer and logged whatever the dead
 * stack bytes happened to hold. On app 3768760 it held nothing, so every run
 * logged
 *
 *     SteamAppId=3768760 read from
 *
 * with the path empty -- which reads as "read from nowhere" and sent the
 * diagnosis after the appid, which was in fact correct. It is undefined
 * behaviour, so it may as easily have printed a plausible-looking wrong path as
 * an empty one, and the README's sample line shows it printing the right path.
 * That is luck, not a passing test. The path is copied into caller-owned storage
 * now, and the caller's array is what the log reads.
 *
 * **Two places, and the order matters.** `steam_appid.txt` at the game root is
 * what a depot ships and what the DLL-swap deployment reads.
 * `steam_settings/steam_appid.txt` is where *we* write it when the game ships
 * none -- and the first run of the acceptance test read only the first, logged
 * "no steam_appid.txt beside the loader", and ran the emulated client as appid 0:
 * achievements, cloud and DLC all silently inert, behind a log line nobody was
 * reading. Reading the game's own file first keeps a depot-declared appid
 * winning.
 *
 * **Parsed as bytes, not decoded.** These files are written by Python, so they
 * are ASCII or UTF-8 -- never UTF-16. The first version of this read them into a
 * wchar_t buffer as though they were UTF-16, which packed eight bytes into four
 * wide characters and set `SteamAppId` to four garbage ones. The log line came
 * out looking *right*, because the mangled bytes happened to be printable: the
 * environment variable was wrong and the log agreed with it. So: read bytes,
 * accept ASCII digits, refuse anything else.
 */
static BOOL zaku_read_appid(const wchar_t *dir, wchar_t *out, size_t cap,
                            wchar_t *found, size_t found_cap)
{
    static const wchar_t *const WHERE[] = {
        L"\\steam_appid.txt",
        L"\\steam_settings\\steam_appid.txt",
    };

    if (found != NULL && found_cap > 0)
        found[0] = L'\0';
    for (size_t w = 0; w < sizeof(WHERE) / sizeof(WHERE[0]); w++) {
        wchar_t path[ZAKU_PATH_MAX];
        BYTE raw[64];
        DWORD got = 0;

        if (lstrcpyn(path, dir, ZAKU_PATH_MAX) == NULL ||
            lstrcatW(path, WHERE[w]) == NULL)
            return FALSE;
        HANDLE f = CreateFileW(path, GENERIC_READ,
                               FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                               OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
        if (f == INVALID_HANDLE_VALUE)
            continue;
        BOOL ok = ReadFile(f, raw, (DWORD)sizeof(raw), &got, NULL);
        CloseHandle(f);
        if (!ok || got == 0)
            continue;
        if (found != NULL && found_cap > 0) {
            size_t n = lstrlenW(path);
            if (n >= found_cap)
                n = found_cap - 1;
            for (size_t k = 0; k < n; k++)
                found[k] = path[k];
            found[n] = L'\0';
        }

        size_t start = 0;
        while (start < got && (raw[start] == ' ' || raw[start] == '\t' ||
                               raw[start] == '\r' || raw[start] == '\n'))
            start++;
        size_t end = start;
        while (end < got && raw[end] >= '0' && raw[end] <= '9')
            end++;
        if (end == start)
            continue;   /* the file is there and is not an app id */

        size_t n = end - start;
        if (n >= cap)
            n = cap - 1;
        for (size_t k = 0; k < n; k++)
            out[k] = (wchar_t)raw[start + k];
        out[n] = L'\0';
        return TRUE;
    }
    return FALSE;
}

static DWORD WINAPI zaku_worker(LPVOID unused)
{
    wchar_t dir[ZAKU_PATH_MAX];
    wchar_t appid[32];
    wchar_t pid_text[12];
    wchar_t error_text[12];
    /* Caller-owned storage for the path `zaku_read_appid` found, because it used
     * to hand back a pointer to its own dead stack frame and the log printed
     * whatever was left there. See that function's comment. */
    wchar_t appid_file[ZAKU_PATH_MAX];
    appid_file[0] = L'\0';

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

    if (zaku_read_appid(dir, appid, 32, appid_file, ZAKU_PATH_MAX)) {
        SetEnvironmentVariableW(L"SteamAppId", appid);
        SetEnvironmentVariableW(L"SteamGameId", appid);
        zaku_log(dir, L"SteamAppId=", appid, L" read from ");
        zaku_log(dir, L"  ", appid_file, L"");
    } else if (appid_file[0] != L'\0') {
        zaku_log(dir, L"found ", appid_file,
                 L" but it holds no app id, so SteamAppId was not set");
    } else {
        zaku_log(dir, L"no steam_appid.txt in the game root or in "
                       L"steam_settings\\; SteamAppId not set",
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
