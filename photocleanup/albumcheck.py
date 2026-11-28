#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
albumcheck.py 1.1.3 - read-only check of your albums in Synology Photos.

It answers:
  * Which folder(s) each album shows, and whether it still has all of that
    folder's photos. Photos that photocleanup or mediasort moved into the
    folder after the album was made are marked as such.
  * Which videos (and photos) left Synology Photos, and so their albums, and
    where they are now (mediasort's clean split moved videos to Videos).
  * Whether albums kept their photos when the scripts moved them inside
    Photos (Synology Photos should follow such moves).
  * Since the last run: photos that left an album, new and deleted albums.
  * Which folders have no album yet, and folders with the same title in
    several years (candidates for one album that brings them together).
  * Album names next to their folder names, and which albums are shared with
    whom (shared_with in the settings).

Nothing is changed in Synology Photos or in your folders. Results go to
PhotoCleanup/AlbumCheck/ in the home folder: report.html, albums.csv, and a
snapshot of every album's photos (snapshot-<time>.json) that the next run
compares with.

Needs photocleanup.py (1.6 or later) in the same folder and uses its settings
file (optional section [albums]). Run it from DSM's Task Scheduler as root,
like the others; root is only used to ask Synology Photos about albums, the
files are read with the user's own rights:

  albumcheck.py --user alice

Only the Python 3.8 standard library is used. MIT license, see LICENSE.
"""

import argparse
import configparser
import csv
import datetime as dt
import glob
import html
import json
import os
import pwd
import re
import sys
import time
from bisect import bisect_left, bisect_right
from collections import Counter, OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import photocleanup as pc
except ImportError:
    sys.stderr.write("albumcheck.py needs photocleanup.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)

VERSION = "1.1.3"
NEEDS_PHOTOCLEANUP = (1, 6)
WORK_SUB = "AlbumCheck"
RUN_RE = re.compile(r"^journal-(\d{8})-(\d{6})(?:-(\d+))?\.jsonl$")
SNAP_RE = re.compile(r"^snapshot-(\d{8}-\d{6})\.json$")
# where the other scripts keep their undo journals, inside the work folder
JOURNALS = (("photocleanup", ""), ("mediasort", "MediaSort"), ("videotidy", "VideoTidy"))
PLANS = (("photocleanup", "plan.json"), ("mediasort", os.path.join("MediaSort", "plan.json")))
PHOTO_AREAS = ("photos", "shared")          # your folders and Shared Space
LIB_AREAS = ("photos", "shared", "mobile", "sort")   # everything Synology Photos shows

ALBUM_DEFAULTS = {
    "shared_with": "",
    "whole_folder": "80",
    "photos_link": "",
    "keep_snapshots": "20",
    "shared_space": "auto",
    "max_list": "300",
}

LEAD_DATE_RE = re.compile(r"^\s*(?:18|19|20)\d{2}(?:-\d{1,2}){0,2}"
                          r"(?:\s*(?:[-–]|until|bis)\s*(?:(?:18|19|20)\d{2}|today|heute|now|jetzt))?"
                          r"(?=[\s_\-–:]|$)", re.I)
YEAR_RE = re.compile(r"(?<!\d)((?:18|19|20)\d{2})(?!\d)")
OTHER_DATE_RE = re.compile(r"(?<!\d)(?:\d{1,2}[/.])?(?:\d{1,2}[/.])(?:18|19|20)\d{2}(?!\d)|(?<!\d)(?:18|19|20)\d{2}(?!\d)")
UMLAUTS = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e", "á": "a", "à": "a", "ç": "c"}
STOP = {"the", "and", "und", "in", "im", "am", "of", "der", "die", "das", "an", "to", "at", "on", "with", "mit",
        "von", "vom", "zum", "zur", "a", "en", "de", "et", "le", "la", "nach", "bei", "for", "fuer",
        "th", "st", "nd", "rd"}
GENERIC = {"trip", "trips", "visit", "visits", "vacation", "urlaub", "reise", "besuch", "weekend", "wochenende",
           "tour", "day", "days", "photos", "bilder", "fotos", "alte", "old", "new", "misc", "diverse", "various",
           "part", "teil", "edits", "scans", "scan", "family", "familie", "island", "islands", "lake", "park",
           "beach", "river", "city", "mountain", "mountains", "falls", "bay", "birthday", "geburtstag", "summer",
           "winter", "spring", "fall", "sommer", "herbst", "fruehling", "evening", "night", "nights", "dinner",
           "jahre", "jahr", "years", "year", "places", "place", "holiday", "holidays", "party", "lodge", "hotel"}
LONG_NAME = 40
FOLDER_SHARE = 0.8      # an album with at least this share of its photos in one folder is "made from" it
MONTH_RE = re.compile(r"\b(?:jan(?:uary|uar)?|feb(?:ruary|ruar)?|m(?:ar(?:ch)?|ärz|aerz)|apr(?:il)?|ma[iy]|"
                      r"jun[ei]?|jul[iy]?|aug(?:ust)?|sep(?:t(?:ember)?)?|o[ck]t(?:ober)?|nov(?:ember)?|"
                      r"de[cz](?:ember)?)\b\.?", re.I)


# --------------------------------------------------------------------------
# Settings ([albums] section, all optional)

class AlbumConfig(object):
    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        cp.read_dict({"albums": ALBUM_DEFAULTS})
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    cp.read_file(f)
            except configparser.Error as e:
                raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
        a = cp["albums"]
        self.shared_with = pc.split_list(a["shared_with"])
        for u in self.shared_with:
            if not pc.USER_RE.match(u):
                raise pc.ConfigError("[albums] shared_with: %r is not a user name" % u)
        try:
            whole = int(a["whole_folder"])
            self.keep = max(1, int(a["keep_snapshots"]))
            self.max_list = max(20, int(a["max_list"]))
        except ValueError:
            raise pc.ConfigError("[albums] whole_folder, keep_snapshots and max_list must be numbers")
        if not 1 <= whole <= 100:
            raise pc.ConfigError("[albums] whole_folder must be a percentage (1-100)")
        self.whole = whole / 100.0
        self.photos_link = a["photos_link"].strip().rstrip("/")
        self.shared_space = a["shared_space"].strip()


# --------------------------------------------------------------------------
# Small helpers

def ext_of(path):
    return os.path.splitext(path)[1][1:].lower()


def stem(name):
    return os.path.splitext(name)[0].lower()


def plural(n, one, many=None):
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def fold(text):
    return "".join(UMLAUTS.get(c, c) for c in text.lower())


def norm_name(name):
    return " ".join(re.sub(r"[\s\-–_,.:;/]+", " ", fold(name)).split())


def strip_date(name):
    """'2021-06 Lake Cabin' -> 'Lake Cabin'."""
    m = LEAD_DATE_RE.match(name)
    rest = name[m.end():] if m else name
    return rest.strip(" -–_:") or name


def title_tokens(name):
    """(title without the leading date, [(folded word, start, end)])."""
    s = strip_date(name)
    out = []
    for m in re.finditer(r"[^\W\d_]+", s):
        if m.start() and s[m.start() - 1].isdigit():
            continue            # the end of an ordinal: "20ter", "5th"
        w = fold(m.group(0))
        if w not in STOP and len(w) > 1:
            out.append((w, m.start(), m.end()))
    return s, out


def title_words(name):
    """Words of a folder title without its leading date, in order."""
    return [w for w, _, _ in title_tokens(name)[1]]


def run_text(name, run):
    """The words of run as written in the folder name ("Lake Cabin")."""
    s, toks = title_tokens(name)
    n = len(run)
    for i in range(len(toks) - n + 1):
        if tuple(w for w, _, _ in toks[i:i + n]) == tuple(run):
            return s[toks[i][1]:toks[i + n - 1][2]]
    return ""


def common_runs(a, b):
    """The longest runs of words two titles have in common."""
    best, out = 0, set()
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best, out = cur[j], {tuple(a[i - cur[j]:i])}
                elif cur[j] == best:
                    out.add(tuple(a[i - cur[j]:i]))
        prev = cur
    return out if best else set()


def tidy_folder_name(name):
    """'2025-2-14 Valentine' -> '2025-02-14 Valentine'; '2024-12 - Christmas' ->
    '2024-12 Christmas'; double spaces -> one."""
    n = " ".join(name.split())
    m = re.match(r"^((?:18|19|20)\d{2})-(\d{1,2})(?:-(\d{1,2}))?(?=[\s_\-–:]|$)", n)
    if m and 1 <= int(m.group(2)) <= 12:
        date = "%s-%02d" % (m.group(1), int(m.group(2)))
        if m.group(3):
            date += "-%02d" % int(m.group(3))
        n = date + re.sub(r"^\s*[-–]\s+", " ", n[m.end():])
    return n


def contains_run(big, small):
    """Is the word list small a contiguous part of big?"""
    n = len(small)
    return any(big[i:i + n] == small for i in range(len(big) - n + 1))


def usable_key(words):
    return len(words) >= 2 or (len(words) == 1 and len(words[0]) >= 5 and words[0] not in GENERIC)


def lead_year(name):
    m = re.match(r"^\s*((?:18|19|20)\d{2})", name)
    return int(m.group(1)) if m else None


def fmt_time(t):
    return t.strftime("%Y-%m-%d %H:%M") if t else ""


def epoch_date(v):
    try:
        return dt.datetime.utcfromtimestamp(int(v)).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


# --------------------------------------------------------------------------
# Synology Photos: albums, their photos, sharing (run as root, before the
# script switches to the user's rights)

class Item(object):
    __slots__ = ("id", "path", "space", "filename", "kind", "fid", "time")

    def __init__(self, raw, path, space):
        self.time = raw.get("time")      # camera time, stored as UTC (so the UTC date is the local day)
        self.id = raw.get("id")
        self.path = path
        self.space = space
        self.filename = str(raw.get("filename") or "")
        self.kind = str(raw.get("type") or "")
        self.fid = raw.get("folder_id")


class Album(object):
    def __init__(self, raw):
        self.raw = raw
        self.id = raw.get("id")
        self.name = str(raw.get("name") or "album %s" % self.id)
        self.type = str(raw.get("type") or "normal").lower()
        self.shared = bool(raw.get("shared"))
        self.owner = raw.get("owner_user_id")
        self.count = raw.get("item_count")
        self.created = raw.get("create_time")
        self.items = []
        self.error = ""
        self.condition = ""
        self.cond_dirs = []
        self.shared_with = []
        # filled in by the analysis
        self.kind = ""
        self.uses = []
        self.events = Counter()
        self.main_event = None
        self.status = ""
        self.not_found = []
        self.in_backup = 0
        self.twins = []
        self.others = Counter()      # photos from other users' spaces, per user
        self.unplaced = 0            # photos Synology Photos gave no place for
        self.cover = ""

    @property
    def conditional(self):
        return self.type == "condition"


class PhotosLib(object):
    def __init__(self, cfg, user, ctx, shared_root):
        self.api = pc.PhotosApi(cfg.synowebapi, user)
        self.ctx = ctx
        self.shared_root = shared_root
        self.folder_names = {}
        self.me = None
        self.others = {}            # owner id -> (user, their Photos folder, their API)

    def folder(self, space, fid, api=None):
        api = api or self.api
        key = (api.user, space, fid)
        if key not in self.folder_names:
            name = "SYNO.Foto.Browse.Folder" if space == "personal" else "SYNO.FotoTeam.Browse.Folder"
            data = api.call(name, "get", 1, id=fid)
            self.folder_names[key] = (data.get("folder") or {}).get("name") or "/"
        return self.folder_names[key]

    def add_other(self, cfg, user):
        """Photos another user (e.g. alice) added to your albums live in their own space."""
        api = pc.PhotosApi(cfg.synowebapi, user)
        uid = api.call("SYNO.Foto.UserInfo", "me", 1).get("id")
        root = None
        try:
            home = pwd.getpwnam(user).pw_dir
            home = home if os.path.isdir(home) else "/var/services/homes/" + user
            if os.path.isdir(os.path.join(home, "Photos")):
                root = os.path.realpath(os.path.join(home, "Photos"))
        except KeyError:
            pass
        if uid is not None and uid != self.me:
            self.others[uid] = (user, root, api)
        return root

    def path_of(self, raw):
        """(path on the NAS or None, space) for an item of an album."""
        owner, fid, fn = raw.get("owner_user_id"), raw.get("folder_id"), raw.get("filename")
        api = None
        if owner is None or self.me is None or owner == self.me:
            space, root = "personal", self.ctx.photos
        elif owner == 0:
            space, root = "shared", self.shared_root
        elif owner in self.others:
            user, root, api = self.others[owner]
            space = "user:" + user
        else:
            return None, "other user"
        if fid is None or not fn or not root:
            return None, space
        try:
            name = self.folder("shared" if space == "shared" else "personal", fid, api)
        except pc.ApiError:
            return None, space
        return os.path.normpath(os.path.join(root, name.lstrip("/"), fn)), space

    def condition_text(self, album):
        cond = album.raw.get("condition")
        if not isinstance(cond, dict):
            return ""
        parts = []
        for key in sorted(cond):
            value = cond[key]
            if key in ("user_id",) or value in (None, "", [], {}, 0, False):
                continue
            if key == "folder_filter" and isinstance(value, list):
                names = []
                for fid in value[:12]:
                    if isinstance(fid, int):
                        try:
                            name = self.folder("personal", fid)
                            names.append(name.lstrip("/") or "Photos")
                            album.cond_dirs.append(os.path.normpath(os.path.join(self.ctx.photos,
                                                                                 name.lstrip("/"))))
                            continue
                        except pc.ApiError:
                            pass
                    names.append("folder %s" % fid)
                parts.append("folders: %s" % ", ".join(names))
            elif key == "time" and isinstance(value, list):
                spans = []
                for t in value[:4]:
                    if isinstance(t, dict):
                        spans.append("%s to %s" % (epoch_date(t.get("start_time")), epoch_date(t.get("end_time"))))
                parts.append("dates: %s" % ", ".join(spans))
            else:
                parts.append("%s: %s" % (key.replace("_", " "), json.dumps(value, ensure_ascii=False)[:80]))
        return "; ".join(parts)


def load_albums(cfg, acfg, user, ctx, shared_root):
    """([Album], notes, API calls) for the user's own albums."""
    lib = PhotosLib(cfg, user, ctx, shared_root)
    raw, err = None, None
    for version in (2, 1):
        try:
            raw = lib.api.pages("SYNO.Foto.Browse.Album", "list", version, 100)
            break
        except pc.ApiError as e:
            err = e
    if raw is None:
        raise err
    try:
        lib.me = lib.api.call("SYNO.Foto.UserInfo", "me", 1).get("id")
    except pc.ApiError:
        lib.me = None
    notes, albums, foreign = [], [], 0
    other_roots = {}
    for other in acfg.shared_with:
        if other.lower() != user.lower():
            try:
                root = lib.add_other(cfg, other)
                if root:
                    other_roots[root] = other
            except pc.ApiError as e:
                notes.append("Could not ask Synology Photos about %s's photos (%s)." % (other, e))
    fields = sorted({str(k) for r in raw if isinstance(r, dict) for k in r})
    pc.log("album fields from Synology Photos: %s" % ", ".join(fields))
    for r in raw:
        al = Album(r)
        if lib.me is not None and al.owner is not None and al.owner != lib.me:
            foreign += 1            # another user's album: not ours to check
            continue
        try:
            items = lib.api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, album_id=al.id)
        except pc.ApiError as e:
            al.error = str(e)
            items = []
        for it in items:
            path, space = lib.path_of(it)
            al.items.append(Item(it, path, space))
        if al.conditional:
            al.condition = lib.condition_text(al)
        albums.append(al)
    if foreign:
        notes.append("%s of other users left out." % plural(foreign, "album"))
    by_id = {al.id: al for al in albums}
    by_name = defaultdict(list)
    for al in albums:
        by_name[norm_name(al.name)].append(al)
    for other in acfg.shared_with:
        if other.lower() == user.lower():
            continue
        try:
            shared = pc.PhotosApi(cfg.synowebapi, other).pages("SYNO.Foto.Sharing.Misc",
                                                               "list_shared_with_me_album", 1, 100)
        except pc.ApiError as e:
            notes.append("Could not ask Synology Photos which albums are shared with %s (%s)." % (other, e))
            continue
        if not shared:
            notes.append("No album is shared with %s (shared_with in the [albums] settings)." % other)
        for s in shared:
            owner = s.get("owner_user_id")
            if lib.me is not None and owner is not None and owner != lib.me:
                continue            # someone else's album
            hit = by_id.get(s.get("id"))
            if hit is None or norm_name(hit.name) != norm_name(str(s.get("name") or "")):
                cands = by_name.get(norm_name(str(s.get("name") or "")), [])
                hit = cands[0] if len(cands) == 1 else hit
            if hit is not None and other not in hit.shared_with:
                hit.shared_with.append(other)
    calls = lib.api.calls + sum(api.calls for _, _, api in lib.others.values())
    return albums, notes, calls, other_roots


