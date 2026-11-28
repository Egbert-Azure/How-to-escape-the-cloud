#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sanitycheck.py 1.2.1 - a read-only check of the photo library after the big
cleanup: what is there twice, what is out of place, what is left over.

It reads your Photos, the other user's Photos ([albums] shared_with, e.g.
alice's), the Shared Space, all albums (yours and hers) and the undo journals
of the cleanup scripts, and lists:

  Same photo twice   identical files in two folders (both homes, one home,
                     your Photos and the Shared Space), album photos that are
                     a copy of a phone backup photo, leftovers in sort folders
  Albums             the same photo twice in one album; photos from outside
                     the event (other dates, taken at home during a trip);
                     an album whose date differs from its folder's (the
                     title is yours); photos of other
                     folders in an album made from one folder; empty albums,
                     two albums of one name, names over 40 characters
  Folders            one event under two names (overlapping days); names
                     against the folder rules; photos far from
                     their folder's days or taken at home during a trip; empty
                     folders; files not owned by the home's user
  Leftovers          sort folders that came back (PhotoLibrary), holding
                     folders (size, age), journals that can still be undone

Each finding says where it came from when a journal knows (script and run)
and what fixes it. Nothing is changed anywhere: it writes only
PhotoCleanup/SanityCheck/ in your home (report.html, findings.json,
sanitycheck.log).

  sanitycheck.py --user bob

