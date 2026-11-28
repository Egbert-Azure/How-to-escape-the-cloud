#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
findvideos.py 1.0.1 - read-only search of the whole NAS for videos:

  * videos whose name or folder contains one of your words ("lake trip, birthday"),
    and the folders that match;
  * finished videos: an editing program (Premiere, Movie Maker, iMovie, ...)
    named inside the file, wherever they are;
  * videos in folders called Edit, Edits, Export, Final, Render, Output, or
    with final, export, film or movie in their name.

All volumes and shared folders are searched, including the recycle bins
(#recycle: deleted files). Left out: Synology's system folders (@...),
Plex's own data folder, Docker, and Active Backup for Business (its backups
are not plain files; browse them in the Active Backup portal).

Prints the list (Task Scheduler: Settings -> Save output results shows it
under Run Result) and writes PhotoCleanup/findvideos.csv in the user's home.
Runs as root so it can read every shared folder; nothing is changed.

  findvideos.py --user alice --words "lake trip, birthday"

Needs photocleanup.py and mediacheck.py in the same folder.
MIT license, see LICENSE.
"""

import argparse
import csv
import datetime as dt
import glob
import os
import re
import stat
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import mediacheck as mc
except ImportError:
    sys.stderr.write("findvideos.py needs mediacheck.py and photocleanup.py in the same folder\n")
    sys.exit(1)
pc = mc.pc

VERSION = "1.0.1"
SKIP_DIRS = {"plexmediaserver", "docker", "activebackupforbusiness", "#snapshot"}
FINAL_DIRS = {"edit", "edits", "export", "exports", "final", "finals", "render", "renders", "output"}
FINAL_NAME_RE = re.compile(r"final|export|film|movie", re.I)
MIN_TOOL_SIZE = 5 << 20
TOOL_RE = re.compile(mc.TOOL_RE.pattern + rb"|Windows Live Movie Maker|Windows Movie Maker|Pinnacle|MAGIX|"
                     rb"Movavi|VideoStudio|Nero Video|Photos Legacy")


def norm(text):
    return " ".join(re.sub(r"[_\-.+]", " ", text.lower()).split())


def made_with(path, size):
    try:
        with open(path, "rb") as f:
            blobs = [f.read(mc.TOOL_HEAD)]
            if size > mc.TOOL_HEAD:
                f.seek(max(mc.TOOL_HEAD, size - mc.TOOL_TAIL))
                blobs.append(f.read(mc.TOOL_TAIL))
    except OSError:
        return ""
    for blob in blobs:
        m = TOOL_RE.search(blob)
        if m:
            return m.group(0).decode("latin-1")
    return ""


def search(roots, words):
    hits = []            # (reason, path, size, mtime, tool)
    folders = {}         # matching folder -> [photos, videos, other]
    wn = [(w, norm(w), norm(w).replace(" ", "")) for w in words]

    def word_in(text):
        t = norm(text)
        ts = t.replace(" ", "")
        return [w for w, n, ns in wn if n in t or ns in ts]

    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("@") and not d.startswith(".")
                                 and d.lower() not in SKIP_DIRS and not os.path.islink(os.path.join(dirpath, d)))
            rel_dirs = [p.lower() for p in os.path.relpath(dirpath, root).split("/")]
            if dirpath != root and word_in(os.path.basename(dirpath)) and \
                    not any(pc.inside(dirpath, f) for f in folders):
                folders[dirpath] = [0, 0, 0]       # counts include subfolders
            active = [f for f in folders if pc.inside(dirpath, f)]
            for fn in filenames:
                path = os.path.join(dirpath, fn)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode) or fn.startswith("."):
                    continue
                kind = pc.kind_of(mc.ext_of(fn))
                for f in active:
                    folders[f][0 if kind == "photo" else 1 if kind == "video" else 2] += 1
                if kind != "video":
                    continue
                w = word_in(os.path.relpath(path, root))
                tool = made_with(path, st.st_size) if st.st_size >= MIN_TOOL_SIZE else ""
                finalish = bool(set(rel_dirs) & FINAL_DIRS) or bool(FINAL_NAME_RE.search(os.path.splitext(fn)[0]))
                reasons = []
                if w:
                    reasons.append("matches: " + ", ".join(w))
                if tool and tool not in mc.CONVERTERS:
                    reasons.append("made with " + tool)
                elif finalish:
                    reasons.append("final/export name or folder")
                if reasons:
                    hits.append(("; ".join(reasons), path, st.st_size, st.st_mtime, tool))
    return hits, folders


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only search of the NAS for videos")
    ap.add_argument("--user", required=True, help="DSM user whose PhotoCleanup folder gets the CSV")
    ap.add_argument("--words", default="", help='comma-separated, e.g. "lake trip, birthday"')
    ap.add_argument("--root", action="append", help="where to search (default: all /volumeN)")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG)
    args = ap.parse_args(argv)
    words = [w.strip() for w in args.words.split(",") if w.strip()]
    roots = args.root or sorted(glob.glob("/volume[0-9]*"))
    pc.log("findvideos %s: words %s, searching %s" % (VERSION, words or "-", ", ".join(roots)))
    try:
        cfg = pc.Config(args.config)
        ctx = pc.setup(args, cfg)
    except (pc.ConfigError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1
    hits, folders = search(roots, words)

    def when(t):
        return dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d")

    print("")
    if words:
        print("FOLDERS MATCHING %s (%d)" % (", ".join(words).upper(), len(folders)))
        for d, (ph, vi, ot) in sorted(folders.items()):
            print("  %s   [%d photos, %d videos, %d other files, incl. subfolders]%s" % (
                d, ph, vi, ot, "   (recycle bin)" if "#recycle" in d else ""))
        print("")
    groups = [("VIDEOS MATCHING YOUR WORDS", lambda h: h[0].startswith("matches")),
              ("FINISHED VIDEOS (made with an editing program)", lambda h: "made with" in h[0] and
               not h[0].startswith("matches")),
              ("VIDEOS WITH FINAL/EXPORT/FILM IN NAME OR FOLDER", lambda h: h[0].startswith("final"))]
    for title, test in groups:
        rows = sorted((h for h in hits if test(h)), key=lambda h: h[1])
        print("%s (%d)" % (title, len(rows)))
        for reason, path, size, mtime, tool in rows:
            print("  %s   %s, %s%s%s" % (path, pc.human(size), when(mtime), ", " + tool if tool else "",
                                        "   (recycle bin)" if "#recycle" in path else ""))
        print("")
    out = os.path.join(ctx.work, "findvideos.csv")
    try:
        os.makedirs(ctx.work, exist_ok=True)
        with open(out, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["why", "file", "size", "changed", "made with"])
            for reason, path, size, mtime, tool in sorted(hits, key=lambda h: (h[0], h[1])):
                w.writerow([reason, path, size, when(mtime), tool])
        if os.geteuid() == 0:
            os.chown(out, ctx.pw.pw_uid, ctx.pw.pw_gid)
        pc.log("%d videos listed; also in %s" % (len(hits), out))
    except OSError as e:
        pc.log("could not write %s: %s" % (out, e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