# --------------------------------------------------------------------------
# Files on disk: what is in each folder now

class Inventory(object):
    def __init__(self, ctx, shared_root, backup_names, sort_names, other_roots=None):
        self.ctx = ctx
        self.shared_root = shared_root
        self.other_roots = other_roots or {}     # other users' Photos folders (not readable here)
        # by name, so a sort folder that is gone by now (e.g. Camera imports) still counts
        self.backup_names = {n.strip("/").lower() for n in backup_names}
        self.sort_names = {n.strip("/").lower() for n in sort_names}
        self.files = {}              # folder -> {lower name: name}
        roots = [ctx.photos] + ([shared_root] if shared_root else [])
        for root in roots:
            self.walk(root)

    def walk(self, root):
        def onerror(err):
            pc.log("warning: can't read %s (%s)" % (getattr(err, "filename", "?"), err.strerror))

        for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
            dirnames[:] = sorted(d for d in dirnames if not pc.skip_dir(d)
                                 and not os.path.islink(os.path.join(dirpath, d))
                                 and not pc.inside(os.path.join(dirpath, d), self.ctx.work))
            names = {}
            for fn in filenames:
                if fn.startswith(".") or fn.lower() in pc.JUNK_NAMES or not pc.kind_of(ext_of(fn)):
                    continue
                names[fn.lower()] = fn
            if names:
                self.files[dirpath] = names

    def exists(self, path):
        return os.path.basename(path).lower() in self.files.get(os.path.dirname(path), {})

    def area(self, path):
        if pc.inside(path, self.ctx.photos):
            r = os.path.relpath(path, self.ctx.photos).lower()
            parts = [] if r == "." else r.split("/")
            for i in range(len(parts)):
                sub = "/".join(parts[:i + 1])
                if parts[i] in self.backup_names or sub in self.backup_names:
                    return "mobile"
                if parts[i] in self.sort_names or sub in self.sort_names:
                    return "sort"
            return "photos"
        if self.shared_root and pc.inside(path, self.shared_root):
            return "shared"
        if any(pc.inside(path, r) for r in self.other_roots):
            return "other"
        if pc.inside(path, self.ctx.work):
            return "holding"
        if pc.inside(path, self.ctx.home):
            return "home"
        return "outside"

    def event_of(self, folder):
        """The top folder (event) a folder belongs to: the first level below
        Photos or Shared Space (Photos itself for files directly in it)."""
        for root in (self.ctx.photos, self.shared_root):
            if root and pc.inside(folder, root):
                if folder == root:
                    return root
                return os.path.join(root, os.path.relpath(folder, root).split("/")[0])
        return None


