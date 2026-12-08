/* Launcher for the AI Solution Showcase bundle.
 *
 * The executable is followed by a zip archive and a 16-byte trailer:
 *   8 bytes  little-endian length of the zip
 *   8 bytes  the magic "AIASA261"
 * On start it unpacks the archive itself (zlib inflate; no cmd.exe, tar or
 * PowerShell is run, so a policy that blocks those cannot stop it) into a
 * folder in the user's profile and opens index.html in Chrome, or in the
 * default browser when Chrome is not installed. Every step is written to
 * <folder>.log beside that folder. On Windows the program has no console
 * window: a failure is reported in a message box that stays until it is
 * dismissed, and when it is started from a Command Prompt or PowerShell the
 * same lines are printed there as well.
 *
 *   x86_64-w64-mingw32-gcc -O2 -s -static -mwindows -o launcher.exe launcher.c -lz
 *   gcc -O2 -o launcher-posix launcher.c -lz          (test build)
 *
 * Usage: ai-asa-bscalio.261210.exe [--no-open] [--quiet] [target-folder]
 *   --no-open   unpack only
 *   --quiet     no message box on failure (the log is still written)
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <errno.h>
#include <zlib.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#define SEP '\\'
#define FSEEK64(f, o) _fseeki64((f), (o), SEEK_SET)
#define FTELL64(f) _ftelli64(f)
#else
#include <unistd.h>
#include <sys/stat.h>
#define SEP '/'
#define MAX_PATH 4096
#define FSEEK64(f, o) fseeko((f), (o), SEEK_SET)
#define FTELL64(f) ftello(f)
#endif

#ifndef NAME
#define NAME "ai-asa-bscalio.261210"
#endif
#define TITLE "AI Solution Showcase"
static const char MAGIC[8] = {'A', 'I', 'A', 'S', 'A', '2', '6', '1'};

static FILE *LOG;
static char LOGPATH[2 * MAX_PATH];
static int quiet, have_console;
static unsigned char inbuf[1 << 20], outbuf[1 << 20];

/* ---- messages ----------------------------------------------------------- */

static void say(const char *fmt, ...) {
    va_list ap;
    if (have_console) { va_start(ap, fmt); vprintf(fmt, ap); va_end(ap); putchar('\n'); fflush(stdout); }
    if (LOG) { va_start(ap, fmt); vfprintf(LOG, fmt, ap); va_end(ap); fputc('\n', LOG); fflush(LOG); }
}

static const char *oserr(void) {
    static char buf[256];
#ifdef _WIN32
    DWORD e = GetLastError();
    if (e == 0) e = (DWORD)errno;
    snprintf(buf, sizeof buf, "error %lu: %s", (unsigned long)e, strerror(errno));
#else
    snprintf(buf, sizeof buf, "%s", strerror(errno));
#endif
    return buf;
}

static int finish(int ok, const char *fmt, ...) {
    char msg[2048];
    va_list ap;
    va_start(ap, fmt); vsnprintf(msg, sizeof msg, fmt, ap); va_end(ap);
    say("%s", msg);
    if (LOG) { fprintf(LOG, "exit %d\n", ok ? 0 : 1); fclose(LOG); LOG = NULL; }
#ifdef _WIN32
    if (!ok && !quiet) {
        char box[3072];
        snprintf(box, sizeof box, "%s\n\nThe log is at\n%s", msg, LOGPATH[0] ? LOGPATH : "(no log could be written)");
        MessageBoxA(NULL, box, TITLE, MB_OK | MB_ICONERROR | MB_SETFOREGROUND);
    }
#endif
    return ok ? 0 : 1;
}

/* ---- paths -------------------------------------------------------------- */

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
    if (!GetEnvironmentVariableA("USERPROFILE", out, (DWORD)n) || !out[0])
        if (!GetTempPathA((DWORD)n, out)) snprintf(out, n, "C:\\");
    { size_t k = strlen(out); if (k > 1 && (out[k - 1] == '\\' || out[k - 1] == '/')) out[k - 1] = 0; }
#else
    const char *h = getenv("HOME");
    snprintf(out, n, "%s", h && *h ? h : "/tmp");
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

/* mkdir -p: every prefix of p that ends at a separator, then p itself */
static int make_dirs(const char *p) {
    char tmp[2 * MAX_PATH];
    size_t i, n = strlen(p);
    if (n >= sizeof tmp) return -1;
    memcpy(tmp, p, n + 1);
    for (i = 1; i < n; i++) {
        if (tmp[i] == '/' || tmp[i] == '\\') {
            tmp[i] = 0;
            if (!(i == 2 && tmp[1] == ':')) { if (make_dir(tmp) != 0 && i > 0) { /* keep going: a parent may be a root */ } }
            tmp[i] = SEP;
        }
    }
    return make_dir(tmp);
}