Run it from DSM's Task Scheduler as root: it reads both homes. Needs
photocleanup.py (1.7.6 or later), crosscheck.py and albumcheck.py in the same
folder and uses their settings file; the other user's settings
(photocleanup-<name>.conf, e.g. photocleanup-alice.conf) are read for her sort
folders if the file is there. Only the Python 3.8 standard library is used.
1.0.1 (1 Oct 2026, after the first run on the NAS): files of another owner as
one line per owner (admin-owned files are fine on DSM); albums compared with
their folder by date only; theme folders (photos over more than half a year),
folders without a date and photos inside the dates a folder's name stands for
no longer count as strays or overlaps; home photos in Shared Space folders
(visitors) are no trip strays; Lightroom catalogs and phone backups left out
of the empty folders; holding folders of videotidy, mediasort and dedupe.
1.1.0 (2 Oct 2026): every file in every holding folder is
looked up in Photos, Videos (both homes), the Shared Space and the shared
folder video: the same file byte for byte, or the same photo (same second and
camera, the same name, picture data or camera preview) at the same size or
larger. A holding folder "can go" when each of its files has one, or is junk
by your rules (WhatsApp, empty files, the Lightroom conflict copies, camera
sidecar files); the files without one are listed by name.
1.1.1 (2 Oct 2026): a copy also counts when it has the same name (copy marks,
"Kopie", OneDrive's computer names left out) and the same picture data, so
only the date or other details inside differ (the date-fix backups, the
Olympus photos whose date the handover corrected); or the same name or second
and the same look in the thumbnails (a re-saved or renamed copy). Windows
Phone caches (Cache.mxc3, .tnl) count as junk. Each file without a copy is
shown with its thumbnail and the nearest photo found.
1.1.2 (2 Oct 2026): photos without a preview
inside (Lumia "Pro" photos, webcam pictures) are compared by the picture
itself (read without an image library), with a grey preview in the report;
sizes of both photos in each line; a copy only in a recycle bin (#recycle)
is named as such.
1.1.3 (2 Oct 2026): orient.py's journals and holding folder
(PhotoCleanup/Orient) are listed like the other scripts'.
1.2.0 (3 Oct 2026): a verdict
at the top: Ready, or what is still open per check. What was decided (the
"accept:" lines in sanity-decisions-<user>.txt next to this script) is listed
under "Decided", one line each, not as open; a decided count of photos far
from their event that grows is open again. Albums of the collection folders
there ("collection:") may hold photos of other folders and carry their own
dates. Two versions of one photo in an album count only when they look alike
in Synology Photos' thumbnails (another frame or a crop is no double). No
longer findings: "a trip gets the month" (day names are fine), the
undo journals and the admin-owned files (one line each, for information).
sanityfix.py's journals and holding folder are listed like the others'.

Egbert H. Schroeer. MIT license, see LICENSE.
"""

import argparse
import datetime as dt
import glob
import grp
import hashlib
import html
import json
import os
import pwd
import re
import sys
import time
from collections import Counter, OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import crosscheck as xc
    import albumcheck as ac
except ImportError:
    sys.stderr.write("sanitycheck.py needs photocleanup.py, crosscheck.py and albumcheck.py in the same folder (%s)\n"
                     % SCRIPT_DIR)
    sys.exit(1)
pc = xc.pc

__author__ = "Egbert H. Schroeer"
VERSION = "1.2.1"
NEEDS_PHOTOCLEANUP = (1, 7, 6)
WORK_SUB = "SanityCheck"
GAP_DAYS = 14            # photos more than this many days apart are separate stretches
STRAY_MAX = 3            # a stretch of at most this many photos (or a tenth) apart from the main one: strays
NEAR_DAYS = 3            # a folder's name date may be this many days off its photos
THEME_DAYS = 180         # a folder whose photos span more than this is a theme, not one event
NAME_MAX = 40            # album names: the phone cuts off longer ones
SAME_PLACE_KM = 50
FAR_KM = 300
MAX_CARDS = 60           # cards (with previews) per list; the rest as plain lines
MAX_LINES = 400          # findings per section in the report (all of them in findings.json)
MAX_DETAILS = 30         # lines per finding
FULL_DECODE_MAX = 30 << 20   # photos without a preview inside are read whole up to this size
LOOK_SAME_HOLD = 0.85    # thumbnails from two sources (camera preview, Synology Photos) as alike as one picture
MAX_HOLD_ROWS = 300      # files without a copy shown (with thumbnails) per holding folder
QUICK_BYTES = 1 << 16
RUN_RE = re.compile(r"^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)(?:-\d+)?$")
WORK_SCRIPTS = OrderedDict([("", "photocleanup"), ("handover", "handover"), ("join", "joinfolders"),
                            ("albumpairs", "albumpairs"), ("phoneswap", "phoneswap"), ("sharedcheck", "sharedcheck"),
                            ("albumtool", "albumtool"), ("videotidy", "videotidy"), ("mediasort", "mediasort"),
                            ("dedupe", "dedupe"), ("orient", "orient"), ("sanityfix", "sanityfix")])
LIGHTROOM_SUFFIXES = (".lrdata", ".lrcat-data", ".lrlibrary")
WHATSAPP_RE = re.compile(r"^(IMG|VID|AUD|PTT|STK|DOC)-\d{8}-WA\d+", re.I)
SIDECAR_EXT = {".thm", ".modd", ".moff", ".xmp", ".lrv", ".ini", ".db", ".aae", ".xml", ".cpi", ".bdm", ".mpl",
               ".bnp", ".inp", ".int", ".ds_store", ".mxc3", ".tnl"}
LOOSE_PREFIX_RE = re.compile(r"^(kopie von |copy of )|^[a-z0-9_\-]+ - (?=[a-z]+_?\d)", re.I)
LOOSE_SUFFIX_RE = re.compile(r"([ _]*-?[ _]*(kopie|copy)( \(?\d+\)?)?|\(\d+\)| \d{1,2})+$", re.I)


def grey_png(bm, width=160):
    """A small grey PNG (data URI) from a photo's 8x8-block brightness: a preview for the report when the
    photo has none inside."""
    import base64
    import struct
    import zlib
    bw, bh, vals = bm
    step = max(1, -(-bw // width))
    w, h = max(1, bw // step), max(1, bh // step)
    rows = []
    for y in range(h):
        row = bytearray()
        for x in range(w):
            v = vals[(y * step) * bw + x * step]
            row.append(0 if v < 0 else 255 if v > 255 else int(v))
        rows.append(b"\x00" + bytes(row))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b"")
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def loose_name(path):
    """The name without copy marks, "Kopie", OneDrive's computer names and the extension: "LAPTOP -
    WIN_20140602_190043", "P1010005-DESKTOP-3", "WP_..._Pro (2)", "Kopie von DSCN1154" -> the plain name."""
    b = pc.base_name(path)
    prev = None
    while b != prev:
        prev = b
        b = LOOSE_SUFFIX_RE.sub("", LOOSE_PREFIX_RE.sub("", b)).strip()
    return b.lower()
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


# --------------------------------------------------------------------------
# Small helpers

def plural(n, one, many=None):
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def fmt_day(d):
    return "%d %s %d" % (d.day, MONTHS[d.month - 1], d.year)


def fmt_range(lo, hi):
    if lo == hi:
        return fmt_day(lo)
    if (lo.year, lo.month) == (hi.year, hi.month):
        return "%d–%d %s %d" % (lo.day, hi.day, MONTHS[lo.month - 1], lo.year)
    if lo.year == hi.year:
        return "%d %s – %d %s %d" % (lo.day, MONTHS[lo.month - 1], hi.day, MONTHS[hi.month - 1], hi.year)
    return "%s – %s" % (fmt_day(lo), fmt_day(hi))


def norm(name):
    return ac.norm_name(name)


def month_end(y, m):
    return (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1))


def named_range(name):
    """(first, last) day a folder or album name stands for, None without a month or day."""
    fd = pc.folder_date(name)
    if not fd or fd[0] not in ("month", "day"):
        return None
    kind, y, _, m, d = fd
    if kind == "day":
        day = dt.date(y, m, d)
        return day, day
    return dt.date(y, m, 1), month_end(y, m)


def name_span(name):
    """(first, last) day a name stands for, also for a year or years ('1994 …', '2020-2023 …',
    '2020–2023 …'); None without a date."""
    fd = pc.folder_date(name.replace("–", "-"))
    if not fd:
        return None
    kind, y1, y2, m, d = fd
    if kind == "day":
        return dt.date(y1, m, d), dt.date(y1, m, d)
    if kind == "month":
        return dt.date(y1, m, 1), month_end(y1, m)
    return dt.date(y1, 1, 1), dt.date(y2, 12, 31)


def same_date(album, folder):
    """False if the album's name starts with a date the folder's name doesn't have (compared at the
    album's precision: '2025-04 …' fits a folder '2025-04-19 …'); True otherwise, also without dates."""
    a = pc.folder_date(album.replace("–", "-"))
    f = pc.folder_date(ac.tidy_folder_name(folder).replace("–", "-"))
    if not a or not f:
        return True
    ak, ay1, ay2, am, ad = a
    fk, fy1, fy2, fm, fd_ = f
    if ak == "years" or fk == "years":
        return (ay1, ay2) == (fy1, fy2)
    if ay1 != fy1:
        return False
    if ak == "year" or fk == "year":
        return True
    if am != fm:
        return False
    return ak != "day" or fk != "day" or ad == fd_


def is_lightroom(rel):
    """A Lightroom catalog inside Photos: the top folder 'Lightroom' or a catalog's package folder."""
    parts = rel.split("/")
    return parts[0].lower() == "lightroom" or any(part.lower().endswith(LIGHTROOM_SUFFIXES) for part in parts)


def title_of(name):
    m = ac.LEAD_DATE_RE.match(name)
    return (name[m.end():] if m else name).strip(" -–_:")


def home_month(name, home_name):
    """'2025-08 Springfield': a month around home (not a trip)."""
    fd = pc.folder_date(name)
    return bool(fd and fd[0] == "month" and home_name and norm(title_of(name)) == norm(home_name))


def run_time(run_id):
    m = RUN_RE.match(run_id or "")
    if not m:
        return None
    try:
        return dt.datetime(*[int(x) for x in m.groups()])
    except ValueError:
        return None


def fmt_run(run_id):
    t = run_time(run_id)
    return "%s %s" % (fmt_day(t.date()), t.strftime("%H:%M")) if t else run_id


# --------------------------------------------------------------------------
# What is where

class Home(object):
    def __init__(self, user, pw, home, photos, cfg, sort_folders):
        self.user, self.pw, self.home, self.photos = user, pw, home, photos
        self.work = os.path.join(home, cfg.work_folder)
        self.cache = pc.Cache(os.path.join(self.work, "cache.json"))      # read only, never saved
        self.sort_folders = sort_folders
        phone = {"mobilebackup"} | {os.path.basename(x.rstrip("/")).lower() for x in cfg.backup_folders}
        sort = {os.path.basename(x.rstrip("/")).lower() for x in sort_folders}
        self.side = {}               # top folder in Photos -> "phone" | "upload" | "sort"
        try:
            names = sorted(os.listdir(photos))
        except OSError:
            names = []
        for n in names:
            low = n.lower()
            if low in phone:
                self.side[os.path.join(photos, n)] = "phone"
            elif low == "photolibrary":
                self.side[os.path.join(photos, n)] = "upload"
            elif low in sort:
                self.side[os.path.join(photos, n)] = "sort"


class F(object):
    """A file: where it is, whose it is, what kind of place."""
    __slots__ = ("path", "rec", "who", "place", "top", "home")

    def __init__(self, path, rec, who, place, top, home):
        self.path, self.rec, self.who, self.place, self.top, self.home = path, rec, who, place, top, home

    @property
    def media(self):
        return self.rec.get("k") in ("photo", "video")

    def day(self):
        return pc.day_of(self.rec) if self.rec.get("ds") in ("exif", "meta") else None


def top_of(path, root):
    rel = os.path.relpath(path, root)
    if rel.startswith("..") or "/" not in rel:
        return None
    return os.path.join(root, rel.split("/")[0])


def collect(h, label):
    out = []
    for path, st in pc.walk_files(h.photos):
        rec = h.cache.lookup(path, st)
        top = top_of(path, h.photos)
        place = "loose" if top is None else h.side.get(top, "folder")
        out.append(F(path, rec, label, place, top, h))
    return out


def collect_shared(root, cache):
    out = []
    for path, st in pc.walk_files(root):
        out.append(F(path, cache.lookup(path, st), "Shared Space", "shared", top_of(path, root), None))
    return out


class Hasher(object):
    def __init__(self):
        self.quick_ = {}
        self.full = {}
        self.bytes = 0
        self.files = 0

    def quick(self, f):
        if f.path not in self.quick_:
            try:
                with open(f.path, "rb") as fh:
                    data = fh.read(QUICK_BYTES)
                self.quick_[f.path] = hashlib.sha1(data).hexdigest()
                self.bytes += len(data)
            except OSError:
                self.quick_[f.path] = "?" + f.path
        return self.quick_[f.path]

    def sha1(self, f):
        if f.path not in self.full:
            if f.rec.get("sh"):
                self.full[f.path] = f.rec["sh"]
            elif f.rec["s"] <= QUICK_BYTES:
                self.full[f.path] = "q" + self.quick(f)
            else:
                try:
                    self.full[f.path] = pc.file_sha1(f.path)
                    self.bytes += f.rec["s"]
                    self.files += 1
                except OSError:
                    self.full[f.path] = "?" + f.path
        return self.full[f.path]

    def groups(self, files):
        """Lists of byte-identical files (two or more)."""
        by_size = defaultdict(list)
        for f in files:
            if f.media and f.rec.get("s"):
                by_size[f.rec["s"]].append(f)
        out = []
        for fs in by_size.values():
            if len(fs) < 2:
                continue
            q = defaultdict(list)
            for f in fs:
                q[self.quick(f)].append(f)
            for qs in q.values():
                if len(qs) < 2:
                    continue
                full = defaultdict(list)
                for f in qs:
                    full[self.sha1(f)].append(f)
                out.extend(g for k, g in full.items() if len(g) > 1 and not k.startswith("?"))
        return out


# --------------------------------------------------------------------------
# Journals: where a file came from; holding folders; what can be undone

class Journals(object):
    def __init__(self, homes):
        self.origin = {}             # path -> (script, run id, user, source path)
        self.active = []             # (home, script, path, run id, ops Counter, n)
        self.undone = set()          # run ids
        self.runs = set()            # run ids with a journal that can still be undone
        self.holding = []            # (home, script, path, run id)
        for h in homes:
            if not os.path.isdir(h.work):
                continue
            dirs = [("", h.work)]
            for n in sorted(os.listdir(h.work)):
                p = os.path.join(h.work, n)
                if os.path.isdir(p) and not os.path.islink(p) and n.lower() in WORK_SCRIPTS and n:
                    dirs.append((n.lower(), p))
            for key, d in dirs:
                script = WORK_SCRIPTS[key]
                for jp in glob.glob(os.path.join(d, "journal-*.undone")):
                    self.undone.add(os.path.basename(jp)[len("journal-"):-len(".undone")])
                for jp in sorted(glob.glob(os.path.join(d, "journal-*.jsonl")), key=pc.journal_order):
                    run_id = os.path.basename(jp)[len("journal-"):-len(".jsonl")]
                    ops = Counter()
                    try:
                        with open(jp, encoding="utf-8") as fh:
                            for line in fh:
                                if not line.strip():
                                    continue
                                try:
                                    op = json.loads(line)
                                except ValueError:
                                    continue
                                ops[op.get("op") or "?"] += 1
                                dst = op.get("dst") or op.get("dest") or op.get("target")
                                if isinstance(dst, str):
                                    self.origin[dst] = (script, run_id, h.user, op.get("src") or op.get("backup") or "")
                    except OSError:
                        continue
                    self.active.append((h, script, jp, run_id, ops, sum(ops.values())))
                    self.runs.add(run_id)
                hold = os.path.join(d, "holding")
                if os.path.isdir(hold):
                    for n in sorted(os.listdir(hold)):
                        p = os.path.join(hold, n)
                        if os.path.isdir(p) and not os.path.islink(p):
                            self.holding.append((h, script, p, n))


# --------------------------------------------------------------------------
# Days and places of a set of photos

def stretches(files):
    """[[(day, F), ...], ...]: the dated photos, split where they are more than GAP_DAYS apart."""
    dated = sorted(((f.day(), f) for f in files if f.day()), key=lambda x: (x[0], x[1].path))
    out = []
    for d, f in dated:
        if out and (d - out[-1][-1][0]).days <= GAP_DAYS:
            out[-1].append((d, f))
        else:
            out.append([(d, f)])
    return out


def main_and_strays(files):
    """(main stretch (first, last, n), [(F, days off)]) - strays only when the main stretch clearly
    holds most photos (two thirds) and the others are few."""
    parts = stretches(files)
    if not parts:
        return None, []
    total = sum(len(p) for p in parts)
    main = max(parts, key=lambda p: (len(p), p[-1][0]))
    lo, hi = main[0][0], main[-1][0]
    strays = []
    if len(main) * 3 >= total * 2:
        for p in parts:
            if p is main or len(p) > max(STRAY_MAX, total // 10):
                continue
            for d, f in p:
                strays.append((f, (lo - d).days if d < lo else (d - hi).days))
    return (lo, hi, len(main)), strays


def inside_span(day, span):
    return bool(day and span and span[0] - dt.timedelta(days=NEAR_DAYS) <= day <= span[1] + dt.timedelta(
        days=NEAR_DAYS))


def is_theme(name, mainst):
    """A folder without a date, over years, or whose photos span more than half a year: no single event."""
    fd = pc.folder_date(name.replace("–", "-"))
    return fd is None or fd[0] == "years" or bool(mainst and (mainst[1] - mainst[0]).days > THEME_DAYS)


def at_home(f, cfg):
    return pc.side_of(f.rec, cfg) == "home"


def home_on_trip(files, cfg):
    """Photos taken at home (GPS) before or after the days away of a trip."""
    away = [f for f in files if pc.side_of(f.rec, cfg) == "away" and f.day()]
    gps = [f for f in files if pc.side_of(f.rec, cfg) is not None]
    if len(away) < 3 or len(away) * 10 < len(gps) * 7:
        return []
    first, last = min(f.day() for f in away), max(f.day() for f in away)
    out = []
    for f in files:
        d = f.day()
        if d and at_home(f, cfg) and ((first - d).days > 1 or (d - last).days > 1):
            out.append(f)
    return out


def places(fa, fb, lo, hi):
    """(share of the photos of one folder taken within SAME_PLACE_KM of the other's, on the common
    days (the larger of both ways), smallest distance in km), from GPS; (None, None) without GPS."""
    def pts(fs):
        out = [(f.rec["lat"], f.rec["lon"]) for f in fs
               if "lat" in f.rec and "lon" in f.rec and f.day() and lo <= f.day() <= hi]
        step = max(1, len(out) // 150)
        return out[::step]
    pa, pb = pts(fa), pts(fb)
    if not pa or not pb:
        return None, None
    dmin, near_a, near_b = None, 0, set()
    for i, x in enumerate(pa):
        close = False
        for j, y in enumerate(pb):
            d = pc.distance_km(x[0], x[1], y[0], y[1])
            dmin = d if dmin is None or d < dmin else dmin
            if d <= SAME_PLACE_KM:
                close = True
                near_b.add(j)
        near_a += close
    return max(near_a / float(len(pa)), len(near_b) / float(len(pb))), dmin


# --------------------------------------------------------------------------
# The checks

class Finding(object):
    """One finding. files: what it is about (previews, origin); details: [(F, text)] lines instead of the
    plain file list (e.g. one line per photo with its copies, or with its own reason)."""

    def __init__(self, section, kind, text, files=(), fix="", note="", details=None, key=None):
        self.section, self.kind, self.text, self.files, self.fix, self.note = section, kind, text, list(files), fix, note
        self.details = details
        self.key = key              # what an "accept:" line names: ("stray", folder), ("name", folder) …
        self.decided = ""           # the decision's why, when an "accept:" line covers it


class Check(object):
    def __init__(self, cfg, acfg, me, others, shared_root, journals, albums):
        self.cfg, self.acfg, self.me, self.others = cfg, acfg, me, others
        self.homes = [me] + others
        self.shared_root, self.journals, self.albums = shared_root, journals, albums
        self.files = []
        self.found = []
        self.in_albums = defaultdict(list)       # path -> ["name (bob's)"]
        self.hasher = Hasher()
        self.strays = set()
        self.looks = None
        self.collections = set()     # collection folders (sanity decisions): their albums hold other folders' photos
        self.infos = []              # lines for information, not findings
        self.holding_near = {}
        self.holding_preview = {}

    def add(self, *a, **k):
        self.found.append(Finding(*a, **k))

    def whose(self, user):
        return "your" if user == self.me.user else "%s's" % user

    def rel(self, path):
        if self.shared_root and pc.inside(path, self.shared_root):
            return "Shared Space/" + os.path.relpath(path, self.shared_root)
        for h in self.homes:
            if pc.inside(path, h.home):
                r = os.path.relpath(path, h.home)
                return r if h is self.me else "%s: %s" % (h.user, r)
        return path

    def origin(self, path):
        o = self.journals.origin.get(path)
        if not o:
            return ""
        script, run_id, _user, src = o
        text = "came here with %s, %s" % (script, fmt_run(run_id))
        if src and isinstance(src, str):
            text += " (from %s)" % self.rel(os.path.dirname(src) if os.path.basename(src) ==
                                            os.path.basename(path) else src)
        return text

    # ---- albums
    def album_index(self):
        for owner, al in self.albums:
            label = "“%s” (%s album)" % (al.name, self.whose(owner))
            for it in al.items:
                if it.path:
                    self.in_albums[it.path].append(label)

    # ---- same photo twice
    def where(self, top):
        """'your “2017-08-21 Eclipse”', 'alice's “…”', 'the Shared Space “…”'."""
        if self.shared_root and pc.inside(top, self.shared_root):
            return "the Shared Space “%s”" % os.path.basename(top)
        for h in self.homes:
            if pc.inside(top, h.photos):
                return "%s “%s”" % (self.whose(h.user), os.path.relpath(top, h.photos))
        return self.rel(top)

    def duplicates(self, by_path):
        groups = self.hasher.groups(self.files)
        info = Counter()
        found = OrderedDict()          # (kind, folders) -> [group]
        for g in sorted(groups, key=lambda g: sorted(f.path for f in g)):
            folders = [f for f in g if f.place in ("folder", "loose")]
            shared = [f for f in g if f.place == "shared"]
            phone = [f for f in g if f.place == "phone"]
            sort = [f for f in g if f.place in ("sort", "upload")]
            people = {f.who for f in folders}
            g = sorted(g, key=lambda f: (f.place in ("phone", "sort", "upload"), f.who != self.me.user, f.path))
            tops = tuple(sorted({f.top or os.path.dirname(f.path) for f in folders + shared}))
            if sort and (folders or shared or phone):
                g = sort + [f for f in g if f not in sort]
                found.setdefault(("sort", tuple(sorted({f.top for f in sort}))), []).append(g)
            elif len(people) > 1:
                found.setdefault(("both", tops), []).append(g)
            elif shared and folders:
                found.setdefault(("shared", tops), []).append(g)
            elif len(folders) + len(shared) > 1:
                found.setdefault(("twice", tops), []).append(g)
            elif folders and phone and {f.who for f in phone} & people:
                albummed = [f for f in folders if self.in_albums.get(f.path)]
                if albummed:
                    found.setdefault(("phonecopy", tops), []).append(g)
                else:
                    info["folder copy of a phone backup photo, not in an album"] += 1
            elif phone and folders:
                info["phone backup photo of one of you, also in the other's folder"] += 1
            elif len(phone) > 1:
                info["twice in a phone backup"] += 1
            else:
                info["other"] += 1
        order = {"phonecopy": 0, "both": 1, "twice": 2, "shared": 3, "sort": 4}
        for (kind, tops), gs in sorted(found.items(), key=lambda kv: (order[kv[0][0]], -len(kv[1]), kv[0][1])):
            n = len(gs)
            names = " and ".join(self.where(t) for t in tops) if len(tops) > 1 else (
                self.where(tops[0]) if tops else "")
            if kind == "sort":
                text = "%s in %s, already elsewhere" % (plural(n, "photo"), names)
                fix = "The owner's Photo cleanup run (scan, apply) takes the sort-folder copies out."
            elif kind == "both":
                text = "%s in both %s" % (plural(n, "identical photo"), names)
                fix = "Keep both if each of you should have them. Otherwise: joinfolders ([join folders]) for a " \
                      "whole folder of hers into yours, or remove one copy by hand."
            elif kind == "shared":
                text = "%s in %s" % (plural(n, "identical photo"), names)
                fix = "Shared check (sharedcheck) makes a Shared Space folder and its twin one."
            elif kind == "twice":
                text = ("%s twice in %s" % (plural(n, "photo"), names)) if len(tops) == 1 else \
                    "%s in %s" % (plural(n, "identical photo"), names)
                fix = "Keep the copy in the right event, remove the other (File Station: to the holding folder, " \
                      "or delete)."
            else:
                hers = gs[0][0].who != self.me.user
                text = "%s in %s %s %s phone backup" % (
                    plural(n, "album photo"), names, "is a copy of a photo in" if n == 1 else
                    "are copies of photos in", "her" if hers else "your")
                fix = ("Phone swap (phoneswap): the phone originals go into the albums, the copies to her holding "
                       "folder.") if hers else ("Your Photo cleanup run takes the MobileBackup copies out (it keeps "
                                                "the ones in the folder and their albums).")
            details = [(g[0], "= " + " = ".join(self.rel(x.path) for x in g[1:])) for g in gs]
            key = ("twice",) + tuple(sorted({norm(os.path.basename(t)) for t in tops})) if kind in (
                "twice", "shared", "both") else None
            self.add("dups", kind, text, [g[0] for g in gs], fix=fix, details=details, key=key)
        return groups, info

    def album_duplicates(self, by_path):
        for owner, al in self.albums:
            fs = [by_path[it.path] for it in al.items if it.path in by_path]
            same = self.hasher.groups(fs)
            if same:
                phone = any(f.place == "phone" for g in same for f in g)
                hers = any(f.who != self.me.user for g in same for f in g)
                self.add("albumdups", "same", "“%s” (%s album) holds %s twice" % (
                    al.name, self.whose(owner), plural(len(same), "photo")), [g[0] for g in same], key=("album", norm(al.name)),
                    details=[(g[0], "= " + " = ".join(self.rel(x.path) for x in g[1:])) for g in same],
                    fix="Phone swap (phoneswap) takes the folder copies out." if phone and hers else
                    "Remove one of each from the album in Synology Photos.")
            # other versions of one moment (an edit, a re-saved copy) next to each other
            shots = defaultdict(list)
            for f in fs:
                k = pc.shot_key(f.rec)
                if k:
                    shots[k].append(f)
            versions = []
            for k, g in shots.items():
                if len(g) < 2 or len({self.hasher.sha1(f) for f in g}) < len(g):
                    continue
                es = [pc.Entry(f.path, f.rec) for f in g]
                if all(pc.clearly_same(es[0], e) for e in es[1:]) and self.look_alike(g):
                    versions.append(g)
            if versions:
                self.add("albumdups", "versions", "“%s” (%s album) holds %s in two versions" % (
                    al.name, self.whose(owner), plural(len(versions), "photo")), [g[0] for g in versions],
                    key=("album", norm(al.name)),
                    details=[(g[0], "and " + " and ".join(self.rel(x.path) for x in g[1:])) for g in versions],
                    fix="Keep the better one in the album (remove the other in Synology Photos).")

    def look_alike(self, g):
        """Two versions look alike in Synology Photos' thumbnails (an edit, a re-saved copy), not another frame,
        a crop or turned (dedupe's comparison; without dedupe.py: True)."""
        if self.looks is None:
            try:
                import dedupe
                self.looks = dedupe.Looks()
            except Exception:
                self.looks = False
        if not self.looks:
            return True
        a = g[0]
        for b in g[1:]:
            why = self.looks.why_not(a.path, a.rec, b.path, b.rec)
            if why and not why.startswith(("brighter", "no thumbnail")):
                return False
        return True

    # ---- albums: contents and names
    def album_checks(self, by_path, tops, known):
        names = Counter(norm(al.name) for _, al in self.albums)
        cfg = self.cfg
        for owner, al in self.albums:
            label = "“%s” (%s album)" % (al.name, self.whose(owner))
            fs = [by_path[it.path] for it in al.items if it.path in by_path]
            akey = ("album", norm(al.name))
            if not al.items and not al.conditional:
                self.add("albums", "empty", "%s is empty" % label, fix="Delete it in Synology Photos.", key=akey)
            if names[norm(al.name)] > 1:
                self.add("albums", "samename", "%s: another album has the same name" % label,
                         fix="Merge or rename them in Synology Photos.", key=akey)
            if len(al.name) > NAME_MAX:
                self.add("albums", "long", "%s: %d characters (the phone cuts off names over about %d)" % (
                    label, len(al.name), NAME_MAX), fix="A shorter name in Synology Photos.", key=akey)
            if al.conditional:
                continue
            # made from one folder?
            per_top = Counter(f.top for f in fs if f.top and f.place in ("folder", "shared"))
            placed = sum(per_top.values())
            main = None
            if placed:
                top, n = per_top.most_common(1)[0]
                size = sum(1 for f in tops.get(top, ()) if f.media)
                if norm(os.path.basename(top)) == norm(al.name) or (
                        n >= self.acfg.whole * placed and size and n >= self.acfg.whole * size):
                    main = top
            if main and norm(os.path.basename(main)) in self.collections:
                main = None               # a collection's album: photos of other folders and its own dates
            if main:
                fname = os.path.basename(main)
                same_name = [t for t in per_top if norm(os.path.basename(t)) == norm(fname)]
                if not same_date(al.name, fname):
                    self.add("albums", "name", "%s and its folder “%s” have different dates" % (label, fname),
                             fix="The album's date comes from its folder (the title is yours): change the date in "
                                 "the album's name, or the folder's if that one is wrong.", key=akey)
                extra = Counter()
                for t, k in per_top.items():
                    if t not in same_name:
                        extra[t] += k
                if extra:
                    files = [f for f in fs if f.top in extra]
                    self.add("albums", "extra", "%s is made from “%s”, and also holds %s" % (
                        label, fname, ", ".join("%d from %s" % (k, self.rel(t)) for t, k in extra.most_common())),
                        files, fix="Fine if they belong to the event. If not: remove them from the album; if they "
                                   "are copies of phone photos: Phone swap.", key=akey)
            # photos from outside the event
            span = named_range(al.name.replace("–", "-"))
            if not span:
                continue
            mainst, strays = main_and_strays(fs)
            why = defaultdict(list)
            for f, off in strays:
                if inside_span(f.day(), span):
                    continue
                why[f.path].append("%s, %s from the album's other photos (%s)" % (
                    fmt_day(f.day()), plural(off, "day"), fmt_range(mainst[0], mainst[1])))
            for f in home_on_trip(fs, cfg):
                why[f.path].append("taken at home (GPS) on %s, the trip's photos are away" % fmt_day(f.day()))
            out = [(by_path[p], "; ".join(r)) for p, r in sorted(why.items()) if p not in known]
            if out:                           # (photos far from their own folder's days are listed there)
                self.add("albums", "outside", "%s: %s from outside the event" % (label, plural(len(out), "photo")),
                         [f for f, _ in out], details=out,
                         fix="Remove them from the album, or fix their date (a camera with a wrong clock: [handover dates]).",
                         key=akey)

    # ---- folders
    def event_folders(self):
        """{key: [(home or None, top path, [F])]}: event folders by name (yours and hers of one name
        together), the Shared Space folders on their own."""
        tops = defaultdict(list)
        for f in self.files:
            if f.top and f.place in ("folder", "shared"):
                tops[f.top].append(f)
        groups = defaultdict(list)
        for top, fs in tops.items():
            shared = fs[0].place == "shared"
            key = ("shared:" if shared else "") + norm(os.path.basename(top))
            groups[key].append((fs[0].home, top, fs))
        return groups

    def folder_checks(self, groups):
        cfg = self.cfg
        events = []
        for key, members in sorted(groups.items()):
            fs = [f for _, _, ff in members for f in ff]
            name = os.path.basename(members[0][1])
            mainst, strays = main_and_strays(fs)
            events.append((key, members, fs, mainst))
            for h, top, ff in members:
                label = "“%s” (%s)" % (os.path.basename(top), "Shared Space" if h is None else
                                       "%s Photos" % self.whose(h.user))
                fname = os.path.basename(top)
                fd = pc.folder_date(fname)
                problems = []
                if fd is None:
                    problems.append("no date first")
                else:
                    tidy = ac.tidy_folder_name(fname)
                    if tidy != fname:
                        problems.append("written differently from the rule: “%s”" % tidy)
                    if not title_of(fname):
                        problems.append("only a date, no title")
                    own = main_and_strays(ff)[0]      # (a trip named for its first day is fine)
                    rng = named_range(fname)
                    if rng and own and (own[1] < rng[0] - dt.timedelta(days=NEAR_DAYS) or
                                        own[0] > rng[1] + dt.timedelta(days=NEAR_DAYS)):
                        problems.append("the name says %s, its photos are from %s" % (
                            fmt_range(rng[0], rng[1]) if rng[0] != rng[1] else fmt_day(rng[0]),
                            fmt_range(own[0], own[1])))
                for p in problems:
                    self.add("names", "folder", "%s: %s" % (label, p), ff[:1],
                             fix="Rename it in Synology Photos (folder view); if it has a Videos event, Media "
                                 "sort renames that to match.", key=("name", norm(fname)))
            why = defaultdict(list)
            if is_theme(name, mainst):
                continue                  # a theme or collection: no single event to be far from
            span = name_span(name)
            for f, off in strays:
                if inside_span(f.day(), span):
                    continue              # inside the dates the folder's name stands for
                why[f.path].append("%s, %s from the folder's other photos (%s)" % (
                    fmt_day(f.day()), plural(off, "day"), fmt_range(mainst[0], mainst[1])))
            shared = any(h is None for h, _t, _f in members)
            if not home_month(name, cfg.home_name) and not shared:   # visitors' photos at our home are no strays
                for f in home_on_trip(fs, cfg):
                    why[f.path].append("taken at home (GPS) on %s, the trip's photos are away" % fmt_day(f.day()))
            byp = {f.path: f for f in fs}
            if why:
                self.strays.update(why)
                out = [(byp[p], "; ".join(r)) for p, r in sorted(why.items())]
                self.add("folders", "stray", "“%s”: %s far from the event" % (name, plural(len(out), "photo")),
                         [f for f, _ in out], details=out, key=("stray", norm(name)),
                         fix="Wrong date (camera clock): fix the date. Wrong event: move it (a move inside Photos "
                             "keeps its albums).")
        return events

    def overlaps(self, events):
        cfg = self.cfg
        trips = []
        for key, members, fs, mainst in events:
            name = os.path.basename(members[0][1])
            if not mainst or home_month(name, cfg.home_name) or is_theme(name, mainst):
                continue
            fd = pc.folder_date(name)
            if fd and fd[0] == "year":
                continue
            trips.append((key, members, mainst, fs))
        out = []
        for i in range(len(trips)):
            for j in range(i + 1, len(trips)):
                a, b = trips[i], trips[j]
                if a[2][1] < b[2][0] or b[2][1] < a[2][0]:
                    continue
                if a[0].startswith("shared:") and b[0].startswith("shared:"):
                    continue
                if a[0].replace("shared:", "") == b[0].replace("shared:", ""):
                    continue                  # a Shared Space folder and its twin of the same name
                lo, hi = max(a[2][0], b[2][0]), min(a[2][1], b[2][1])
                near, dmin = places(a[3], b[3], lo, hi)
                if near is not None and near >= 0.5:
                    kind, text = "sameplace", "same days, same places: one event under two names?"
                elif dmin is not None and dmin >= FAR_KM:
                    kind, text = "far", "same days, at least %d km apart: wrong dates in one of them, or one " \
                                        "trip in two folders" % round(dmin)
                else:
                    kind, text = "days", "same days" + (" (at least %d km apart)" % round(dmin) if dmin else "")
                labels, people = [], set()
                for k in (a, b):
                    top = k[1][0][1]
                    who = " and ".join("Shared Space" if h is None else ("yours" if h is self.me else h.user + "'s")
                                       for h, _t, _f in k[1])
                    people |= {h.user if h else "" for h, _t, _f in k[1]}
                    labels.append("“%s” (%s, %s)" % (os.path.basename(top), who, fmt_range(k[2][0], k[2][1])))
                files = [m[2][0] for k in (a, b) for m in k[1][:1] if m[2]]
                if people - {self.me.user, ""}:
                    fix = "One event: her folder into yours with joinfolders ([join folders]), or give hers your " \
                          "folder's name so Album pairs makes one album. Two events: check the dates."
                else:
                    fix = "One trip: move the photos into one folder (Synology Photos keeps the albums). Two " \
                          "events: one of them has wrong dates (camera clock)."
                okey = ("overlap",) + tuple(sorted(norm(os.path.basename(k[1][0][1])) for k in (a, b)))
                out.append((0 if kind == "sameplace" else 1 if kind == "far" else 2, Finding(
                    "events", kind, "%s and %s: %s" % (labels[0], labels[1], text), files,
                    note="common days: %s" % fmt_range(lo, hi), fix=fix, key=okey)))
        for _, f in sorted(out, key=lambda x: x[0]):
            self.found.append(f)

    def empty_folders(self):
        roots = [(h.photos, h) for h in self.homes] + ([(self.shared_root, None)] if self.shared_root else [])
        for root, h in roots:
            side = list(h.side) if h is not None else []
            tree = {}                    # folder -> (its files, its subfolders)
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if not pc.skip_dir(d)
                                     and not os.path.islink(os.path.join(dirpath, d)))
                tree[dirpath] = ([n for n in filenames if not n.startswith(".")],
                                 [os.path.join(dirpath, d) for d in dirnames])
            any_file, any_media, names = {}, {}, {}
            for d in sorted(tree, key=lambda x: -x.count("/")):
                files, kids = tree[d]
                any_file[d] = bool(files) or any(any_file[k] for k in kids)
                any_media[d] = any(pc.kind_of(os.path.splitext(n)[1][1:].lower()) for n in files) or \
                    any(any_media[k] for k in kids)
                names[d] = files + [n for k in kids for n in names[k]]
            for d in sorted(tree):
                if d == root:
                    continue
                # phone backups (their app makes the month folders) and Lightroom catalogs: as they are
                if any(pc.inside(d, x) for x in side) or is_lightroom(os.path.relpath(d, root)):
                    continue
                parent = os.path.dirname(d)
                if not any_file[d] and (parent == root or any_file[parent]):
                    self.add("empty", "emptydir", "%s: empty (only Synology's thumbnails, if any)" % self.rel(d),
                             fix="Delete it in File Station.")
                elif any_file[d] and not any_media[d] and (parent == root or any_media[parent]):
                    n = names[d]
                    self.add("empty", "nomedia", "%s: no photos or videos, only %s" % (
                        self.rel(d), ", ".join(n[:5]) + (" …" if len(n) > 5 else "")),
                        fix="Look at the files; delete them or the folder in File Station.")

    def owners(self):
        """One line per home and owner. Files of the DSM admin account (old copies) are fine: DSM's
        access rights let the user work with them."""
        for h in self.homes:
            uid = h.pw.pw_uid
            try:
                group = grp.getgrgid(h.pw.pw_gid).gr_name
            except KeyError:
                group = str(h.pw.pw_gid)
            foreign = []
            for base in (h.photos, h.work):
                if not os.path.isdir(base):
                    continue
                for dirpath, dirnames, filenames in os.walk(base):
                    dirnames[:] = [d for d in dirnames if d != "@eaDir" and not os.path.islink(os.path.join(dirpath, d))]
                    for n in dirnames + filenames:
                        p = os.path.join(dirpath, n)
                        try:
                            st = os.lstat(p)
                        except OSError:
                            continue
                        if st.st_uid != uid:
                            foreign.append((p, st.st_uid))
            by_owner = defaultdict(list)
            for p, u in foreign:
                by_owner[u].append(p)
            for u, paths in sorted(by_owner.items(), key=lambda kv: -len(kv[1])):
                try:
                    oname = pwd.getpwuid(u).pw_name
                except KeyError:
                    oname = str(u)
                pset = set(paths)
                tops = Counter()
                for p in paths:
                    t = p
                    while os.path.dirname(t) in pset:
                        t = os.path.dirname(t)
                    if t == p and not os.path.isdir(p):
                        t = os.path.dirname(p)
                    tops[t] += 1
                where = Counter()
                for t, n in tops.items():          # by top folder in Photos or PhotoCleanup
                    base = h.photos if pc.inside(t, h.photos) else h.work
                    rel = os.path.relpath(t, base).split("/")[0]
                    where[os.path.join(base, rel) if rel != "." else base] += n
                note = "; ".join("%s %d" % (self.rel(t), n) for t, n in where.most_common(8)) + (
                    " …" if len(where) > 8 else "")
                if oname == "admin":
                    self.infos.append("%s's files: %s owned by admin (old copies): fine, DSM's access rights let %s "
                                      "work with them; don't chown them." % (h.user, plural(len(paths), "item"), h.user))
                    continue
                else:
                    fix = "Task Scheduler (user root, once): " + "; ".join(
                        "chown -R %s:%s \"%s\"" % (h.user, group, t) for t, _n in tops.most_common(3)) + (
                        " (and %d more places)" % (len(tops) - 3) if len(tops) > 3 else "")
                self.add("owners", "owner", "%s's files: %s owned by %s, in %s" % (
                    h.user, plural(len(paths), "item"), oname, plural(len(where), "folder")), note=note, fix=fix)

    def holding_check(self):
        """For each holding folder: do its files have a copy outside the holding folders (the same file, or the
        same photo at the same size or larger)? {holding path: {"n", "size", "kinds" Counter, "missing" [(path, why)]}}"""
        lib = list(self.files)
        roots = []
        for h in self.homes:
            v = os.path.join(h.home, self.cfg.videos_folder)
            if os.path.isdir(v) and not os.path.islink(v):
                roots.append(v)
        if os.path.isdir("/volume1/video"):
            roots.append("/volume1/video")
        for r in roots:
            for path, st in pc.walk_files(r):
                lib.append(F(path, {"s": st.st_size}, "library", "library", None, None))
        by_size = defaultdict(list)
        for f in lib:
            if f.rec.get("s"):
                by_size[f.rec["s"]].append(f)
        shots, names = defaultdict(list), defaultdict(list)
        for f in self.files:
            if f.rec.get("k") != "photo" or f.place in ("sort", "upload"):
                continue
            k = pc.shot_key(f.rec)
            if k:
                shots[k].append(f)
            names[loose_name(f.path)].append(f)
        try:
            import dedupe as dd               # Synology thumbnails read without an image library
        except Exception:                     # noqa: BLE001
            dd = None
        grids = {}

        def decode(data):
            try:
                bm = dd.block_means(data) if data else None
            except (ValueError, IndexError, KeyError, ZeroDivisionError):
                bm = None
            return bm if bm and bm[0] >= 4 and bm[1] >= 4 else None

        def grid(path, library):
            """16x16 brightness grid: Synology's thumbnail (library), else the preview inside, else the picture
            itself (photos without a preview); a grey preview of a holding photo read whole for the report."""
            if dd is None:
                return None
            if path not in grids:
                g = None
                if library:
                    g = dd.Looks().grid(path)
                    g = g[1] if g else None
                if g is None and os.path.splitext(path)[1][1:].lower() in pc.JPEG_EXT:
                    bm = decode(pc.exif_preview(path))
                    if bm is None:
                        try:
                            if os.path.getsize(path) <= FULL_DECODE_MAX:
                                with open(path, "rb") as fh:
                                    bm = decode(fh.read())
                                if bm and not library:
                                    self.holding_preview[path] = grey_png(bm)
                        except OSError:
                            bm = None
                    g = dd._small(bm) if bm else None
                grids[path] = g
            return grids[path]

        def looks_same(a, b):
            """True, False, or None when one of them can't be read."""
            ga, gb = grid(a, False), grid(b, True)
            if not ga or not gb:
                return None
            for _ in range(4):
                if dd._corr(ga, gb)[0] >= LOOK_SAME_HOLD:
                    return True
                gb = dd._rot(gb)
            return False

        def dims(rec):
            return "%sx%s" % (rec.get("w") or "?", rec.get("h") or "?")
        # copies in the recycle bins: named, not counted
        binned = defaultdict(list)
        for h in self.homes:
            rb = os.path.join(h.home, "#recycle")
            if os.path.isdir(rb) and not os.path.islink(rb):
                for dp, _dn, fn in os.walk(rb):
                    for n in fn:
                        binned[loose_name(n)].append(os.path.join(dp, n))
        self.holding_near = {}
        self.holding_preview = {}
        out = OrderedDict()
        n_all = 0
        for h, script, path, run_id in self.journals.holding:
            res = {"n": 0, "size": 0, "kinds": Counter(), "missing": []}
            out[path] = res
            lightroom = os.path.basename(path).lower().startswith("lightroom")
            for fp, st in pc.walk_files(path, include_all=True):
                res["n"] += 1
                res["size"] += st.st_size
                n_all += 1
                if n_all % 2000 == 0:
                    pc.log("  holding check: %d files so far" % n_all)
                name, ext = os.path.basename(fp), os.path.splitext(fp)[1].lower()
                if st.st_size == 0:
                    res["kinds"]["empty file"] += 1
                    continue
                if lightroom:
                    res["kinds"]["Lightroom conflict copy"] += 1
                    continue
                kind = pc.kind_of(ext[1:])
                if kind is None and (ext in SIDECAR_EXT or name.lower() in pc.JUNK_NAMES or name.startswith(".")):
                    res["kinds"]["camera sidecar or system file"] += 1
                    continue
                hf = F(fp, {"s": st.st_size}, "holding", "holding", None, h)
                twin = None
                cands = [c for c in by_size.get(st.st_size, ()) if c.path != fp]
                if cands:
                    q = self.hasher.quick(hf)
                    cands = [c for c in cands if self.hasher.quick(c) == q]
                    if cands:
                        full = self.hasher.sha1(hf)
                        twin = next((c for c in cands if self.hasher.sha1(c) == full), None)
                if twin is not None:
                    safe = [c for c in cands if c.place not in ("sort", "upload") and self.hasher.sha1(c) == full]
                    if safe:
                        res["kinds"]["the same file in a phone backup" if all(c.place == "phone" for c in safe)
                                     else "the same file elsewhere"] += 1
                        continue
                    res["kinds"]["NO COPY"] += 1
                    res["missing"].append((fp, "the only copy is in %s, a sort folder that gets emptied" %
                                           self.rel(twin.path)))
                    continue
                if WHATSAPP_RE.match(name):
                    res["kinds"]["WhatsApp (junk by your rule)"] += 1
                    continue
                why = "no copy found in Photos, Videos, the Shared Space or video"
                if kind == "photo":
                    rec = h.cache.lookup(fp, st)
                    k = pc.shot_key(rec)
                    by_shot = list(shots.get(k, ())) if k else []
                    by_name = [c for c in names.get(loose_name(fp), ()) if c not in by_shot]
                    better, how = [], ""
                    ha, compared, unread = None, [], []
                    for c in by_shot + by_name:
                        if rec.get("model") and c.rec.get("model") and rec["model"] != c.rec["model"]:
                            continue
                        compared.append(c)
                        in_shot = c in by_shot
                        same = in_shot and (pc.base_name(c.path) == pc.base_name(fp) or
                                            (rec.get("th") and rec.get("th") == c.rec.get("th")))
                        if same:
                            how = "the same photo elsewhere (same size or larger)"
                        else:
                            if ha is None:
                                ha = xc.image_hash(fp)
                            if ha and ha == xc.image_hash(c.path):
                                same, how = True, "the same picture elsewhere (only the date or details inside differ)"
                            elif in_shot or loose_name(c.path) == loose_name(fp):
                                ls = looks_same(fp, c.path)
                                if ls:
                                    same, how = True, "the same photo elsewhere (looks the same, same size or larger)"
                                elif ls is None:
                                    unread.append(c)
                        if same:
                            better.append((c, how))
                    big = [(c, w) for c, w in better if pc.pixels(c.rec) >= pc.pixels(rec)]
                    if big:
                        res["kinds"][big[0][1]] += 1
                        continue
                    if better:
                        why = "only a smaller copy is left: %s (%s; this one %s)" % (
                            self.rel(better[0][0].path), dims(better[0][0].rec), dims(rec))
                        self.holding_near[fp] = better[0][0].path
                    elif compared:
                        near = (unread or compared)[0]
                        why = "same %s, but %s: %s (%s; this one %s)" % (
                            "second" if near in by_shot else "name",
                            "one of them can't be read to compare" if unread else "it looks different",
                            self.rel(near.path), dims(near.rec), dims(rec))
                        self.holding_near[fp] = near.path
                    elif by_shot or by_name:
                        near = (by_shot or by_name)[0]
                        why = "same %s, but another camera: %s (%s; this one %s)" % (
                            "second" if by_shot else "name", self.rel(near.path), dims(near.rec), dims(rec))
                        self.holding_near[fp] = near.path
                    else:
                        why += " (this one %s)" % dims(rec)
                    if fp not in self.holding_preview and not pc.exif_preview(fp):
                        grid(fp, False)               # a grey preview for the report
                bins = binned.get(loose_name(fp))
                if bins:
                    why += "; a file of this name is in the recycle bin: %s" % self.rel(bins[0])
                res["kinds"]["NO COPY"] += 1
                res["missing"].append((fp, why))
        pc.log("holding check: %s in %s, %s without a copy" % (
            plural(n_all, "file"), plural(len(out), "holding folder"),
            plural(sum(len(r["missing"]) for r in out.values()), "file")))
        return out

    def leftovers(self):
        for h in self.homes:
            for name in h.sort_folders:
                if name.startswith("/"):
                    cands = [name]
                elif "/" in name:
                    cands = [os.path.join(h.photos, name)]
                else:
                    cands = [os.path.join(h.photos, name), os.path.join(h.home, name)]
                for p in cands:
                    if not os.path.isdir(p) or os.path.islink(p):
                        continue
                    media = [f for f, _ in pc.walk_files(p) if pc.kind_of(os.path.splitext(f)[1][1:].lower())]
                    if media:
                        self.add("leftovers", "sortback", "%s: %s waiting to be sorted" % (
                            self.rel(p), plural(len(media), "photo or video", "photos and videos")),
                            fix="%s Photo cleanup run sorts it (scan, apply)." % (
                                "Your" if h is self.me else "%s's" % h.user))
                    break
        hold = self.holding_check()
        self.holding_summary = []
        for h, script, path, run_id in self.journals.holding:
            res = hold[path]
            n, size = res["n"], res["size"]
            t = run_time(run_id)
            state = "its run was undone" if run_id in self.journals.undone else (
                "its run can still be undone" if run_id in self.journals.runs else "no journal")
            age = ("%s old" % plural((dt.datetime.now() - t).days, "day")) if t else "not a run folder"
            missing = res["missing"]
            verdict = "CAN GO" if not missing else "KEEP: %s without a copy" % plural(len(missing), "file")
            rows = [(F(fp, {"s": 0}, "", "", None, None), why) for fp, why in missing]
            self.holding_summary.append((self.rel(path), n, size, verdict, [(self.rel(fp), why) for fp, why in missing]))
            self.add("leftovers", "holding", "%s — %s: %s (%s; %s, %s)" % (
                verdict, self.rel(path), "%s, %s" % (plural(n, "file"), pc.human(size)) if n else "only empty folders",
                script, age, state),
                [x for x, _w in rows],
                note=", ".join("%s %d" % (k, v) for k, v in res["kinds"].most_common() if v),
                details=rows,
                fix=("Every file has a copy outside the holding folders (or is junk by your rules): delete this "
                     "folder in File Station%s." % (" (its run can no longer be undone then)"
                                                   if run_id in self.journals.runs else "")) if not missing else
                "Keep it: the files listed have no copy elsewhere. Put back what you want (undo, or move it "
                "into its event folder), then run the sanity check again.")
        if self.journals.active:
            scripts = Counter(script for _h, script, _p, _r, _o, _n in self.journals.active)
            self.infos.append("%s kept (%s): the reports use them for “came here with …”; a script's undo reverses "
                              "only its newest run." % (plural(len(self.journals.active), "undo journal"), ", ".join(
                                  "%s %d" % kv for kv in scripts.most_common())))


# --------------------------------------------------------------------------
# Report

SECTIONS = OrderedDict([
    ("dups", ("Same photo twice", "Identical files (byte for byte). Copies in phone backups that are normal "
                                  "are only counted (below).")),
    ("albumdups", ("Same photo twice in an album", "")),
    ("albums", ("Albums", "Album dates (the date comes from the folder, the title is yours); photos far from the "
                          "event's days or taken at home during a trip.")),
    ("events", ("One event, two names?", "Folders (yours, the other user's, the Shared Space) with overlapping days. "
                                         "Months around home, folders without a date and themes (photos over "
                                         "more than half a year) are left out.")),
    ("names", ("Folder names", "Rules: date first, then the title; the name's date fits the "
                               "photos. Old folders that break a rule can stay (accept them in the decisions file).")),
    ("folders", ("Photos far from their event", "More than %d days apart from the rest of the folder's photos and "
                                                "outside the dates of its name, or taken at home during a trip. "
                                                "Themes and folders without a date are left out." % GAP_DAYS)),
    ("empty", ("Empty folders", "Phone backups and Lightroom catalogs are left out.")),
    ("owners", ("Files not owned by the home's user", "One line per owner. Files of the DSM admin account "
                                                       "(old copies) are fine; files of root or another user "
                                                       "may get in the way.")),
    ("leftovers", ("Leftovers", "Sort folders with new photos, holding folders.")),
])
KIND_LABEL = {
    "sort": "copy in a sort folder", "both": "in both homes", "shared": "your Photos + Shared Space",
    "twice": "twice in one home", "phonecopy": "album copy of a phone photo",
    "same": "same photo", "versions": "versions of one photo",
    "empty": "empty album", "samename": "same name", "long": "long name", "name": "album date ≠ folder date",
    "extra": "photos of other folders", "outside": "outside the event",
    "sameplace": "same places", "far": "far apart", "days": "same days", "emptydir": "empty folder", "folder": "folder name", "stray": "far from its event",
    "nomedia": "no photos", "owner": "owner", "sortback": "sort folder", "holding": "holding folder",
    "journal": "journal",
}
REPORT_CSS = """
.sum a{color:#6b4a0c}
.find{background:#fff;border-radius:8px;padding:8px 12px;margin:6px 0;overflow-wrap:anywhere}
.find .t{font-weight:600}.find .fx{font-size:13px;color:#4a463f;margin-top:3px}
.find .nt{font-size:13px;color:#6b4a0c;margin-top:2px}
.find ul.files{margin:4px 0 0}
.tag{display:inline-block;font-size:11px;line-height:16px;padding:0 7px;border-radius:9px;background:#f1ede6;
color:#4a463f;margin-right:6px;font-weight:400;vertical-align:1px}
.thumbs{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.thumbs img,.thumbs .noimg{width:96px;height:72px;object-fit:cover;border-radius:5px;background:#e9e4dc;
display:flex;align-items:center;justify-content:center;font-size:11px;color:#8a847a}
.hold{display:flex;gap:10px;align-items:flex-start;margin:6px 0;font-size:12px;overflow-wrap:anywhere}
.hold .thumbs{margin-top:0;flex:none}
"""


def ready_verdict(chk):
    """'Ready: …' or 'Not ready: N open (…)'."""
    open_ = Counter(f.section for f in chk.found if not f.decided)
    if not open_:
        return "Ready: nothing open (%s decided)" % sum(1 for f in chk.found if f.decided)
    return "Not ready: %s open (%s)" % (sum(open_.values()), ", ".join(
        "%s %d" % (SECTIONS[k][0], open_[k]) for k in SECTIONS if open_[k]))


def build_report(chk, info, stats, notes, seconds, cfg):
    e = html.escape
    thumbs = pc.Thumbs(cfg.report_thumbnails)
    by_sec = OrderedDict((k, [f for f in chk.found if f.section == k and not f.decided]) for k in SECTIONS)
    decided = [f for f in chk.found if f.decided]
    p = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1">'
         '<title>Sanity check</title><style>%s%s</style></head><body><main>' % (pc.CSS, REPORT_CSS)]
    p.append("<h1>Sanity check</h1>")
    p.append('<p class="muted">%s · %s · read-only, nothing was changed.</p>' % (
        e(dt.datetime.now().strftime("%Y-%m-%d %H:%M")), e(stats)))
    for n in notes:
        p.append('<div class="warn">%s</div>' % e(n))
    v = ready_verdict(chk)
    p.append('<p style="font-size:18px"><b>%s</b></p>' % e(v))
    p.append('<div class="wide"><table class="sum"><tr><th>Check</th><th>Open</th><th>Kinds</th></tr>')
    for k, (title, _) in SECTIONS.items():
        fs = by_sec[k]
        kinds = Counter(KIND_LABEL.get(f.kind, f.kind) for f in fs)
        p.append('<tr><td><a href="#%s">%s</a></td><td class="n">%d</td><td>%s</td></tr>' % (
            k, e(title), len(fs), e(", ".join("%s %d" % kv for kv in kinds.most_common())) or "–"))
    p.append('<tr><td><a href="#decided">Decided</a></td><td class="n">%d</td><td>stays as it is</td></tr>' % len(decided))
    p.append("</table></div>")
    for line in chk.infos:
        p.append('<p class="muted">%s</p>' % e(line))
    cards = Counter()
    for k, (title, intro) in SECTIONS.items():
        fs = by_sec[k]
        p.append('<h2 id="%s">%s (%d)</h2>' % (k, e(title), len(fs)))
        if intro:
            p.append('<p class="muted">%s</p>' % e(intro))
        if k == "dups" and info:
            p.append('<p class="muted">Not listed (normal): %s.</p>' % e(
                "; ".join("%s: %d" % kv for kv in info.most_common())))
        if not fs:
            p.append('<p class="muted">Nothing found.</p>')
            continue
        shown = 0
        for f in fs:
            if shown >= MAX_LINES:
                p.append('<p class="muted">… and %d more (see findings.json).</p>' % (len(fs) - shown))
                break
            shown += 1
            out = ['<div class="find"><div class="t"><span class="tag">%s</span>%s</div>' % (
                e(KIND_LABEL.get(f.kind, f.kind)), e(f.text))]
            if f.note:
                out.append('<div class="nt">%s</div>' % e(f.note))
            if f.files and f.kind == "holding":
                rows = f.details or []
                items = []
                for x, extra in rows[:MAX_HOLD_ROWS]:
                    near = chk.holding_near.get(x.path)
                    pics = []
                    for path in (x.path, near):
                        if path:
                            uri = thumbs.src(path) or chk.holding_preview.get(path, "")
                            pics.append('<img src="%s" alt="">' % uri if uri else '<div class="noimg">no preview</div>')
                    items.append('<div class="hold"><div class="thumbs">%s</div><div>%s<br><span class="muted">%s'
                                 '</span></div></div>' % ("".join(pics), e(chk.rel(x.path)), e(extra)))
                if len(rows) > MAX_HOLD_ROWS:
                    items.append('<p class="muted">… %d more (findings.json)</p>' % (len(rows) - MAX_HOLD_ROWS))
                out.append("".join(items))
            elif f.files:
                lines = []
                rows = f.details if f.details is not None else [(x, "") for x in f.files]
                for x, extra in rows[:MAX_DETAILS]:
                    bits = [chk.rel(x.path)]
                    if extra:
                        bits.append(extra)
                    if chk.in_albums.get(x.path):
                        bits.append("in " + ", ".join(chk.in_albums[x.path][:3]))
                    o = chk.origin(x.path)
                    if o:
                        bits.append(o)
                    lines.append("<li>%s</li>" % e(" · ".join(bits)))
                if len(rows) > MAX_DETAILS:
                    lines.append("<li>… %d more (findings.json)</li>" % (len(rows) - MAX_DETAILS))
                out.append('<ul class="files">%s</ul>' % "".join(lines))
                if cards[k] < MAX_CARDS and k not in ("names", "leftovers", "owners", "empty"):
                    cards[k] += 1
                    imgs = []
                    for x in f.files[:6]:
                        uri = thumbs.src(x.path)
                        imgs.append('<img src="%s" alt="">' % uri if uri else '<div class="noimg">no preview</div>')
                    out.append('<div class="thumbs">%s</div>' % "".join(imgs))
            if f.fix:
                out.append('<div class="fx">→ %s</div>' % e(f.fix))
            out.append("</div>")
            p.append("".join(out))
    p.append('<h2 id="decided">Decided (%d)</h2><p class="muted">What the decisions file accepts as it is '
             '(“accept:” lines in sanity-decisions-*.txt). Delete a line to see the finding again.</p>' % len(decided))
    if decided:
        p.append('<details><summary>Show them</summary><ul class="files">%s</ul></details>' % "".join(
            "<li>%s · <i>%s</i></li>" % (e(f.text), e(f.decided)) for f in decided))
    p.append('<p class="muted">sanitycheck %s · %d s</p></main></body></html>' % (VERSION, round(seconds)))
    return "".join(p)


# --------------------------------------------------------------------------

def other_sort_folders(user):
    path = os.path.join(SCRIPT_DIR, "photocleanup-%s.conf" % user.lower())
    if not os.path.exists(path):
        return []
    try:
        return pc.Config(path).sort_folders
    except pc.ConfigError:
        return []


class _Ctx(object):
    pass


def read_decisions():
    """From all sanity-decisions-*.txt next to this script: ({key: (why, max count or None)}, {collection folder},
    notes). Keys as the findings carry them: ("stray", folder), ("name", folder), ("overlap", a, b),
    ("twice", a, b), ("album", name)."""
    accepts, colls, notes = {}, set(), []
    for path in sorted(glob.glob(os.path.join(SCRIPT_DIR, "sanity-decisions-*.txt"))):
        try:
            with open(path, encoding="utf-8-sig") as f:
                lines = f.read().splitlines()
        except OSError as err:
            notes.append("%s not readable (%s)" % (os.path.basename(path), err))
            continue
        for i, line in enumerate(lines, 1):
            text, why = line, ""
            if " # " in line:
                text, why = line.split(" # ", 1)
            text = text.strip()
            kind, sep, rest = text.partition(":")
            kind = kind.strip().lower()
            if not sep or text.startswith("#"):
                continue
            if kind == "collection":
                colls.add(norm(rest.split("=>")[0].strip()))
                continue
            if kind != "accept":
                continue
            what, _s, arg = rest.strip().partition(" ")
            what, arg, count = what.lower(), arg.strip(), None
            m = re.match(r"^(.*?)\s*\((\d+)\)$", arg)
            if what == "stray" and m:
                arg, count = m.group(1), int(m.group(2))
            if what in ("stray", "name", "album"):
                key = (what, norm(arg))
            elif what in ("overlap", "twice"):
                parts = [norm(x) for x in arg.split("|")]
                key = (what,) + tuple(sorted(set(parts)))
            else:
                notes.append("%s line %d: unknown accept %r" % (os.path.basename(path), i, what))
                continue
            accepts[key] = (why.strip() or "decided", count)
    return accepts, colls, notes


def decide(found, accepts):
    """Mark the findings an accept line covers; a decided number of photos far from their event that grew stays
    open. Returns the accept keys that matched nothing (fixed meanwhile, or a typo)."""
    used = set()
    for f in found:
        hit = accepts.get(f.key) if f.key else None
        if hit is None:
            continue
        why, count = hit
        used.add(f.key)
        if count is not None and len(f.files) > count:
            f.note = (f.note + "; " if f.note else "") + "decided for %d, now %d" % (count, len(f.files))
            continue
        f.decided = why
    return [k for k in accepts if k not in used]


def run(args, cfg):
    t0 = time.time()
    acfg = ac.AlbumConfig(args.config)
    ctx = pc.setup(args, cfg)
    me = Home(args.user, ctx.pw, ctx.home, ctx.photos, cfg, cfg.sort_folders)
    others, notes = [], []
    for u in acfg.shared_with:
        if u.lower() == args.user.lower():
            continue
        try:
            pw, home, photos = xc.home_of(u)
        except pc.ConfigError as err:
            notes.append("%s: %s" % (u, err))
            continue
        others.append(Home(u, pw, home, photos, cfg, other_sort_folders(u)))
    shared_root = ac.shared_space_root(cfg, acfg, ctx)
    # albums: yours (with her photos in them), and hers
    albums = []
    try:
        mine, n1, _calls, _roots = ac.load_albums(cfg, acfg, me.user, ctx, shared_root)
        albums += [(me.user, al) for al in mine]
        notes += n1
    except pc.ApiError as err:
        notes.append("Your albums could not be read (%s): the album checks are incomplete." % err)
    for o in others:
        oc = _Ctx()
        oc.pw, oc.home, oc.photos, oc.work = o.pw, o.home, o.photos, o.work
        ocfg = _Ctx()
        ocfg.shared_with = [me.user]
        try:
            theirs, _n, _calls, _roots = ac.load_albums(cfg, ocfg, o.user, oc, shared_root)
            albums += [(o.user, al) for al in theirs]
        except pc.ApiError as err:
            notes.append("%s's own albums could not be read (%s)." % (o.user, err))
    pc.log("%s read (%s yours)" % (plural(len(albums), "album"), sum(1 for u, _ in albums if u == me.user)))
    journals = Journals([me] + others)
    chk = Check(cfg, acfg, me, others, shared_root, journals, albums)
    accepts, chk.collections, dnotes = read_decisions()
    notes += dnotes
    chk.files = collect(me, me.user)
    for o in others:
        chk.files += collect(o, o.user)
    if shared_root:
        chk.files += collect_shared(shared_root, me.cache)
    by_path = {f.path: f for f in chk.files}
    pc.log("files: %d (%d photos and videos), read from the photos: %d" % (
        len(chk.files), sum(1 for f in chk.files if f.media), me.cache.parsed + sum(o.cache.parsed for o in others)))
    chk.album_index()
    _groups, info = chk.duplicates(by_path)
    chk.album_duplicates(by_path)
    groups = chk.event_folders()
    tops = defaultdict(list)
    for f in chk.files:
        if f.top:
            tops[f.top].append(f)
    events = chk.folder_checks(groups)
    chk.album_checks(by_path, tops, chk.strays)
    chk.overlaps(events)
    chk.empty_folders()
    chk.owners()
    chk.leftovers()
    unused = decide(chk.found, accepts)
    if accepts:
        chk.infos.append("Decisions (sanity-decisions-*.txt): %d accept lines, %d findings decided%s." % (
            len(accepts), sum(1 for f in chk.found if f.decided), ("; %d match nothing any more (fixed, or the name "
                                                                     "changed): %s" % (len(unused), "; ".join(
                                                                         " ".join(k) for k in unused[:8]) + (
                                                                         " …" if len(unused) > 8 else "")))
                                                                   if unused else ""))
    stats = "%s, %s in %s, %s; %s compared byte for byte (%s read)" % (
        plural(sum(1 for f in chk.files if f.media), "photo or video", "photos and videos"),
        plural(len(albums), "album"), "%d homes" % len(chk.homes),
        "Shared Space" if shared_root else "no Shared Space",
        plural(len(chk.hasher.quick_), "file"), pc.human(chk.hasher.bytes))
    seconds = time.time() - t0
    report = build_report(chk, info, stats, notes, seconds, cfg)
    data = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"), "user": me.user,
            "open": sum(1 for f in chk.found if not f.decided), "infos": chk.infos,
            "findings": [{"section": f.section, "kind": f.kind, "text": f.text, "note": f.note, "fix": f.fix,
                          "decided": f.decided, "key": list(f.key) if f.key else None,
                          "files": [x.path for x in f.files], "origin": [chk.origin(x.path) for x in f.files],
                          "details": [[x.path, t] for x, t in (f.details or [])]}
                         for f in chk.found]}
    work = os.path.join(me.work, WORK_SUB)
    by_sec = Counter(f.section for f in chk.found if not f.decided)
    pc.log(ready_verdict(chk))
    for k, (title, _) in SECTIONS.items():
        pc.log("  %s: %d" % (title, by_sec[k]))
    pc.log("  decided: %d" % sum(1 for f in chk.found if f.decided))
    for line in chk.infos:
        pc.log("  (%s)" % line)
    if getattr(chk, "holding_summary", None):
        pc.log("holding folders (%s, %s):" % (plural(len(chk.holding_summary), "folder"),
                                             pc.human(sum(x[2] for x in chk.holding_summary))))
        for rel, n, size, verdict, missing in chk.holding_summary:
            pc.log("  %s  %s  (%s, %s)" % (verdict, rel, plural(n, "file"), pc.human(size)))
            for fp, why in missing[:15]:
                pc.log("      %s: %s" % (fp, why))
            if len(missing) > 15:
                pc.log("      … %d more in the report" % (len(missing) - 15))
    with pc.AsUser(me.pw):
        os.makedirs(work, exist_ok=True)
        with open(os.path.join(work, "findings.json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        with open(os.path.join(work, "report.html"), "w", encoding="utf-8") as fh:
            fh.write(report)
        pc.log("report: %s" % os.path.join(work, "report.html"))
        try:
            with open(os.path.join(work, "sanitycheck.log"), "a", encoding="utf-8") as fh:
                fh.write("\n".join(pc.LOG_LINES) + "\n")
        except OSError:
            pass
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only check of the photo library: twice, out of place, left over")
    ap.add_argument("--user", required=True, help="DSM user (the report goes to their PhotoCleanup/SanityCheck)")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (photocleanup.conf)")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("sanitycheck %s --user %s (photocleanup %s)" % (VERSION, args.user, pc.VERSION))
    try:
        if xc.version_tuple(pc.VERSION) < NEEDS_PHOTOCLEANUP:
            raise pc.ConfigError("photocleanup.py %s is too old (1.7.6 or later needed)" % pc.VERSION)
        if os.geteuid() != 0:
            raise pc.ConfigError("run it as root (Task Scheduler, user root): it reads both homes")
        cfg = pc.Config(args.config)
        return run(args, cfg)
    except (pc.ConfigError, pc.ApiError, OSError) as err:
        pc.log("ERROR: %s" % err)
        return 1


if __name__ == "__main__":
    sys.exit(main())
