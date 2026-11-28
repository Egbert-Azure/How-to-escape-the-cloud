#!/usr/bin/env python3
# mailcheck.py 1.0.2 - Egbert H. Schroeer, 21 Nov 2026
# 1.0.2: more words to look for with --find WORD; reads the Scripts folder
#        this script's folder sits in
# 1.0.1: tasks listed by name; leaves out Container Manager's all_shares
#        (every shared folder, mail included) and DSM's .backup task copies
# Read-only: where do the NAS settings still hold an Outlook or Gmail address?
# Task Scheduler, user root, not enabled, run by hand. Changes nothing.
# Reads DSM and package settings, Scripts and docker. Never reads mail,
# photos, contacts, calendars or logs. Prints no passwords or tokens.
# Report: mailcheck-report.txt next to this script.

import os
import re
import sqlite3
import stat
import sys
import time
from urllib.parse import quote

VERSION = "1.0.2"
PATTERNS = ["outlook.com", "hotmail.com", "gmail.com"]
# more words, e.g. the old addresses' user names: --find WORD, as often as needed
for _i, _a in enumerate(sys.argv[1:-1], 1):
    if _a == "--find" and sys.argv[_i + 1].strip():
        PATTERNS.append(sys.argv[_i + 1].strip())
ROOTS = os.environ.get("MAILCHECK_ROOTS", ":".join([
    "/usr/syno/etc", "/usr/local/etc", "/etc",
    "/volume1/@appconf", "/volume1/@appdata",
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),     # the Scripts folder
    "/volume1/docker"])).split(":")
HERE = os.path.dirname(os.path.abspath(__file__))
REPORT = os.path.join(HERE, "mailcheck-report.txt")

SKIP_DIRS = {"@eadir", "#recycle", "@tmp", "tmp", "cache", "log", "logs",
             ".git", "node_modules", "all_shares"}
# packages in @appdata whose data is mail, photos, files or people
SKIP_APPDATA = {"mailplus-server", "mailplus", "synologyphotos", "plexmediaserver",
                "synologydrive", "contacts", "calendar"}
MAX_TEXT = 20 * 1024 * 1024
MAX_DB = 50 * 1024 * 1024
PER_FILE = 20
LABELS = ["task_name", "name", "title", "username", "user_name", "user",
          "account", "email", "id"]

PAT = re.compile("|".join(re.escape(p) for p in PATTERNS), re.I)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
TOKEN = re.compile(r"[A-Za-z0-9+/=_-]{32,}")   # keys, tokens, hashes
SECRET = re.compile(r"""((?:pass|pwd|secret|token|key|auth)[\w-]*["']?\s*[:=]\s*)"""
                    r"""("[^"]*"|'[^']*'|[^\s,;}&]+)""", re.I)


def hide(m):
    """Blank a secret's value, but never an email address (e.g. auth_user)."""
    return m.group(0) if EMAIL.search(m.group(2)) else m.group(1) + "[...]"


def snippet(text):
    """The first match with a little context; secrets blanked out first."""
    text = re.sub(r"\s+", " ", TOKEN.sub("[...]", SECRET.sub(hide, text)))
    m = PAT.search(text)
    if not m:
        return "(address inside a blanked-out secret)"
    a = max(0, m.start() - 40)
    b = min(len(text), m.end() + 30)
    return ("..." if a else "") + text[a:b].strip() + ("..." if b < len(text) else "")


def text_of(v):
    if v is None:
        return ""
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return str(v)


def scan_db(path):
    """Rows holding an address. Task Scheduler: every task with any address."""
    sched = "schedul" in path.lower()
    out = []
    con = sqlite3.connect("file:%s?mode=ro" % quote(path), uri=True, timeout=5)
    try:
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'")]
        for t in tables:
            try:
                cur = con.execute('SELECT * FROM "%s"' % t.replace('"', '""'))
            except sqlite3.Error:
                continue
            cols = [d[0] for d in cur.description]
            li = next((cols.index(c) for c in LABELS if c in cols), None)
            for row in cur:
                vals = [text_of(v) for v in row]
                label = vals[li][:60] if li is not None else ""
                if sched:
                    mails = sorted(set(e for v in vals for e in EMAIL.findall(v)))
                    if not mails:
                        continue
                    row_text = " ".join(vals)
                    state = ""
                    if re.search(r'"notify_enable"\s*:\s*true', row_text):
                        state = "email on"
                    elif re.search(r'"notify_enable"\s*:\s*false', row_text):
                        state = "email off"
                    if re.search(r'"notify_if_error"\s*:\s*true', row_text):
                        state += ", only on error"
                    out.append('  %s "%s": %s-> %s' % (
                        t, label, state + " " if state else "", ", ".join(mails)))
                    continue
                for i, (c, v) in enumerate(zip(cols, vals)):
                    s = snippet(v) if PAT.search(v) else None
                    if s:
                        who = ' "%s"' % label if label and i != li else ""
                        out.append("  %s%s, %s: %s" % (t, who, c, s))
                if len(out) >= PER_FILE * 5:
                    out.append("  (more rows left out)")
                    return out, sched
    finally:
        con.close()
    return out, sched