static int file_exists(const char *p) {
#ifdef _WIN32
    return GetFileAttributesA(p) != INVALID_FILE_ATTRIBUTES;
#else
    struct stat st;
    return stat(p, &st) == 0;
#endif
}

/* ---- zip ---------------------------------------------------------------- */

static unsigned u16(const unsigned char *p) { return p[0] | (p[1] << 8); }
static unsigned long u32(const unsigned char *p) { return (unsigned long)p[0] | ((unsigned long)p[1] << 8) | ((unsigned long)p[2] << 16) | ((unsigned long)p[3] << 24); }

/* a safe relative path: no drive, no root, no '..' component, no control characters */
static int safe_name(const char *s) {
    const char *p = s;
    if (!*s || *s == '/' || *s == '\\' || strchr(s, ':')) return 0;
    while (*p) {
        const char *q = p;
        while (*q && *q != '/' && *q != '\\') { if ((unsigned char)*q < 32) return 0; q++; }
        if (q - p == 2 && p[0] == '.' && p[1] == '.') return 0;
        p = *q ? q + 1 : q;
    }
    return 1;
}

/* copy or inflate csize bytes from f (positioned at the data) into out, checking the CRC */
static const char *unpack_entry(FILE *f, FILE *out, unsigned method, unsigned long csize, unsigned long usize, unsigned long crc_want) {
    unsigned long crc = crc32(0L, Z_NULL, 0), written = 0, left = csize;
    if (method == 0) {
        while (left > 0) {
            size_t want = left > sizeof inbuf ? sizeof inbuf : (size_t)left;
            size_t got = fread(inbuf, 1, want, f);
            if (got == 0) return "the archive ended early";
            if (fwrite(inbuf, 1, got, out) != got) return "write failed";
            crc = crc32(crc, inbuf, (uInt)got);
            written += got; left -= got;
        }
    } else if (method == 8) {
        z_stream s;
        int r;
        memset(&s, 0, sizeof s);
        if (inflateInit2(&s, -MAX_WBITS) != Z_OK) return "inflateInit failed";
        do {
            if (s.avail_in == 0) {
                size_t want = left > sizeof inbuf ? sizeof inbuf : (size_t)left;
                size_t got = want ? fread(inbuf, 1, want, f) : 0;
                if (want && got == 0) { inflateEnd(&s); return "the archive ended early"; }
                s.next_in = inbuf; s.avail_in = (uInt)got; left -= got;
            }
            s.next_out = outbuf; s.avail_out = sizeof outbuf;
            r = inflate(&s, Z_NO_FLUSH);
            if (r != Z_OK && r != Z_STREAM_END) { inflateEnd(&s); return "the compressed data is damaged"; }
            {
                size_t n = sizeof outbuf - s.avail_out;
                if (n && fwrite(outbuf, 1, n, out) != n) { inflateEnd(&s); return "write failed"; }
                crc = crc32(crc, outbuf, (uInt)n);
                written += n;
            }
        } while (r != Z_STREAM_END);
        inflateEnd(&s);
    } else {
        return "an unsupported compression method";
    }
    if (written != usize) return "the size does not match";
    if (crc != crc_want) return "the checksum does not match";
    return NULL;
}