def rel(ctx, shared_root, path):
    if not path:
        return ""
    if pc.inside(path, ctx.photos):
        return "Photos" if path == ctx.photos else "Photos/" + os.path.relpath(path, ctx.photos)
    if shared_root and pc.inside(path, shared_root):
        return "Shared Space" if path == shared_root else "Shared Space/" + os.path.relpath(path, shared_root)
    for root, user in (getattr(ctx, "other_roots", None) or {}).items():
        if pc.inside(path, root):
            return "%s's Photos" % user + ("" if path == root else "/" + os.path.relpath(path, root))
    if pc.inside(path, ctx.home):
        return os.path.relpath(path, ctx.home)
    if path.startswith("/volume1/"):
        return path[len("/volume1/"):]
    return path


# --------------------------------------------------------------------------
# What the other scripts moved (their undo journals; undone runs are left out)

class Op(object):
    __slots__ = ("t", "script", "src", "dst", "media")

    def __init__(self, t, script, src, dst):
        self.t, self.script, self.src, self.dst = t, script, src, dst
        self.media = bool(pc.kind_of(ext_of(src)))


class HandMove(object):
    """A photo that arrived in its folder after the album was made, not by the
    scripts: the file was moved (changed inode time) but its content is older."""
    __slots__ = ("last",)
    origin = ""

    def __init__(self, when):
        self.last = when

    def label(self):
        return "by hand %s" % self.last.strftime("%Y-%m-%d")

    def text(self, rel):
        return "probably moved in by hand on %s, after the album was made" % self.last.strftime("%Y-%m-%d")


class Movement(object):
    __slots__ = ("origin", "final", "first", "last", "scripts")

    def __init__(self, origin, final, first, last, scripts):
        self.origin, self.final, self.first, self.last, self.scripts = origin, final, first, last, scripts

    def text(self, rel):
        return "moved in by %s from %s" % (self.label(), rel(os.path.dirname(self.origin)))

    def label(self):
        return "%s %s" % ("/".join(sorted(self.scripts)), self.last.strftime("%Y-%m-%d"))


class History(object):
    def __init__(self, work):
        ops = []
        self.journals = Counter()
        for order, (script, sub) in enumerate(JOURNALS):
            folder = os.path.join(work, sub) if sub else work
            for path in glob.glob(os.path.join(folder, "journal-*.jsonl")):
                m = RUN_RE.match(os.path.basename(path))
                if not m:
                    continue
                try:
                    t = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
                    with open(path, encoding="utf-8") as f:
                        lines = f.readlines()
                except (OSError, ValueError):
                    continue
                self.journals[script] += 1
                for seq, line in enumerate(lines):
                    try:
                        op = json.loads(line)
                    except ValueError:
                        continue
                    if op.get("op") == "move" and op.get("src") and op.get("dst"):
                        ops.append(((t, int(m.group(3) or 1), order, seq), Op(t, script, op["src"], op["dst"])))
        ops.sort(key=lambda x: x[0])
        self.ops = [o for _, o in ops]
        self.times = [o.t for o in self.ops]
        self.by_src = defaultdict(list)
        self.dir_ops = []
        for i, o in enumerate(self.ops):
            self.by_src[o.src].append(i)
            if not o.media:
                self.dir_ops.append(i)     # a folder (or a sidecar file) moved or renamed
        self.movements = self._movements()

    def start_after(self, when):
        """Index of the first move after this time."""
        return bisect_right(self.times, when)

    def final(self, path, start=0):
        """(where a file is after all moves from index start on, index of the last move or None)."""
        p, i, last = path, start, None
        for _ in range(10000):
            best = None
            lst = self.by_src.get(p)
            if lst:
                k = bisect_left(lst, i)
                if k < len(lst):
                    best = lst[k]
            k = bisect_left(self.dir_ops, i)
            while k < len(self.dir_ops) and (best is None or self.dir_ops[k] < best):
                j = self.dir_ops[k]
                if p.startswith(self.ops[j].src.rstrip("/") + "/"):
                    best = j
                    break
                k += 1
            if best is None:
                return p, last
            op = self.ops[best]
            p = op.dst if p == op.src else op.dst.rstrip("/") + p[len(op.src.rstrip("/")):]
            i, last = best + 1, best
        return p, last

    def _movements(self):
        """One entry per photo or video the scripts moved: where it was first, where it is now."""
        out, seen_dst = [], set()
        for i, o in enumerate(self.ops):
            if not o.media:
                continue
            if o.src in seen_dst:
                seen_dst.add(o.dst)
                continue            # a later step of a file already followed
            seen_dst.add(o.dst)
            final, last = self.final(o.dst, i + 1)
            scripts = {o.script}
            t_last = o.t
            if last is not None:
                scripts.add(self.ops[last].script)
                t_last = self.ops[last].t
            out.append(Movement(o.src, final, o.t, t_last, scripts))
        return out


# --------------------------------------------------------------------------
# What was in which album before the moves: the scans' plans and the last
# snapshot of this script

def read_plans(work):
    """({path: set(album names)}, {backup copy: folder copy}, [notes])."""
    known, twins, notes = defaultdict(set), {}, []
    for script, name in PLANS:
        path = os.path.join(work, name)
        try:
            with open(path, encoding="utf-8") as f:
                plan = json.load(f)
        except (OSError, ValueError):
            continue
        n = 0
        for a in (plan.get("actions") or []) + (plan.get("review") or []):
            names, src = a.get("albums"), a.get("src")
            if src and isinstance(names, list) and names:
                known[src].update(str(x) for x in names)
                n += 1
            if a.get("kind") == "review" and str(a.get("reason", "")).startswith("in album") and a.get("match") \
                    and a.get("mode") == "backup":
                twins[src] = a["match"]
        notes.append("%s plan of %s: %s in albums" % (script, str(plan.get("created", "?")).replace("T", " "),
                                                       plural(n, "file")))
    return known, twins, notes


def snapshots(folder):
    out = []
    try:
        for n in os.listdir(folder):
            m = SNAP_RE.match(n)
            if m:
                out.append((m.group(1), os.path.join(folder, n)))
    except OSError:
        pass
    return [p for _, p in sorted(out)]


def read_snapshot(path):
    try:
        with open(path, encoding="utf-8") as f:
            snap = json.load(f)
        snap["_time"] = dt.datetime.strptime(snap["created"][:19], "%Y-%m-%dT%H:%M:%S")
        return snap
    except (OSError, ValueError, KeyError, TypeError):
        return None


# --------------------------------------------------------------------------
# Analysis

class Use(object):
    """The photos of one folder in one album."""

    def __init__(self, folder, area):
        self.folder, self.area = folder, area
        self.n_items = 0
        self.n_stems = 0
        self.n_covered = 0
        self.cover_base = 0.0
        self.whole = False
        self.miss_added = []         # (name, Movement)
        self.miss_other = []         # names
        self.fid = None
        self.space = "personal"

    @property
    def missing(self):
        return len(self.miss_added) + len(self.miss_other)


