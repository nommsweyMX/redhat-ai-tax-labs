/* Launcher for the AI Solution Showcase bundle.
 *
 * The executable is followed by a zip archive and a 16-byte trailer:
 *   8 bytes  little-endian length of the zip
 *   8 bytes  the magic "AIASA261"
 * On start it writes the zip beside the user's profile, extracts it
 * (tar.exe on Windows 10 1803 and later, PowerShell Expand-Archive as the
 * fallback; unzip on POSIX, used only for testing the same logic), deletes
 * the zip and opens index.html in Chrome, or in the default browser when
 * Chrome is not installed.
 *
 *   x86_64-w64-mingw32-gcc -O2 -s -static -o launcher.exe launcher.c
 *   gcc -O2 -o launcher-posix launcher.c          (test build)
 *
 * Usage: ai-asa-bscalio.261210.exe [--no-open] [target-folder]
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#define SEP '\\'
#else
#include <unistd.h>
#include <sys/stat.h>
#define SEP '/'
#define MAX_PATH 4096
#endif

#ifndef NAME
#define NAME "ai-asa-bscalio.261210"
#endif
static const char MAGIC[8] = {'A', 'I', 'A', 'S', 'A', '2', '6', '1'};

static void self_path(char *out, size_t n) {
#ifdef _WIN32
    GetModuleFileNameA(NULL, out, (DWORD)n);
#else
    ssize_t k = readlink("/proc/self/exe", out, n - 1);
    out[k > 0 ? k : 0] = 0;
#endif
}

static void home_dir(char *out, size_t n) {
#ifdef _WIN32
    if (!GetEnvironmentVariableA("USERPROFILE", out, (DWORD)n)) GetTempPathA((DWORD)n, out);
#else
    const char *h = getenv("HOME");
    snprintf(out, n, "%s", h ? h : "/tmp");
#endif
}

static int make_dir(const char *p) {
#ifdef _WIN32
    if (CreateDirectoryA(p, NULL)) return 0;
    return GetLastError() == ERROR_ALREADY_EXISTS ? 0 : -1;
#else
    struct stat st;
    if (stat(p, &st) == 0) return 0;
    return mkdir(p, 0755);
#endif
}

static void ps_quote(const char *in, char *out, size_t n) {
    size_t i = 0, j = 0;
    for (; in[i] && j + 2 < n; i++) {
        if (in[i] == '\'') { out[j++] = '\''; out[j++] = '\''; }
        else out[j++] = in[i];
    }
    out[j] = 0;
}

static int extract(const char *zip, const char *dir) {
    char cmd[4 * MAX_PATH];
    int rc;
#ifdef _WIN32
    snprintf(cmd, sizeof cmd, "tar.exe -xf \"%s\" -C \"%s\"", zip, dir);
    rc = system(cmd);
    if (rc != 0) {
        /* a PowerShell single-quoted literal escapes a quote by doubling it */
        char qzip[2 * MAX_PATH], qdir[2 * MAX_PATH];
        ps_quote(zip, qzip, sizeof qzip);
        ps_quote(dir, qdir, sizeof qdir);
        snprintf(cmd, sizeof cmd,
                 "powershell -NoProfile -ExecutionPolicy Bypass -Command \"Expand-Archive -LiteralPath '%s' -DestinationPath '%s' -Force\"", qzip, qdir);
        rc = system(cmd);
    }
#else
    snprintf(cmd, sizeof cmd, "unzip -o -q \"%s\" -d \"%s\"", zip, dir);
    rc = system(cmd);
#endif
    return rc;
}