/* extract the zip that occupies [base, base+len) of f into dir; returns the number of files, or -1 */
static long extract_zip(FILE *f, long long base, unsigned long long len, const char *dir) {
    unsigned char tail[65536 + 22];
    unsigned char *cd = NULL, *p, *end;
    size_t tn, i;
    long long eocd = -1;
    unsigned nent;
    unsigned long cdsize, cdoff;
    long files = 0;

    if (len < 22) { say("The archive is too short."); return -1; }
    tn = len < sizeof tail ? (size_t)len : sizeof tail;
    if (FSEEK64(f, base + (long long)(len - tn)) != 0 || fread(tail, 1, tn, f) != tn) { say("Cannot read the end of the archive (%s).", oserr()); return -1; }
    for (i = tn - 22 + 1; i-- > 0;) {
        if (tail[i] == 0x50 && tail[i + 1] == 0x4b && tail[i + 2] == 0x05 && tail[i + 3] == 0x06) { eocd = (long long)i; break; }
    }
    if (eocd < 0) { say("The archive has no end-of-central-directory record."); return -1; }
    p = tail + eocd;
    nent = u16(p + 10);
    cdsize = u32(p + 12);
    cdoff = u32(p + 16);
    if (nent == 0xFFFF || cdsize == 0xFFFFFFFFUL || cdoff == 0xFFFFFFFFUL) { say("The archive uses zip64, which this launcher does not read."); return -1; }
    if ((unsigned long long)cdoff + cdsize > len) { say("The central directory lies outside the archive."); return -1; }
    cd = (unsigned char *)malloc(cdsize + 1);
    if (!cd) { say("Out of memory reading the central directory."); return -1; }
    if (FSEEK64(f, base + (long long)cdoff) != 0 || fread(cd, 1, cdsize, f) != cdsize) { say("Cannot read the central directory (%s).", oserr()); free(cd); return -1; }
    say("%u entries", nent);

    p = cd; end = cd + cdsize;
    for (i = 0; i < nent; i++) {
        unsigned method, nl, el, cl;
        unsigned long crc, csize, usize, lho;
        char name[MAX_PATH], path[2 * MAX_PATH], parent[2 * MAX_PATH];
        unsigned char lh[30];
        size_t k;
        FILE *out;
        const char *err;

        if (end - p < 46 || u32(p) != 0x02014b50UL) { say("Central directory entry %u is damaged.", (unsigned)i); free(cd); return -1; }
        method = u16(p + 10); crc = u32(p + 16); csize = u32(p + 20); usize = u32(p + 24);
        nl = u16(p + 28); el = u16(p + 30); cl = u16(p + 32); lho = u32(p + 42);
        if (nl >= sizeof name || end - p < 46 + nl + el + cl) { say("Entry %u has a name that is too long.", (unsigned)i); free(cd); return -1; }
        memcpy(name, p + 46, nl); name[nl] = 0;
        p += 46 + nl + el + cl;
        if (!safe_name(name)) { say("Skipping an unsafe path: %s", name); continue; }
        for (k = 0; name[k]; k++) if (name[k] == '/') name[k] = SEP;
        snprintf(path, sizeof path, "%s%c%s", dir, SEP, name);
        if (name[nl - 1] == SEP) {
            if (make_dirs(path) != 0 && !file_exists(path)) { say("Cannot create the folder %s (%s).", path, oserr()); free(cd); return -1; }
            continue;
        }
        /* the parent folder: the zip may list files without their folders */
        snprintf(parent, sizeof parent, "%s", path);
        for (k = strlen(parent); k > 0; k--) if (parent[k - 1] == SEP) { parent[k - 1] = 0; break; }
        if (k > 0 && make_dirs(parent) != 0 && !file_exists(parent)) { say("Cannot create the folder %s (%s).", parent, oserr()); free(cd); return -1; }

        if (FSEEK64(f, base + (long long)lho) != 0 || fread(lh, 1, 30, f) != 30 || u32(lh) != 0x04034b50UL) { say("The local header of %s is damaged.", name); free(cd); return -1; }
        if (FSEEK64(f, base + (long long)lho + 30 + u16(lh + 26) + u16(lh + 28)) != 0) { say("Cannot seek to %s (%s).", name, oserr()); free(cd); return -1; }
        out = fopen(path, "wb");
        if (!out) { say("Cannot write %s (%s).", path, oserr()); free(cd); return -1; }
        err = unpack_entry(f, out, method, csize, usize, crc);
        fclose(out);
        if (err) { say("%s: %s.", name, err); free(cd); return -1; }
        files++;
    }
    free(cd);
    return files;
}

/* ---- browser ------------------------------------------------------------ */

#ifdef _WIN32
static int shell_open(const char *what, const char *params) {
    HINSTANCE h = ShellExecuteA(NULL, "open", what, params, NULL, SW_SHOWNORMAL);
    say("  %s %s -> %ld", what, params ? params : "", (long)(INT_PTR)h);
    return (INT_PTR)h > 32;
}
#endif

/* returns 1 when something was opened */
static int open_index(const char *dir) {
    char index[2 * MAX_PATH], url[4 * MAX_PATH];
    size_t i, j = 0;
    snprintf(index, sizeof index, "%s%c%s", dir, SEP, "index.html");
    if (!file_exists(index)) { say("%s is missing after extraction.", index); return 0; }
    /* file:///C:/Users/... with the characters a browser would misread percent-encoded */
    j += (size_t)snprintf(url, sizeof url, "file://%s", SEP == '\\' ? "/" : "");
    for (i = 0; index[i] && j + 4 < sizeof url; i++) {
        unsigned char c = (unsigned char)index[i];
        if (c == '\\') url[j++] = '/';
        else if (c == ' ' || c == '#' || c == '%' || c == '?' || c == '"' || c < 33) j += (size_t)sprintf(url + j, "%%%02X", c);
        else url[j++] = (char)c;
    }
    url[j] = 0;
#ifdef _WIN32
    {
        static const char *roots[] = {"ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"};
        char quoted[4 * MAX_PATH + 2], exe[2 * MAX_PATH], root[MAX_PATH];
        snprintf(quoted, sizeof quoted, "\"%s\"", url);
        say("Opening %s", url);
        for (i = 0; i < 3; i++) {
            if (GetEnvironmentVariableA(roots[i], root, sizeof root) && root[0]) {
                snprintf(exe, sizeof exe, "%s\\Google\\Chrome\\Application\\chrome.exe", root);
                if (file_exists(exe) && shell_open(exe, quoted)) return 1;
            }
        }
        /* chrome.exe resolves through the App Paths registry key when Chrome is installed */
        if (shell_open("chrome.exe", quoted)) return 1;
        say("Chrome was not found; trying the default browser.");
        if (shell_open(index, NULL)) return 1;
        say("No browser would open; showing the folder instead.");
        ShellExecuteA(NULL, "explore", dir, NULL, NULL, SW_SHOWNORMAL);
        return 0;
    }
#else
    {
        char cmd[8 * MAX_PATH];
        snprintf(cmd, sizeof cmd, "(google-chrome \"%s\" || chromium \"%s\" || chromium-browser \"%s\" || xdg-open \"%s\" || open \"%s\") >/dev/null 2>&1 &", url, url, url, url, url);
        say("Opening %s", url);
        return system(cmd) == 0;
    }
#endif
}