def scan_task(path, text):
    """A Task Scheduler task file: its name, email state and address."""
    mail = re.search(r'"notify_mail"\s*:\s*"([^"]*)"', text)
    if not mail or not mail.group(1).strip():
        return None
    name = re.search(r'^\s*"?(?:name|task_name)"?\s*[:=]\s*"?([^"\n]+)', text, re.M)
    label = name.group(1).strip() if name else "task " + os.path.basename(path)
    state = ""
    if re.search(r'"notify_enable"\s*:\s*true', text):
        state = "email on"
    elif re.search(r'"notify_enable"\s*:\s*false', text):
        state = "email off"
    if re.search(r'"notify_if_error"\s*:\s*true', text):
        state += ", only on error"
    return '  "%s": %s-> %s' % (label, state + " " if state else "", mail.group(1))


def scan_text(path, data):
    out = []
    lines = data.decode("utf-8", "replace").splitlines()
    for n, line in enumerate(lines, 1):
        s = snippet(line) if PAT.search(line) else None
        if s:
            out.append("%s:%d  %s" % (path, n, s))
    if len(out) > PER_FILE:
        out = out[:PER_FILE] + ["%s  (+%d more lines)" % (path, len(out) - PER_FILE)]
    return out


def files(root):
    appdata = os.path.basename(root.rstrip("/")) == "@appdata"
    for dirpath, dirnames, filenames in os.walk(root):
        keep = []
        for d in dirnames:
            full = os.path.join(dirpath, d)
            if d.lower() in SKIP_DIRS or d.endswith(".backup") or full == HERE:
                continue
            if appdata and dirpath.rstrip("/") == root.rstrip("/") \
                    and d.lower() in SKIP_APPDATA:
                continue
            keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            low = f.lower()
            if low.endswith((".log", ".gz", ".pid", ".sock")) or ".log." in low:
                continue
            yield os.path.join(dirpath, f)


def main():
    start = time.time()
    if os.geteuid() != 0 and not os.environ.get("MAILCHECK_ROOTS"):
        print("mailcheck: run it as root (Task Scheduler, user root)")
        return 1
    there = [r for r in ROOTS if os.path.isdir(r)]
    missing = [r for r in ROOTS if not os.path.isdir(r)]
    sched_hits, db_hits, text_hits, skipped, task_hits = [], [], [], [], []
    n_text = n_db = n_bin = 0

    for root in there:
        for path in files(root):
            try:
                st = os.lstat(path)
                if not stat.S_ISREG(st.st_mode):
                    continue
                with open(path, "rb") as fh:
                    head = fh.read(16)
                    if head.startswith(b"SQLite format 3\x00"):
                        if st.st_size > MAX_DB:
                            skipped.append("%s  (database, %d MB)" % (path, st.st_size >> 20))
                            continue
                        n_db += 1
                        rows, sched = scan_db(path)
                        if rows:
                            (sched_hits if sched else db_hits).append([path] + rows)
                        continue
                    if st.st_size > MAX_TEXT:
                        skipped.append("%s  (%d MB)" % (path, st.st_size >> 20))
                        continue
                    data = head + fh.read()
                if b"\x00" in data[:8192]:
                    n_bin += 1
                    continue
                n_text += 1
                if "/synoschedule.d/" in path and path.endswith(".task"):
                    line = scan_task(path, data.decode("utf-8", "replace"))
                    if line:
                        task_hits.append(line)
                    continue
                text_hits += scan_text(path, data)
            except (OSError, sqlite3.Error) as e:
                skipped.append("%s  (can't read: %s)" % (path, e))

    places = sum(len(h) - 1 for h in sched_hits + db_hits) + len(text_hits)
    old = sum(1 for t in task_hits if PAT.search(t))
    r = ["mailcheck %s  %s" % (VERSION, time.strftime("%Y-%m-%d %H:%M")),
         "Looked for: " + ", ".join(PATTERNS),
         "Read: " + ", ".join(there)]
    if missing:
        r.append("Not on this NAS: " + ", ".join(missing))
    r += ["Not read: mail, photos, contacts, calendars, logs; "
          "files over %d MB, databases over %d MB (listed under SKIPPED)"
          % (MAX_TEXT >> 20, MAX_DB >> 20), ""]
    r.append("TASK SCHEDULER (every task with an email address; %d with an old one)" % old)
    r += sorted(task_hits) + ["\n".join(h) for h in sched_hits] or ["  no task with an address found"]
    r += ["", "DATABASES"]
    r += ["\n".join(h) for h in db_hits] or ["  none"]
    r += ["", "SETTINGS FILES"]
    r += text_hits or ["  none"]
    r += ["", "SKIPPED"]
    r += ["  " + s for s in skipped] or ["  none"]
    r += ["", "Found: %d tasks and %d other places with an old address. Read %d files "
          "and %d databases; %d binary files left out. Took %d s."
          % (old, places, n_text, n_db, n_bin, time.time() - start)]
    report = "\n".join(r) + "\n"

    tmp = REPORT + ".tmp"
    with open(tmp, "w") as fh:
        fh.write(report)
    os.replace(tmp, REPORT)
    try:  # readable in Finder: same owner as the folder
        st = os.stat(HERE)
        os.chown(REPORT, st.st_uid, st.st_gid)
    except OSError:
        pass
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