static void open_index(const char *dir) {
    char index[MAX_PATH], url[MAX_PATH + 16];
    snprintf(index, sizeof index, "%s%c%s", dir, SEP, "index.html");
#ifdef _WIN32
    {
        size_t i;
        snprintf(url, sizeof url, "file:///%s", index);
        for (i = 0; url[i]; i++) if (url[i] == '\\') url[i] = '/';
        /* chrome.exe resolves through the App Paths registry key when Chrome is installed */
        HINSTANCE h = ShellExecuteA(NULL, "open", "chrome.exe", url, NULL, SW_SHOWNORMAL);
        if ((INT_PTR)h <= 32) h = ShellExecuteA(NULL, "open", index, NULL, NULL, SW_SHOWNORMAL);
        if ((INT_PTR)h <= 32) printf("Open this file in Chrome: %s\n", index);
        else printf("Opened %s\n", url);
    }
#else
    {
        char cmd[2 * MAX_PATH];
        snprintf(url, sizeof url, "file://%s", index);
        snprintf(cmd, sizeof cmd, "(google-chrome \"%s\" || chromium \"%s\" || xdg-open \"%s\") >/dev/null 2>&1 &", url, url, url);
        system(cmd);
        printf("Opened %s\n", url);
    }
#endif
}

int main(int argc, char **argv) {
    char self[MAX_PATH], home[MAX_PATH], dir[MAX_PATH], zip[MAX_PATH];
    unsigned char tr[16];
    unsigned long long len = 0, left;
    long long end, start;
    int i, no_open = 0, rc;
    const char *target = NULL;
    FILE *f, *o;
    static unsigned char buf[1 << 20];

    for (i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--no-open") == 0) no_open = 1;
        else target = argv[i];
    }
    self_path(self, sizeof self);
    f = fopen(self, "rb");
    if (!f) { printf("Cannot read %s\n", self); return 1; }
    fseek(f, 0, SEEK_END);
#ifdef _WIN32
    end = _ftelli64(f);
#else
    end = ftell(f);
#endif
    if (end < 16) { puts("No payload."); return 1; }
#ifdef _WIN32
    _fseeki64(f, end - 16, SEEK_SET);
#else
    fseek(f, end - 16, SEEK_SET);
#endif
    if (fread(tr, 1, 16, f) != 16 || memcmp(tr + 8, MAGIC, 8) != 0) { puts("No showcase payload is attached to this file."); return 1; }
    for (i = 7; i >= 0; i--) len = (len << 8) | tr[i];
    start = end - 16 - (long long)len;
    if (start < 0) { puts("Corrupt payload."); return 1; }

    if (target) snprintf(dir, sizeof dir, "%s", target);
    else { home_dir(home, sizeof home); snprintf(dir, sizeof dir, "%s%c%s", home, SEP, NAME); }
    if (make_dir(dir) != 0) { printf("Cannot create %s\n", dir); return 1; }
    snprintf(zip, sizeof zip, "%s%c%s.zip", dir, SEP, NAME);

    printf("AI Solution Showcase\nExtracting %llu bytes to %s ...\n", len, dir);
#ifdef _WIN32
    _fseeki64(f, start, SEEK_SET);
#else
    fseek(f, start, SEEK_SET);
#endif
    o = fopen(zip, "wb");
    if (!o) { printf("Cannot write %s\n", zip); return 1; }
    for (left = len; left > 0;) {
        size_t want = left > sizeof buf ? sizeof buf : (size_t)left;
        size_t got = fread(buf, 1, want, f);
        if (got == 0) break;
        fwrite(buf, 1, got, o);
        left -= got;
    }
    fclose(o);
    fclose(f);
    if (left != 0) { puts("The payload is shorter than its trailer says."); return 1; }

    rc = extract(zip, dir);
    if (rc != 0) {
        printf("Could not extract automatically. The archive is at\n  %s\nUnzip it and open index.html.\n", zip);
#ifdef _WIN32
        system("pause");
#endif
        return 1;
    }
    remove(zip);
    printf("Extracted to %s\n", dir);
    if (!no_open) open_index(dir);
    else printf("Open %s%cindex.html in Chrome.\n", dir, SEP);
#ifdef _WIN32
    Sleep(2500);
#endif
    return 0;
}