/* ---- main --------------------------------------------------------------- */

int main(int argc, char **argv) {
    char self[2 * MAX_PATH], home[MAX_PATH], dir[2 * MAX_PATH];
    unsigned char tr[16];
    unsigned long long len = 0;
    long long end, start;
    long files;
    int i, no_open = 0;
    const char *target = NULL;
    FILE *f;

#ifdef _WIN32
    /* no console of our own; when started from one, print there too */
    if (AttachConsole(ATTACH_PARENT_PROCESS)) {
        if (freopen("CONOUT$", "w", stdout)) have_console = 1;
        freopen("CONOUT$", "w", stderr);
        if (have_console) putchar('\n');
    }
#else
    have_console = 1;
#endif
    for (i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--no-open") == 0) no_open = 1;
        else if (strcmp(argv[i], "--quiet") == 0) quiet = 1;
        else if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) { printf("usage: %s [--no-open] [--quiet] [target-folder]\n", argv[0]); return 0; }
        else target = argv[i];
    }

    if (target) snprintf(dir, sizeof dir, "%s", target);
    else { home_dir(home, sizeof home); snprintf(dir, sizeof dir, "%s%c%s", home, SEP, NAME); }
    snprintf(LOGPATH, sizeof LOGPATH, "%s.log", dir);
    LOG = fopen(LOGPATH, "w");
    if (!LOG) {
        home_dir(home, sizeof home);
        snprintf(LOGPATH, sizeof LOGPATH, "%s%c%s.log", home, SEP, NAME);
        LOG = fopen(LOGPATH, "w");
        if (!LOG) LOGPATH[0] = 0;
    }
    say("%s launcher (%s)", TITLE, NAME);
    say("Target folder: %s", dir);

    self_path(self, sizeof self);
    say("Reading %s", self);
    f = fopen(self, "rb");
    if (!f) return finish(0, "Cannot read the launcher file itself (%s).", oserr());
    if (FSEEK64(f, 0) != 0 || fseek(f, 0, SEEK_END) != 0) return finish(0, "Cannot seek in the launcher file (%s).", oserr());
    end = FTELL64(f);
    say("File size: %lld bytes", end);
    if (end < 16 || FSEEK64(f, end - 16) != 0 || fread(tr, 1, 16, f) != 16) return finish(0, "Cannot read the trailer (%s).", oserr());
    if (memcmp(tr + 8, MAGIC, 8) != 0)
        return finish(0, "No showcase archive is attached to this file. It may have been altered on download; unzip %s.zip instead and open index.html.", NAME);
    for (i = 7; i >= 0; i--) len = (len << 8) | tr[i];
    start = end - 16 - (long long)len;
    say("Archive: %llu bytes at offset %lld", len, start);
    if (start < 0) return finish(0, "The trailer describes an archive larger than the file; the download is incomplete.");

    if (make_dirs(dir) != 0 && !file_exists(dir)) return finish(0, "Cannot create the folder %s (%s).", dir, oserr());
    say("Extracting ...");
    files = extract_zip(f, start, len, dir);
    fclose(f);
    if (files < 0) return finish(0, "Extraction into %s failed; see the log. You can unzip %s.zip by hand and open index.html.", dir, NAME);
    say("Extracted %ld files to %s", files, dir);

    if (no_open) return finish(1, "Open %s%cindex.html in Chrome.", dir, SEP);
    if (!open_index(dir)) return finish(0, "The showcase was unpacked to\n%s\nbut no browser could be started. Open index.html in that folder in Chrome.", dir);
    return finish(1, "Done.");
}