class Analysis(object):
    def __init__(self, ctx, acfg, albums, inv, hist, known, twins, prev):
        self.ctx, self.acfg, self.albums, self.inv, self.hist = ctx, acfg, albums, inv, hist
        self.known, self.twins, self.prev = known, twins, prev
        self.rel = lambda p: rel(ctx, inv.shared_root, p)
        self.normal = [al for al in albums if not al.conditional]
        # where each photo is in an album now
        self.path_albums = defaultdict(list)
        for al in self.normal:
            for it in al.items:
                if it.path and al.name not in self.path_albums[it.path]:
                    self.path_albums[it.path].append(al.name)
        # photos the scripts moved into a folder
        self.arrived = defaultdict(dict)    # folder -> {lower name: Movement}
        self.left, self.copies, self.inside_moves = [], [], []
        for mv in hist.movements:
            a_from, a_to = inv.area(mv.origin), inv.area(mv.final)
            if a_to in PHOTO_AREAS and os.path.dirname(mv.final) != os.path.dirname(mv.origin):
                if inv.exists(mv.final):
                    self.arrived[os.path.dirname(mv.final)][os.path.basename(mv.final).lower()] = mv
                if a_from in LIB_AREAS:
                    self.inside_moves.append(mv)
            elif a_to not in LIB_AREAS and (a_from in PHOTO_AREAS or (a_from in LIB_AREAS and self.known.get(mv.origin))):
                # the scripts only put copies (and empty files) into a holding folder: another copy stays
                (self.copies if a_to == "holding" else self.left).append(mv)

    def run(self):
        for al in self.albums:
            self.album(al)
        self.whole_by_folder = defaultdict(list)
        for al in self.normal:
            for u in al.uses:
                if u.whole:
                    self.whole_by_folder[u.folder].append(al.name)
        self.check_left()
        self.check_inside()
        self.check_since()
        self.check_events()
        self.check_recurring()
        self.check_names()

    # ---- one album

    def hand_move(self, path, made_ts):
        """HandMove if the file was moved into its folder after the album was
        made while its content is older, else None."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        if st.st_ctime > made_ts + 600 and st.st_mtime < made_ts - 60:
            return HandMove(dt.datetime.fromtimestamp(st.st_ctime))
        return None

    def album(self, al):
        # photos of other users (e.g. alice's own, added to your album) are counted, not checked
        for it in al.items:
            if not it.path:
                al.unplaced += 1
            elif self.inv.area(it.path) == "other":
                al.others[it.space.split(":", 1)[-1]] += 1
        with_path = [it for it in al.items if it.path and self.inv.area(it.path) != "other"]
        al.cover = next((it.path for it in with_path if self.inv.area(it.path) in PHOTO_AREAS),
                        with_path[0].path if with_path else "")
        al.not_found = [it for it in with_path if not self.inv.exists(it.path)]
        al.in_backup = sum(1 for it in with_path if self.inv.area(it.path) == "mobile")
        al.twins = [(it.path, self.twins[it.path]) for it in with_path if it.path in self.twins
                    and self.inv.exists(self.twins[it.path])]
        for it in with_path:
            # your folders only: a few phone-backup copies don't make an album a collection
            if self.inv.area(it.path) in PHOTO_AREAS:
                ev = self.inv.event_of(os.path.dirname(it.path))
                if ev:
                    al.events[ev] += 1
        if al.conditional:
            al.kind, al.status = "conditional", "rule"
            return
        if al.error:
            al.kind, al.status = "unknown", "error"
            return
        if not al.items:
            al.kind, al.status = "empty", "empty"
            return
        if not with_path:
            al.kind, al.status = "other users", "others"
            return
        by_dir = OrderedDict()
        for it in with_path:
            by_dir.setdefault(os.path.dirname(it.path), []).append(it)
        made, made_ts = None, None
        try:
            if al.created:
                made_ts = float(al.created)
                made = dt.datetime.fromtimestamp(made_ts)
        except (TypeError, ValueError, OverflowError, OSError):
            made, made_ts = None, None
        for folder, its in sorted(by_dir.items(), key=lambda kv: -len(kv[1])):
            u = Use(folder, self.inv.area(folder))
            u.n_items = len(its)
            u.fid, u.space = its[0].fid, its[0].space
            files = self.inv.files.get(folder, {})
            # photos the scripts moved in after the album was made (all of them if its date is unknown)
            arrived = {k: mv for k, mv in self.arrived.get(folder, {}).items() if made is None or mv.last >= made}
            in_album = {stem(it.filename) for it in its}
            stems = defaultdict(list)
            for low, name in files.items():
                stems[stem(low)].append(name)
            if made_ts is not None:
                # and the ones moved in by hand after the album was made
                for s, names in stems.items():
                    if s in in_album:
                        continue
                    for name in names:
                        if name.lower() not in arrived:
                            hm = self.hand_move(os.path.join(folder, name), made_ts)
                            if hm is not None:
                                arrived[name.lower()] = hm
            base = [s for s, names in stems.items() if not all(n.lower() in arrived for n in names)]
            u.n_stems = len(stems)
            u.n_covered = sum(1 for s in stems if s in in_album)
            covered_base = sum(1 for s in base if s in in_album)
            u.cover_base = covered_base / float(len(base)) if base else (1.0 if u.n_covered else 0.0)
            u.whole = u.area in PHOTO_AREAS and u.cover_base >= self.acfg.whole
            for s in sorted(stems):
                if s in in_album:
                    continue
                for name in sorted(stems[s]):
                    mv = arrived.get(name.lower())
                    if mv is not None:
                        u.miss_added.append((name, mv))
                    else:
                        u.miss_other.append(name)
            al.uses.append(u)
        n = len(with_path) or 1
        top = al.events.most_common(1)
        if al.in_backup >= 0.8 * n:
            al.kind = "phone backup"
        elif top and top[0][1] >= FOLDER_SHARE * sum(al.events.values()):
            al.kind, al.main_event = "folder", top[0][0]
        elif top:
            al.kind = "collection"
        else:
            al.kind = "other"
        whole = [u for u in al.uses if u.whole]
        if not whole:
            al.status = "selection"
        elif any(u.missing for u in whole):
            al.status = "missing"
        else:
            al.status = "complete"

    def gap(self, al):
        """(missing, of them added by the scripts) in the folders the album shows whole."""
        whole = [u for u in al.uses if u.whole]
        return sum(u.missing for u in whole), sum(len(u.miss_added) for u in whole)

    # ---- files that left Synology Photos

    def check_left(self):
        self.left_groups = OrderedDict()
        for mv in sorted(self.left, key=lambda m: m.origin):
            folder = os.path.dirname(mv.origin)
            known = sorted(self.known.get(mv.origin, ()))
            probable = [] if known else sorted(self.whole_by_folder.get(folder, []))
            self.left_groups.setdefault(folder, []).append((mv, known, probable))

    # ---- moves inside Photos: did the albums follow?

    def check_inside(self):
        self.followed, self.lost = [], []
        for mv in self.inside_moves:
            names = self.known.get(mv.origin)
            if not names:
                continue
            now = set(self.path_albums.get(mv.final, []))
            gone = sorted(n for n in names if n not in now)
            if gone:
                self.lost.append((mv, gone))
            else:
                self.followed.append(mv)

    # ---- since the last snapshot

    def check_since(self):
        self.new_albums, self.gone_albums, self.left_since, self.added_since = [], [], [], Counter()
        if not self.prev:
            return
        start = self.hist.start_after(self.prev["_time"])
        prev_by_id = {}
        for a in self.prev.get("albums") or []:
            prev_by_id[a.get("id")] = a
        cur_ids = set()
        for al in self.normal:
            cur_ids.add(al.id)
            pa = prev_by_id.get(al.id)
            if pa is None:
                self.new_albums.append(al)
                continue
            now = {it.path for it in al.items if it.path}
            before = set(pa.get("items") or [])
            new_names = Counter(os.path.basename(p).lower() for p in now - before)
            moved = 0
            for p in sorted(before - now):
                where, last = self.hist.final(p, start)
                if al.name in self.path_albums.get(where, []):
                    moved += 1
                    continue        # moved by a script, and the album followed it
                if new_names.get(os.path.basename(p).lower()):
                    new_names[os.path.basename(p).lower()] -= 1
                    moved += 1
                    continue        # moved by hand (same name, new place): the album followed it
                if last is not None and where != p:
                    how = "moved by %s to %s" % (self.hist.ops[last].script, self.rel(where))
                elif self.inv.exists(p):
                    how = "still in its folder: taken out of the album"
                else:
                    how = "no longer found"
                self.left_since.append((al, p, how))
            self.added_since[al.name] = max(0, len(now - before) - moved)
        for pid, pa in prev_by_id.items():
            if pid not in cur_ids and str(pa.get("type", "normal")) != "condition":
                self.gone_albums.append(pa)

    # ---- folders (events) and their albums

    def check_events(self):
        events = OrderedDict()
        for folder, names in sorted(self.inv.files.items()):
            if self.inv.area(folder) not in PHOTO_AREAS:
                continue
            ev = self.inv.event_of(folder) or folder
            e = events.setdefault(ev, {"files": 0, "albums": OrderedDict(), "whole": False, "cond": [],
                                       "shared": self.inv.area(folder) == "shared"})
            e["files"] += len(names)
        for al in self.normal:
            for u in al.uses:
                ev = self.inv.event_of(u.folder)
                if ev in events:
                    e = events[ev]
                    cur = e["albums"].get(al.name)
                    e["albums"][al.name] = (cur or 0) + u.n_covered
                    if u.whole:
                        e["whole"] = True
        for al in self.albums:
            if al.conditional:
                for d in al.cond_dirs:
                    ev = self.inv.event_of(d)
                    if ev in events:
                        events[ev]["cond"].append(al.name)
        self.events = events

    def event_status(self, e):
        if e.get("shared"):
            return "shared"          # Shared Space: shared as a folder, no album needed
        if e["whole"] or e["cond"]:
            return "album"
        if e["albums"]:
            return "selection"
        return "none"

    # ---- folders with the same title in several years

    def check_recurring(self):
        """Folders whose titles share a run of words ("Lake Cabin").
        Every folder joins only its most specific shared title (the longest run
        it has in common with another folder), so groups don't chain together
        ("Ostern in Berlin" doesn't join Easter and Berlin into one group)."""
        # your own folders only: Shared Space folders are shared as folders, not through albums
        evs = [ev for ev in self.events if ev != self.ctx.photos and pc.inside(ev, self.ctx.photos)]
        words = {ev: tuple(title_words(os.path.basename(ev))) for ev in evs}
        lst = [ev for ev in evs if words[ev]]
        keys = set()
        for i, a in enumerate(lst):
            for b in lst[i + 1:]:
                for run in common_runs(words[a], words[b]):
                    if usable_key(list(run)):
                        keys.add(run)
        members = defaultdict(list)
        has = defaultdict(list)
        for k in keys:
            for ev in lst:
                if contains_run(list(words[ev]), list(k)):
                    members[k].append(ev)
                    has[ev].append(k)
        assigned = defaultdict(list)
        for ev in lst:
            options = [k for k in has[ev] if len(members[k]) >= 2]
            if options:
                best = min(options, key=lambda k: (-len(k), -len(members[k]), k))
                assigned[best].append(ev)
        out = []
        for k, evs_k in assigned.items():
            if len(evs_k) < 2:
                continue
            evs_k.sort(key=lambda p: os.path.basename(p))
            title = run_text(os.path.basename(evs_k[0]), k) or " ".join(w.capitalize() for w in k)
            spanning = Counter()
            for al in self.normal:
                hit = sum(1 for m in evs_k if m in al.events)
                if hit >= 2:
                    spanning[al.name] = hit
            out.append((title, evs_k, spanning, len(members[k]) - len(evs_k)))
        out.sort(key=lambda g: (-len(g[1]), g[0].lower()))
        self.recurring = out

    # ---- names

    def check_names(self):
        self.names = []
        for al in sorted(self.albums, key=lambda a: a.name.lower()):
            notes, suggest, folder_name = [], "", ""
            dated = bool(LEAD_DATE_RE.match(al.name))
            if al.kind == "folder" and al.main_event and al.main_event not in (self.ctx.photos,
                                                                               self.inv.shared_root):
                folder_name = os.path.basename(al.main_event)
                tidy = tidy_folder_name(folder_name)
                # a name that already starts with a date was chosen on purpose: leave it
                if norm_name(folder_name) != norm_name(al.name) and not dated:
                    suggest = tidy
                    notes.append("not the folder's name")
                    if LEAD_DATE_RE.match(folder_name):
                        notes.append("date not at the start" if OTHER_DATE_RE.search(al.name) else "no date")
                if tidy != folder_name:
                    notes.append("the folder's name could be tidied too")
            elif al.kind == "collection" and al.events and not dated:
                years = sorted({y for y in (lead_year(os.path.basename(ev)) for ev in al.events) if y})
                if years:
                    title = MONTH_RE.sub("", OTHER_DATE_RE.sub("", al.name))
                    title = " ".join(title.replace(" - ", " ").split()).strip(" -–_,&")
                    span = str(years[0]) if years[0] == years[-1] else "%d–%d" % (years[0], years[-1])
                    suggest = "%s %s" % (span, title or strip_date(al.name))
                    notes.append("several folders: years first, or no date")
            if len(al.name) > LONG_NAME:
                notes.append("long (%d characters)" % len(al.name))
            if notes:
                self.names.append((al, folder_name, notes, suggest))


# --------------------------------------------------------------------------
# Report

EXTRA_CSS = """
table.list{border-collapse:collapse;background:#fff;border-radius:8px;width:100%;font-size:13px;margin:6px 0}
table.list th,table.list td{padding:5px 8px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
table.list th{font-weight:600;color:#555}
table.list td.n,table.sum td.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
table.list td.f{overflow-wrap:anywhere;min-width:160px}
table.list img{width:72px;height:54px;object-fit:cover;border-radius:4px;display:block}
.tag{display:inline-block;padding:0 6px;border-radius:9px;background:#ece7df;font-size:11px;margin:1px 2px;white-space:nowrap}
.ok{background:#dcefdc}.bad{background:#f6d9d3}.info{background:#e3ecf6}
.note{background:#fff;border-left:3px solid #b9ae9c;padding:8px 12px;margin:8px 0;border-radius:0 8px 8px 0}
h3 .muted,h4 .muted{font-weight:400}
h4{font-size:14px;margin:14px 0 6px}
a{color:#2d5f8a}
"""

STATUS_TEXT = {"complete": ("complete", "ok"), "missing": ("photos missing", "bad"),
               "selection": ("a selection", "info"), "rule": ("rule-based", "info"), "empty": ("empty", "bad"),
               "error": ("could not be read", "bad"), "others": ("other users' photos only", "info")}


class Report(object):
    def __init__(self, an, cfg, acfg):
        self.an, self.cfg, self.acfg = an, cfg, acfg
        self.p = []
        self.rows = []
        self.thumbs = pc.Thumbs(cfg.report_thumbnails)
        self.rel = an.rel

    def add(self, s):
        self.p.append(s)

    def csv(self, section, album, folder, name, finding, detail=""):
        self.rows.append([section, album, self.rel(folder) if folder else "", name, finding, detail])

    def img(self, path, fallback=True):
        uri = self.thumbs.src(path) if path else ""
        if uri:
            return '<img src="%s" alt="">' % uri
        return '<div class="noimg">no preview</div>' if fallback else ""

    def link(self, u):
        if not self.acfg.photos_link or u.fid is None:
            return ""
        space = "shared_space" if u.space == "shared" else "personal_space"
        return ' · <a href="%s/#/%s/folder/%s">open the folder in Synology Photos</a>' % (
            html.escape(self.acfg.photos_link, quote=True), space, html.escape(str(u.fid)))

    def table(self, head, rows, total=None):
        if not rows:
            return
        self.add('<div class="wide"><table class="list"><tr>%s</tr>' % "".join("<th>%s</th>" % h for h in head))
        for r in rows[:self.acfg.max_list]:
            self.add("<tr>%s</tr>" % "".join(r))
        self.add("</table></div>")
        n = total if total is not None else len(rows)
        if n > self.acfg.max_list:
            self.add('<p class="muted">… and %d more in albums.csv</p>' % (n - self.acfg.max_list))


def td(text, cls=""):
    return '<td%s>%s</td>' % (' class="%s"' % cls if cls else "", text)


def tag(text, cls=""):
    return '<span class="tag%s">%s</span>' % (" " + cls if cls else "", html.escape(text))


def build(an, cfg, acfg, notes, album_note, seconds, user):
    e = html.escape
    rep = Report(an, cfg, acfg)
    summary = []

    def share_tags(al):
        out = []
        if al.shared_with:
            out.append(tag("shared with " + ", ".join(al.shared_with), "ok"))
        elif al.shared:
            out.append(tag("shared" + (" (not with %s)" % ", ".join(acfg.shared_with) if acfg.shared_with else "")))
        if al.conditional:
            out.append(tag("conditional"))
        return "".join(out)

    rep.add('<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Album check</title><style>%s%s</style></head><body><main>' % (pc.CSS, EXTRA_CSS))
    rep.add("<h1>Albums in Synology Photos: what they hold</h1>")
    rep.add('<p class="muted">%s · %s · %s · albumcheck %s · %d min. Read-only: nothing was changed.</p>' % (
        e(dt.datetime.now().strftime("%Y-%m-%d %H:%M")), e(user), e(album_note), VERSION, round(seconds / 60.0)))
    for n in notes:
        rep.add('<div class="warn">%s</div>' % e(n))
    summary_at = len(rep.p)
    rep.add("")

    # ------------------------------------------------------------ 1. albums
    normal = an.normal
    n_shared = sum(1 for al in an.albums if al.shared_with)
    n_missing = [al for al in normal if al.status == "missing"]
    gap_total = sum(an.gap(al)[0] for al in n_missing)
    gap_added = sum(an.gap(al)[1] for al in n_missing)
    kinds = Counter(al.kind for al in an.albums)
    summary.append(("Albums", len(an.albums), "albums"))
    summary.append(("… made from one folder / bringing several folders together", "%d / %d" % (
        kinds["folder"], kinds["collection"]), "albums"))
    if kinds["conditional"]:
        summary.append(("… conditional (fill themselves by rules)", kinds["conditional"], "albums"))
    if acfg.shared_with:
        summary.append(("… shared with %s" % ", ".join(acfg.shared_with), n_shared, "albums"))
    summary.append(("Albums made from a folder that miss some of its photos", len(n_missing), "gaps"))
    summary.append(("… photos missing (of them moved into the folder after the album was made)", "%d (%d)" % (
        gap_total, gap_added), "gaps"))

    rep.add('<h2 id="albums">1. Your albums (%d)</h2>' % len(an.albums))
    rep.add('<p class="muted">\"Shows\" is the folder the album\'s photos are in (for an album that brings several '
            'folders together, how many). An album counts as made from a folder when it holds at least %d%% of '
            'the folder\'s photos, not counting photos moved into the folder after the album was made (by the '
            'cleanup scripts, or by hand: the file was moved later but is older). Such an album should hold all of '
            'them: \"photos missing\" lists the rest. An album with fewer is a selection, which is fine. A RAW and '
            'a JPEG (or a Live Photo) with the same name count as one photo. Photos another user (e.g. alice) added '
            'from her own space are counted, not checked.</p>' % round(acfg.whole * 100))
    order = {"missing": 0, "error": 1, "empty": 1, "complete": 2, "selection": 3, "others": 3, "rule": 4}
    rows = []
    for al in sorted(an.albums, key=lambda a: (order.get(a.status, 9), a.name.lower())):
        cover = al.cover
        if al.conditional:
            shows = e(al.condition) or '<span class="muted">rules not readable</span>'
        elif al.kind == "collection":
            shows = "%s: %s" % (plural(len(al.events), "folder"), "<br>".join(
                "%s <span class=\"muted\">(%d)</span>" % (e(an.rel(ev)), n) for ev, n in al.events.most_common(4)))
            if len(al.events) > 4:
                shows += "<br>…"
        elif al.uses:
            u = al.uses[0]
            shows = "%s <span class=\"muted\">· %d of %d</span>" % (e(an.rel(u.folder)), u.n_covered, u.n_stems)
            if len(al.uses) > 1:
                shows += ' <span class="muted">+ %s</span>' % plural(len(al.uses) - 1, "other folder")
        else:
            shows = ""
        for who, n in sorted(al.others.items()):
            shows += '%s<span class="muted">+ %d from %s\'s photos</span>' % ("<br>" if shows else "", n, e(who))
        if al.unplaced:
            shows += '%s<span class="muted">+ %d without a known place</span>' % ("<br>" if shows else "", al.unplaced)
        text, cls = STATUS_TEXT.get(al.status, (al.status, ""))
        if al.status == "missing":
            miss, added = an.gap(al)
            text = "%d missing%s" % (miss, " (%d moved in later)" % added if added else "")
        if al.kind == "phone backup":
            text += " · phone backup"
        status = tag(text, cls)
        if al.status == "missing":
            status = '<a href="#a%s">%s</a>' % (e(str(al.id)), status)
        if al.not_found:
            status += tag("%d not found on disk" % len(al.not_found), "bad")
        rows.append([td(rep.img(cover, False)), td("<b>%s</b> %s" % (e(al.name), share_tags(al)), "f"),
                     td(str(len(al.items)), "n"), td(shows, "f"), td(status)])
        rep.csv("album", al.name, al.main_event or (al.uses[0].folder if al.uses else ""), "",
                al.status, "%s; %d photos; shared with: %s" % (al.kind, len(al.items),
                                                               ", ".join(al.shared_with) or "-"))
    rep.table(["", "Album", "Photos", "Shows", "Status"], rows)

    if n_missing:
        rep.add('<h3 id="gaps">Photos missing from albums made from a folder (%s)</h3>' % plural(len(n_missing), "album"))
        rep.add('<p class="muted">Add them in Synology Photos: open the folder, select the photos, \"Add to album\". '
                'Or leave them out on purpose. \"Moved in by\" = the cleanup scripts put the photo into this folder '
                'after the album was made; \"by hand\" = the file was moved into the folder after the album was '
                'made, not by the scripts.</p>')
    for al in n_missing:
        miss, added = an.gap(al)
        rep.add('<details id="a%s"><summary><b>%s</b> · %d missing%s %s</summary>' % (
            e(str(al.id)), e(al.name), miss, " (%d moved in later)" % added if added else "",
            share_tags(al)))
        for u in al.uses:
            if not u.whole or not u.missing:
                continue
            rep.add('<h4>%s <span class="muted">· %d of %d in the album%s</span></h4>' % (
                e(an.rel(u.folder)), u.n_covered, u.n_stems, rep.link(u)))
            rep.add('<div class="grid">')
            shown = [(n, mv) for n, mv in u.miss_added] + [(n, None) for n in u.miss_other]
            for name, mv in shown[:12]:
                path = os.path.join(u.folder, name)
                why = mv.text(an.rel) if mv else "in the folder, not in the album"
                rep.add('<div class="card">%s<div style="margin-top:4px">%s</div><span class="muted">%s</span></div>'
                        % (rep.img(path), e(name), e(why)))
            rep.add("</div>")
            if len(shown) > 12:
                rep.add('<ul class="files">%s</ul>' % "".join("<li>%s</li>" % e(n) for n, _ in shown[12:acfg.max_list]))
            for name, mv in u.miss_added:
                rep.csv("missing from album", al.name, u.folder, name, "moved in after the album was made",
                        mv.text(an.rel))
            for name in u.miss_other:
                rep.csv("missing from album", al.name, u.folder, name, "in the folder, not in the album")
        rep.add("</details>")

    # album notes: selections that got new photos, phone-backup copies, not found
    extra_rows = []
    for al in normal:
        new_in = [(u, name, mv) for u in al.uses if not u.whole for name, mv in u.miss_added]
        if new_in:
            folders = OrderedDict((an.rel(u.folder), 1) for u, _, _ in new_in)
            extra_rows.append([td(e(al.name), "f"), td("<br>".join(e(k) for k in list(folders)[:4]) +
                                                       ("<br>…" if len(folders) > 4 else ""), "f"),
                               td("%s moved into %s after the album was made (%s); the album is a selection, so "
                                  "add any you want (list in albums.csv)" % (
                                      plural(len(new_in), "photo"), "its folder" if len(folders) == 1 else "its folders",
                                      ", ".join(sorted({"by hand" if isinstance(mv, HandMove) else "by the cleanup"
                                                        for _, _, mv in new_in}))))])
            for u, name, mv in new_in:
                rep.csv("selection album: new photos in its folder", al.name, u.folder, name,
                        "moved in after the album was made", mv.text(an.rel))
        if al.twins:
            folders = Counter(an.rel(os.path.dirname(f)) for _, f in al.twins)
            one = len(al.twins) == 1
            extra_rows.append([td(e(al.name), "f"), td("<br>".join(e(k) for k in folders), "f"),
                               td("%s in the album %s (MobileBackup) of %s in this folder; the album could show "
                                  "the folder %s instead" % (plural(len(al.twins), "photo"),
                                                             "is a phone-backup copy" if one else "are phone-backup copies",
                                                             "a photo" if one else "photos",
                                                             "copy" if one else "copies"))])
            for p, f in al.twins:
                rep.csv("phone-backup copy in album", al.name, os.path.dirname(p), os.path.basename(p),
                        "same photo in your folder", an.rel(f))
        elif al.in_backup and al.kind != "phone backup":
            extra_rows.append([td(e(al.name), "f"), td("MobileBackup", "f"),
                               td("%s in the album %s only in the phone backup" % (
                                   plural(al.in_backup, "photo"), "is" if al.in_backup == 1 else "are"))])
        if al.not_found:
            extra_rows.append([td(e(al.name), "f"), td(""), td(
                "%s in the album %s not found where Synology Photos says %s (e.g. %s)" % (
                    plural(len(al.not_found), "photo"), "was" if len(al.not_found) == 1 else "were",
                    "it is" if len(al.not_found) == 1 else "they are", e(an.rel(al.not_found[0].path))))])
            for it in al.not_found:
                rep.csv("album photo not found on disk", al.name, os.path.dirname(it.path), it.filename, "not found")
        if al.error:
            extra_rows.append([td(e(al.name), "f"), td(""), td(e("photos could not be listed: " + al.error))])
        if al.unplaced:
            extra_rows.append([td(e(al.name), "f"), td(""), td(
                "%s in the album: Synology Photos didn't say where %s (another user's photos? add that user to "
                "shared_with in the settings)" % (plural(al.unplaced, "photo"),
                                                   "it is" if al.unplaced == 1 else "they are"))])
    if extra_rows:
        rep.add("<h3>Worth a look</h3>")
        rep.table(["Album", "Folder", "Note"], extra_rows)

    # ------------------------------------------------------------ 2. left Synology Photos
    n_left = sum(len(v) for v in an.left_groups.values())
    n_left_videos = sum(1 for v in an.left_groups.values() for mv, _, _ in v if pc.kind_of(ext_of(mv.origin)) == "video")
    n_known = sum(1 for v in an.left_groups.values() for _, k, _ in v if k)
    n_prob = sum(1 for v in an.left_groups.values() for _, k, p in v if not k and p)
    summary.append(("Videos (and photos) moved out of Synology Photos by the cleanup", "%d (%d videos)" % (
        n_left, n_left_videos), "left"))
    summary.append(("… known to have been in an album / probably (album made from their folder)", "%d / %d" % (
        n_known, n_prob), "left"))
    summary.append(("Copies the cleanup took out (another copy stays, nothing lost)", len(an.copies), "copies"))
    rep.add('<h2 id="left">2. Moved out of Synology Photos (%d)</h2>' % n_left)
    rep.add('<p class="muted">Synology Photos only shows Photos and Shared Space, so a file that moved out also left '
            'its albums and On This Day. mediasort\'s clean split moved videos to the Videos folder on purpose '
            '(Synology Photos can\'t play many of them). \"Album\": known from the scan plans or the last album '
            'check; \"probably\" = the album was made from that folder. Copies that went to a holding folder are '
            'listed separately below.</p>')
    if not an.hist.ops:
        rep.add("<p>No undo journals of photocleanup, mediasort or videotidy found.</p>")
    for folder, entries in an.left_groups.items():
        known_names, probable_names = OrderedDict(), OrderedDict()
        for _, k, p in entries:
            for n in k:
                known_names[n] = 1
            for n in p:
                probable_names[n] = 1
        album_text = ""
        if known_names:
            album_text += " · album: " + ", ".join(e(n) for n in known_names)
        probable_only = [n for n in probable_names if n not in known_names]
        if probable_only:
            album_text += " · probably album: " + ", ".join(e(n) for n in probable_only)
        vids = sum(1 for mv, _, _ in entries if pc.kind_of(ext_of(mv.origin)) == "video")
        rep.add('<details><summary><b>%s</b> · %s%s%s</summary>' % (
            e(an.rel(folder)), plural(vids, "video") if vids == len(entries) else plural(len(entries), "file"),
            (" (%d videos)" % vids) if 0 < vids < len(entries) else "", album_text))
        rows = []
        for mv, known, probable in entries:
            there = mv.final if os.path.lexists(mv.final) else ""
            now = e(an.rel(mv.final)) if there else '<span class="muted">%s (no longer there)</span>' % e(an.rel(mv.final))
            alb = ", ".join(e(n) for n in known) if known else (
                ('<span class="muted">probably</span> ' + ", ".join(e(n) for n in probable)) if probable else "")
            rows.append([td(rep.img(mv.origin, False)), td(e(os.path.basename(mv.origin)), "f"), td(now, "f"),
                         td(e(mv.label())), td(alb, "f")])
            rep.csv("moved out of Synology Photos", "; ".join(known or probable), folder, os.path.basename(mv.origin),
                    "known album" if known else ("probably in album" if probable else "no album known"),
                    "now: %s (%s)" % (an.rel(mv.final), mv.label()))
        rep.table(["", "File", "Now", "Moved by", "Album"], rows)
        rep.add("</details>")

    if an.copies:
        per = OrderedDict()
        for mv in sorted(an.copies, key=lambda m: m.origin):
            c = per.setdefault(os.path.dirname(mv.origin), [0, 0, set()])
            c[0 if pc.kind_of(ext_of(mv.origin)) == "photo" else 1] += 1
            c[2].add(mv.label())
            rep.csv("copy taken out (another copy stays)", "", os.path.dirname(mv.origin),
                    os.path.basename(mv.origin), "copy in a holding folder", "now: %s (%s)" % (
                        an.rel(mv.final), mv.label()))
        rep.add('<h3 id="copies">Copies taken out: another copy stays (%d)</h3>' % len(an.copies))
        rep.add('<p class="muted">Duplicates the scripts moved to a holding folder: OneDrive conflict copies '
                '(\"-DESKTOP-3\", \" (1)\"), identical copies of videos that are in the Videos folder, and '
                'photocleanup\'s duplicates. The copy that stays is where it was (or in the Videos folder). '
                'Nothing is lost; the holding folders can be emptied later.</p>')
        rows = [[td(e(an.rel(f)), "f"), td(str(c[0]) if c[0] else "", "n"), td(str(c[1]) if c[1] else "", "n"),
                 td(e(", ".join(sorted(c[2]))))] for f, c in per.items()]
        rep.add('<details><summary>%s</summary>' % plural(len(per), "folder"))
        rep.table(["Folder", "Photos", "Videos", "Moved by"], rows)
        rep.add("</details>")

    # ------------------------------------------------------------ 3. moves inside Photos
    n_checked = len(an.followed) + len(an.lost)
    summary.append(("Moved inside Photos while in an album: album kept them / lost them", "%d / %d" % (
        len(an.followed), len(an.lost)), "moves"))
    rep.add('<h2 id="moves">3. Moved inside Photos: did the albums follow?</h2>')
    rep.add('<p class="muted">The scripts moved %s from one folder to another inside Photos (e.g. from Camera imports '
            'into your folders). For the ones that were in an album at the time (from the scan plans or the last album '
            'check), this checks whether the album still shows them at their new place.</p>'
            % plural(len(an.inside_moves), "photo"))
    if not n_checked:
        rep.add("<p>None of the moved photos is known to have been in an album. From now on each run of this check "
                "saves which photos are in which album, so the next moves can be checked.</p>")
    else:
        rep.add("<p><b>%d of %d</b> are still in their album at the new place.%s</p>" % (
            len(an.followed), n_checked, " So Synology Photos follows moves inside Photos." if not an.lost else ""))
        if an.lost:
            rep.add("<h3>Not in their album any more (%d)</h3>" % len(an.lost))
            rows = []
            for mv, gone in an.lost:
                rows.append([td(rep.img(mv.final, False)), td(e(an.rel(mv.final)), "f"),
                             td(e(an.rel(os.path.dirname(mv.origin))), "f"), td(e(", ".join(gone)), "f"),
                             td(e(mv.label()))])
                rep.csv("moved inside Photos, left its album", ", ".join(gone), os.path.dirname(mv.final),
                        os.path.basename(mv.final), "not in the album any more",
                        "was in %s (%s)" % (an.rel(os.path.dirname(mv.origin)), mv.label()))
            rep.table(["", "Now", "Was in", "Album", "Moved by"], rows)
    if an.followed:
        for mv in an.followed:
            rep.csv("moved inside Photos, album kept it", ", ".join(sorted(an.known[mv.origin])),
                    os.path.dirname(mv.final), os.path.basename(mv.final), "album followed", mv.label())

    # ------------------------------------------------------------ 4. since the last check
    rep.add('<h2 id="since">4. Since the last album check</h2>')
    if not an.prev:
        rep.add("<p>This is the first run: a snapshot of every album was saved. The next run lists what changed "
                "since (photos that left an album, new and deleted albums).</p>")
    else:
        rep.add('<p class="muted">Compared with the snapshot of %s.</p>' % e(fmt_time(an.prev["_time"])))
        summary.append(("Since the last check: photos that left an album", len(an.left_since), "since"))
        bits = []
        if an.new_albums:
            bits.append("new albums: %s" % ", ".join(e(al.name) for al in an.new_albums))
        if an.gone_albums:
            bits.append("deleted albums: %s" % ", ".join(e(str(a.get("name"))) for a in an.gone_albums))
        added = sum(an.added_since.values())
        if added:
            bits.append("%s added to albums" % plural(added, "photo"))
        rep.add("<p>%s</p>" % ("; ".join(bits) if bits else "No new or deleted albums."))
        if an.left_since:
            rows = []
            for al, p, how in an.left_since:
                rows.append([td(rep.img(p, False)), td(e(al.name), "f"), td(e(an.rel(p)), "f"), td(e(how), "f")])
                rep.csv("left an album since the last check", al.name, os.path.dirname(p), os.path.basename(p), how)
            rep.table(["", "Album", "Photo", "What happened"], rows)
        else:
            rep.add("<p>No photo left an album.</p>")

    # ------------------------------------------------------------ 5. folders
    st = Counter(an.event_status(v) for v in an.events.values())
    files_none = sum(v["files"] for v in an.events.values() if an.event_status(v) == "none")
    summary.append(("Your folders with an album / only a selection in one / none", "%d / %d / %d" % (
        st["album"], st["selection"], st["none"]), "folders"))
    if st["shared"]:
        summary.append(("Shared Space folders (shared as folders, no album needed)", st["shared"], "folders"))
    rep.add('<h2 id="folders">5. Your folders and their albums (%d folders)</h2>' % len(an.events))
    rep.add('<p class="muted">Top-level folders in Photos and Shared Space (MobileBackup and the sort folders left out). '
            '<span class="tag ok">album</span> an album holds the whole folder (or a conditional album takes it); '
            '<span class="tag info">selection</span> an album holds some of it; '
            '<span class="tag bad">no album</span> none yet: %s in such folders; '
            '<span class="tag">shared folder</span> a Shared Space folder, shared as a folder, so it needs no '
            'album.</p>' % plural(files_none, "photo"))
    by_decade = OrderedDict()
    for ev in sorted(an.events, key=lambda p: (lead_year(os.path.basename(p)) or 0, os.path.basename(p).lower()),
                     reverse=True):
        y = lead_year(os.path.basename(ev))
        by_decade.setdefault("%ds" % (y // 10 * 10) if y else "no year in the name", []).append(ev)
    for decade, evs in by_decade.items():
        c = Counter(an.event_status(an.events[ev]) for ev in evs)
        rep.add('<details><summary><b>%s</b> · %s · album %d · selection %d · <b>no album %d</b></summary>' % (
            e(decade), plural(len(evs), "folder"), c["album"], c["selection"], c["none"]))
        rows = []
        for ev in evs:
            v = an.events[ev]
            s = an.event_status(v)
            label = {"album": tag("album", "ok"), "selection": tag("selection", "info"),
                     "none": tag("no album", "bad"), "shared": tag("shared folder")}[s]
            albums = ["%s <span class=\"muted\">(%d)</span>" % (e(n), k) for n, k in v["albums"].items()]
            albums += ["%s <span class=\"muted\">(conditional)</span>" % e(n) for n in v["cond"]]
            rows.append([td(e(an.rel(ev)), "f"), td(str(v["files"]), "n"), td(label), td("<br>".join(albums), "f")])
            rep.csv("folder", "; ".join(list(v["albums"]) + v["cond"]), ev, "", s, "%d photos" % v["files"])
        rep.table(["Folder", "Photos", "", "Albums (photos from this folder)"], rows)
        rep.add("</details>")

    # ------------------------------------------------------------ 6. recurring titles
    summary.append(("Titles that come back in several folders (candidates for one album)", len(an.recurring),
                    "recurring"))
    rep.add('<h2 id="recurring">6. The same title in several folders (%d)</h2>' % len(an.recurring))
    rep.add('<p class="muted">Folders whose names share a title apart from the date, e.g. every visit to the same '
            'place. Candidates for one album that brings them together (the folders stay as they are). Each folder '
            'is listed once, under the most specific title it shares; \"also in\" counts folders that mention the '
            'title too but sit under a more specific one. \"Together in\" lists albums that already hold photos '
            'from at least two of them.</p>')
    rows = []
    for title, members, spanning, also in an.recurring:
        total = sum(an.events[m]["files"] for m in members)
        flist = "<br>".join("%s <span class=\"muted\">(%d)</span>" % (e(an.rel(m)), an.events[m]["files"])
                            for m in members[:12])
        if len(members) > 12:
            flist += "<br>… %d more" % (len(members) - 12)
        if also:
            flist += '<br><span class="muted">also in the names of %s</span>' % plural(also, "other folder")
        together = "<br>".join("%s <span class=\"muted\">(%d of %d folders)</span>" % (e(n), k, len(members))
                               for n, k in spanning.most_common(3)) or '<span class="muted">none yet</span>'
        rows.append([td("<b>%s</b>" % e(title), "f"), td(str(len(members)), "n"), td(str(total), "n"),
                     td(flist, "f"), td(together, "f")])
        rep.csv("same title in several folders", "; ".join(spanning), "", title,
                "%d folders, %d photos" % (len(members), total), "; ".join(an.rel(m) for m in members))
    rep.table(["Title", "Folders", "Photos", "Folders", "Together in"], rows)
    if not rows:
        rep.add("<p>None found.</p>")

    # ------------------------------------------------------------ 7. names
    summary.append(("Album names worth a look", len(an.names), "names"))
    rep.add('<h2 id="names">7. Album names (%d worth a look)</h2>' % len(an.names))
    rep.add('<p class="muted">Suggestion: an album made from one folder gets the folder\'s name, date first '
            '(\"2025-06 Lake Trip\"): one name in Photos, Videos and the album, sorted by date as text, and '
            'On This Day reads the date at the start of an album name. Albums that bring several folders together: '
            'the years first (\"2021–2025 Lake Cabin\") or no date at all. Shorter than %d characters '
            'keeps the name on the album tile. Rename in Synology Photos (album › ⋯ › Rename); sharing and photos stay.'
            '</p>' % LONG_NAME)
    rows = []
    for al, folder_name, notes, suggest in an.names:
        rows.append([td(e(al.name) + share_tags(al), "f"), td(e(al.kind)), td(e(folder_name), "f"),
                     td(e("; ".join(notes))), td("<b>%s</b>" % e(suggest) if suggest else "", "f")])
        rep.csv("album name", al.name, al.main_event or "", "", "; ".join(notes), suggest)
    rep.table(["Album", "Kind", "Folder", "Note", "Suggested name"], rows)
    if not rows:
        rep.add("<p>All album names follow the folder names.</p>")

    rep.add('<h2>Next step</h2><p>Nothing was changed. Fill the gaps in Synology Photos (or leave photos out on '
            'purpose), then run this check again: it compares with today\'s snapshot. Full list: '
            '<code>%s/%s/albums.csv</code>.</p>' % (e(cfg.work_folder), WORK_SUB))
    if rep.thumbs.used >= rep.thumbs.budget:
        rep.add('<p class="muted">Only the first %d previews are shown.</p>' % rep.thumbs.budget)
    rep.add("</main></body></html>")

    srows = ['<div class="wide"><table class="sum"><tr><th>Finding</th><th>Count</th></tr>']
    for label, n, anchor in summary:
        srows.append('<tr><td><a href="#%s">%s</a></td><td class="n">%s</td></tr>' % (anchor, e(label), e(str(n))))
    srows.append("</table></div>")
    rep.p[summary_at] = "".join(srows)
    lines = ["%s: %s" % (label, n) for label, n, _ in summary]
    return "".join(rep.p), rep.rows, lines


# --------------------------------------------------------------------------

def write_snapshot(folder, albums, user, keep):
    now = dt.datetime.now()
    snap = {"version": VERSION, "created": now.isoformat(timespec="seconds"), "user": user,
            "albums": [{"id": al.id, "name": al.name, "type": al.type, "shared_with": al.shared_with,
                        "items": sorted(it.path for it in al.items if it.path)} for al in albums]}
    path = os.path.join(folder, "snapshot-%s.json" % now.strftime("%Y%m%d-%H%M%S"))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=0)
    os.replace(tmp, path)
    for old in snapshots(folder)[:-keep]:
        try:
            os.remove(old)
        except OSError:
            pass
    return path


def shared_space_root(cfg, acfg, ctx):
    if acfg.shared_space and acfg.shared_space.lower() != "auto":
        p = acfg.shared_space
        return os.path.realpath(p) if os.path.isdir(p) else None
    for name in cfg.compare_also:
        if name.startswith("/") and os.path.isdir(name) and not os.path.islink(name):
            real = os.path.realpath(name)
            if not pc.inside(real, ctx.home) and not pc.inside(ctx.home, real):
                return real
    return None


def run(args, cfg, acfg):
    ctx = pc.setup(args, cfg)
    t0 = time.time()
    shared_root = shared_space_root(cfg, acfg, ctx)
    albums, notes, calls, other_roots = load_albums(cfg, acfg, args.user, ctx, shared_root)
    ctx.other_roots = other_roots
    dated = sum(1 for al in albums if al.created)
    album_note = "%s, %s, creation date known for %d (%d requests to Synology Photos)" % (
        plural(len(albums), "album"), plural(sum(len(al.items) for al in albums), "photo"), dated, calls)
    pc.log(album_note)
    with pc.AsUser(ctx.pw):
        os.makedirs(ctx.work, exist_ok=True)
        try:
            with pc.Lock(os.path.join(ctx.work, ".lock")):
                return check(args, ctx, cfg, acfg, albums, notes, album_note, shared_root, t0)
        finally:
            pc.write_log(ctx)


def check(args, ctx, cfg, acfg, albums, notes, album_note, shared_root, t0):
    work = os.path.join(ctx.work, WORK_SUB)
    os.makedirs(work, exist_ok=True)
    inv = Inventory(ctx, shared_root, [n for n in cfg.backup_folders if not n.startswith("/")],
                    [n for n in cfg.sort_folders if not n.startswith("/")], ctx.other_roots)
    pc.log("folders: %d with photos (Photos%s)" % (len(inv.files), ", Shared Space %s" % shared_root
                                                   if shared_root else ", no Shared Space"))
    hist = History(ctx.work)
    pc.log("journals: %s; %d moves" % (", ".join("%s %d" % kv for kv in sorted(hist.journals.items())) or "none",
                                        len(hist.ops)))
    known, twins, plan_notes = read_plans(ctx.work)
    for n in plan_notes:
        pc.log(n)
    snaps = snapshots(work)
    prev = read_snapshot(snaps[-1]) if snaps else None
    if prev:
        for a in prev.get("albums") or []:
            if str(a.get("type", "normal")) == "condition":
                continue
            for p in a.get("items") or []:
                known[p].add(str(a.get("name")))
    an = Analysis(ctx, acfg, albums, inv, hist, known, twins, prev)
    an.run()
    page, rows, lines = build(an, cfg, acfg, notes, album_note, time.time() - t0, args.user)
    with open(os.path.join(work, "report.html"), "w", encoding="utf-8") as f:
        f.write(page)
    with open(os.path.join(work, "albums.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["section", "album", "folder", "file", "finding", "detail"])
        w.writerows(rows)
    snap = write_snapshot(work, albums, args.user, acfg.keep)
    for line in lines:
        pc.log(line)
    pc.log("snapshot: %s" % snap)
    pc.log("report: %s (took %d min)" % (os.path.join(work, "report.html"), round((time.time() - t0) / 60.0)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only check of your albums in Synology Photos")
    ap.add_argument("--user", required=True, help="DSM user name, e.g. alice")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (default: photocleanup.conf)")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("albumcheck %s --user %s (photocleanup %s)" % (VERSION, args.user, pc.VERSION))
    try:
        have = tuple(int(x) for x in re.findall(r"\d+", pc.VERSION)[:2])
        if have < NEEDS_PHOTOCLEANUP:
            raise pc.ConfigError("photocleanup.py %s is too old, %d.%d or later is needed" % (
                (pc.VERSION,) + NEEDS_PHOTOCLEANUP))
        cfg = pc.Config(args.config)
        acfg = AlbumConfig(args.config)
        return run(args, cfg, acfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
