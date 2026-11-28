#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sanityfix.py 1.1.6 - does what was decided about the findings of the sanity
check, line by line from sanity-decisions-<user>.txt next to this script.

  collection: <folder> [=> <album name>]
        one file per photo: the folder's copies of photos that are in an event
        folder go to the holding folder, the event's photo takes their album
        places; the folder becomes an album (made and shared like your other
        albums, unless it has one): its own photos and the event photos.
  keep: <folder> | <other folder> [| not in albums]
        photos that are in both (identical files): the other folder's copies
        go to the holding folder; the one that stays takes their album places
        (not with "not in albums": the copies were wrong there).
  home: <folder>
        photos taken at home (GPS) two days or more before or after the days
        away (what the sanity check lists): to the event of that day (same
        hours, same place), else to the home month (2015-09 Springfield); they
        leave the albums made from the folder.
  sort: <folder>
        a folder named only with a date: each photo to the event of its day,
        else, taken at home (since home_since in [sanityfix]), to the home month; others stay.
  move: <file> -> <folder> [| out of <album>] [| into <album>]
  day: <folder> | <YYYY-MM-DD> -> <folder>
        the photos of that day (camera date) move to the other folder, in the
        same subfolders; they leave the albums made from the first folder.
  rename: <folder> -> <new name> [| relink Premiere]
        into an existing folder: merged. A folder whose photos a Premiere
        project uses keeps its name, unless "relink Premiere" says the
        project may lose the link (Premiere asks for the files when it is
        opened again; relinking one finds the others).
  versions: <album>
        two versions of one photo in the album: the edit stays in it (else the
        larger one, else the one without a copy mark), the other leaves the
        album; both files stay. Two versions that look different in Synology
        Photos' thumbnails (another frame, a crop, turned) both stay.
  out: <album> | <file>                  a photo out of an album, the file stays
  album name: <album> => <new name>
  empty: <folder>                        only Synology's thumbnails in it
  clock: <folder>/<first file> … <last file> = <date and time of the first>
        a camera clock that was wrong: the photos of that camera from the first
        to the last number in that folder get their date shifted by the same
        amount (the time between them stays); written as photocleanup's
        fixdates writes a date, checked after writing, undo puts it back.
        Only photos of the same clock period (camera date within 31 days of
        the first one's) are shifted.
  accept: ...                            for the sanity check ("Decided")

Paths are inside Photos. Nothing is deleted: copies and folders left empty go
to PhotoCleanup/SanityFix/holding/<run>/, every step goes into an undo
journal. Old scans stay as they are: only identical files are taken out of
folders dated before 2002 or without a date, and album versions are left
alone there. Never touched: the phone backup (MobileBackup), uploads, sort
folders, keep_as_is folders, files a Premiere project uses (a rename line
with "relink Premiere" may rename their folder).

  sanityfix.py scan  --user bob              read-only: PhotoCleanup/SanityFix/report.html
  sanityfix.py apply --user bob --test       one of each kind
  sanityfix.py apply --user bob              everything in the plan
  sanityfix.py undo  --user bob              reverses the last apply
  sanityfix.py facts --user bob              read-only: camera clocks and GPS (facts.html)

Another user's photos: --config photocleanup-alice.conf --user alice
(sanity-decisions-alice.txt; album changes are made as the album's owner).
Run it from DSM's Task Scheduler as root. Needs sanitycheck.py, dedupe.py,
albumtool.py, mediacheck.py and their helpers in the same folder. Python 3.8
standard library only.

facts (1.1.0, 3 Oct 2026): read-only, for the decisions to
come. Camera clocks: photos with a camera inside, far from their folder's
days (as the sanity check finds them), in batches per camera and clock period,
with the offset to the event and the event's photos per day (time, camera,
place) to anchor each batch. GPS: per camera, photos in the folders with and
without GPS, the software that wrote them, and those whose phone copy in the
phone backup (same camera, second and name) has GPS.
1.1.1 (3 Oct 2026): photos by source: phones, digital cameras, film scans (the film camera,
scanner or Negative Lab Pro inside, or the camera in the file name). Film
scans are no camera-clock batches and are counted on their own. Per photo
without GPS, where a place could come from: its own phone copy (exact), a
phone photo with GPS in the same event folder within 10 minutes (close), or
none.
1.1.2 (3 Oct 2026): a date-only folder's
photo is matched against an event's photos that stay there (not against one a
home line takes out); a photo whose twin is
in the target folder already goes to the holding folder as a copy; apply
after apply --test skips what the test did (marks in plan.json, valid while
that run's journal is not undone); a scan after a test run knows what the
test did (album there by its name, album names decided, folder renamed, empty
folder gone); album years with the photos per year in the report.
1.1.3 (3 Oct 2026): "| relink Premiere" on
a rename line renames a folder whose photos a Premiere project uses; the
report names the project.
1.1.4 (3 Oct 2026): an album counts
as made from a folder also when it holds most of the folder's photos (Album
Pairs albums with more of the other user's photos); a twin of the same name in the target folder
that is the same photo (same camera, moment and shape): the smaller one goes
to the holding folder, the larger one takes its place; a different photo:
the problem names both (time, camera, size); rename and out lines that are
done already are notes.
1.1.5 (3 Oct 2026): clock lines shift only photos of
the same clock period (a correct photo between the numbers stays as it is);
new line "day:" moves one day's photos to another event; a folder an earlier
run moved or renamed is "done already", not a problem; an album an earlier
run made and you deleted since is not made again.

Egbert H. Schroeer. MIT license, see LICENSE.
"""

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter, OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import sanitycheck as sc
    import dedupe as dd
    import albumtool as at
    import mediacheck as mc
except ImportError as err:
    sys.stderr.write("sanityfix.py needs sanitycheck.py, dedupe.py, albumtool.py, mediacheck.py and their helpers in "
                     "the same folder (%s): %s\n" % (SCRIPT_DIR, err))
    sys.exit(1)
pc, ac, xc, ps = sc.pc, sc.ac, sc.xc, dd.ps

__author__ = "Egbert H. Schroeer"
VERSION = "1.1.6"
NEEDS_PHOTOCLEANUP = (1, 7, 6)
WORK_SUB = "SanityFix"
PLAN = "plan.json"
DECISIONS = "sanity-decisions-%s.txt"
HOME_SINCE = dt.date(1900, 1, 1)   # home months from this day on: [sanityfix] home_since (read in main)
PAD_SECONDS = 2 * 3600             # a photo within 2 hours of an event's photos of that day belongs to it
NEAR_KM = 50
WAIT_MINUTES = 10
MAX_ROWS = 40                      # rows per decision in the report
KINDS = ("collection", "keep", "home", "sort", "move", "day", "rename", "versions", "out", "album name", "empty", "clock",
         "accept")
OP_ORDER = ("name", "clock", "create", "copy", "out", "move", "rename", "empty")
CLOCK_DAYS = 31                    # one clock period: photos within this many days of the first one's camera date
DAY_RE = re.compile(r"^(.+?)\s*\|\s*(\d{4}-\d{2}-\d{2})\s*->\s*(.+)$")
CLOCK_RE = re.compile(r"^(.+?)(?:\s+(?:…|\.\.\.)\s+(.+?))?\s*=\s*(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?)$")


# --------------------------------------------------------------------------
# Decisions

class Decision(object):
    def __init__(self, line, kind, text, why):
        self.line, self.kind, self.text, self.why = line, kind, text, why
        self.ops = []
        self.notes = []          # what stays, and why
        self.problems = []       # what could not be done

    def label(self):
        return "line %d · %s: %s" % (self.line, self.kind, self.text)


def read_decisions(user):
    path = os.path.join(SCRIPT_DIR, DECISIONS % user)
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except OSError:
        return path, None
    out = []
    for i, line in enumerate(lines, 1):
        text, why = line, ""
        if " # " in line:
            text, why = line.split(" # ", 1)
        text = unicodedata.normalize("NFC", text.strip())
        if not text or text.startswith("#"):
            continue
        kind, sep, rest = text.partition(":")
        kind = " ".join(kind.lower().split())
        if not sep or kind not in KINDS:
            raise pc.ConfigError("%s line %d: unknown decision %r (one of: %s)" % (
                os.path.basename(path), i, text[:50], ", ".join(KINDS)))
        out.append(Decision(i, kind, rest.strip(), why.strip()))
    return path, out


def split_parts(text, sep):
    return [p.strip() for p in text.split(sep)]


# --------------------------------------------------------------------------
# What is where

class Home(object):
    """A user's Photos: files with their records (read-only cache), by top folder."""

    def __init__(self, user, pw, home, photos, cfg):
        self.user, self.pw, self.home, self.photos = user, pw, home, photos
        self.work = os.path.join(home, cfg.work_folder)
        self.cache = pc.Cache(os.path.join(self.work, "cache.json"))      # read only, never saved
        self._recs = {}

    def rec(self, path):
        if path not in self._recs:
            try:
                self._recs[path] = self.cache.lookup(path, os.lstat(path))
            except OSError:
                self._recs[path] = None
        return self._recs[path]


def nfc(s):
    return unicodedata.normalize("NFC", s)


def resolve(root, rel):
    """The real path of rel below root, matching each part with "ä" typed either way and case ignored when
    the exact name is missing; None if not found."""
    rel = rel.strip().strip("/")
    if not rel:
        return root
    p = root
    for part in rel.split("/"):
        cand = os.path.join(p, part)
        if os.path.lexists(cand):
            p = cand
            continue
        try:
            names = os.listdir(p)
        except OSError:
            return None
        want = nfc(part)
        hit = [n for n in names if nfc(n) == want] or [n for n in names if nfc(n).lower() == want.lower()]
        if len(hit) != 1:
            return None
        p = os.path.join(p, hit[0])
    return p


def top_of(path, photos):
    rel = os.path.relpath(path, photos)
    return None if rel.startswith("..") or "/" not in rel else os.path.join(photos, rel.split("/")[0])


def secs(rec):
    d = (rec or {}).get("d") or ""
    try:
        return int(d[11:13]) * 3600 + int(d[14:16]) * 60 + int(d[17:19])
    except ValueError:
        return None


def dated(rec):
    return bool(rec) and rec.get("ds") in ("exif", "meta") and pc.day_of(rec) is not None


def premiere_keys(ctx, args):
    """{'folder/file' (lower case): {project file names}} of every media file a Premiere Pro project refers to
    (mediacheck's reader)."""
    mcfg = mc.MediaConfig(args.config)
    roots = []
    for name in mcfg.premiere + [mcfg.videos]:
        p = name if name.startswith("/") else os.path.join(ctx.home, name)
        if os.path.isdir(p) and not os.path.islink(p):
            roots.append(p)
    keys, n = defaultdict(set), 0
    with pc.AsUser(ctx.pw):
        for root in roots:
            for path, _st in pc.walk_files(root):
                if path.lower().endswith(".prproj"):
                    try:
                        for k in mc.project_refs(path):
                            keys[k].add(os.path.basename(path))
                        n += 1
                    except Exception as err:          # a broken project: its files are unknown, nothing else
                        pc.log("note: Premiere project %s not readable (%s)" % (path, str(err)[:80]))
    return dict(keys), n


def dims(rec):
    return "%d×%d" % (rec.get("w") or 0, rec.get("h") or 0) if rec and rec.get("w") else "size unknown"


def shot_text(rec):
    """'7 Sep 2015 16:03, NOKIA Lumia 640' from a record."""
    when = (rec.get("d") or "")[:16].replace("T", " ")
    return "%s, %s" % (when or "no date", rec.get("model") or "no camera")


def fmt_shift(td):
    sign = "-" if td.total_seconds() < 0 else "+"
    secs_ = abs(int(td.total_seconds()))
    return "%s%d days %02d:%02d" % (sign, secs_ // 86400, secs_ % 86400 // 3600, secs_ % 3600 // 60)


def camera_folder(path, rec):
    """The photo sits in a folder named after its camera ("Olympus/" for an Olympus photo)."""
    folder = os.path.basename(os.path.dirname(path)).lower()
    return any(len(w) > 3 and w in folder for w in re.findall(r"[a-z]+", (rec or {}).get("model") or ""))


def premiere_key(path):
    return "/".join(path.split("/")[-2:]).lower()


# --------------------------------------------------------------------------
# Albums: all albums of both of you, every photo with its album places

class AlbumIndex(object):
    def __init__(self):
        self.albums = []            # (owner user, Album)
        self.of_path = defaultdict(list)    # path -> [(owner, Album, item id)]
        self.id_of = {}             # path -> item id

    def add(self, owner, al):
        self.albums.append((owner, al))
        for it in al.items:
            if it.path:
                self.of_path[it.path].append((owner, al, it.id))
                self.id_of[it.path] = it.id

    def find(self, text):
        """[(owner, Album)] meant by a name or [id]."""
        m = re.match(r"^\[\s*(\d+)\s*\]$", text.strip())
        if m:
            return [(o, a) for o, a in self.albums if str(a.id) == m.group(1)]
        want = ac.norm_name(text)
        return [(o, a) for o, a in self.albums if ac.norm_name(a.name) == want]

    def main_folder(self, al, photos_roots):
        """The top folder most of the album's photos are in (half or more of those in folders), else None."""
        tops = Counter()
        for it in al.items:
            if not it.path:
                continue
            for root in photos_roots:
                if pc.inside(it.path, root):
                    t = top_of(it.path, root)
                    if t:
                        tops[t] += 1
        n = sum(tops.values())
        if not n:
            return None
        t, k = tops.most_common(1)[0]
        return t if k * 2 >= n else None


def ref(owner, al, item=None):
    r = {"id": al.id, "name": html.unescape(al.name), "owner": owner}
    if item is not None:
        r["item"] = item
    return r


class _Ctx(object):
    pass


def home_since(path):
    """[sanityfix] home_since = YYYY-MM-DD: the day you moved to where you live now; photos taken at home
    count for home months from then on. Not set: always."""
    import configparser
    cp = configparser.ConfigParser(interpolation=None, delimiters=("=",), strict=False)
    try:
        with open(path, encoding="utf-8") as f:
            cp.read_file(f)
    except (OSError, configparser.Error):
        return dt.date(1900, 1, 1)
    value = cp.get("sanityfix", "home_since", fallback="").strip()
    if not value:
        return dt.date(1900, 1, 1)
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise pc.ConfigError("[sanityfix] home_since must be YYYY-MM-DD, e.g. 2014-04-01")


def partners(path):
    """Whose albums to read when the settings share with nobody (e.g. alice's): [crosscheck] other, [handover] from."""
    import configparser
    cp = configparser.ConfigParser(interpolation=None, delimiters=("=",), strict=False)
    try:
        with open(path, encoding="utf-8") as f:
            cp.read_file(f)
    except (OSError, configparser.Error):
        return []
    out = []
    for sec, key in (("crosscheck", "other"), ("handover", "from")):
        if cp.has_option(sec, key) and cp.get(sec, key).strip() and cp.get(sec, key).strip() not in out:
            out.append(cp.get(sec, key).strip())
    return out


def load_albums(cfg, acfg, me, others, shared_root):
    idx, notes = AlbumIndex(), []
    ctx = _Ctx()
    ctx.pw, ctx.home, ctx.photos, ctx.work = me.pw, me.home, me.photos, me.work
    mine, n1, _c, _r = ac.load_albums(cfg, acfg, me.user, ctx, shared_root)
    notes += n1
    for al in mine:
        idx.add(me.user, al)
    for o in others:
        oc = _Ctx()
        oc.pw, oc.home, oc.photos, oc.work = o.pw, o.home, o.photos, o.work
        ocfg = _Ctx()
        ocfg.shared_with = [me.user]
        try:
            theirs, _n, _c, _r = ac.load_albums(cfg, ocfg, o.user, oc, shared_root)
        except pc.ApiError as err:
            notes.append("%s's albums could not be read (%s)" % (o.user, err))
            continue
        for al in theirs:
            idx.add(o.user, al)
    return idx, notes


# --------------------------------------------------------------------------
# scan

class Scan(object):
    def __init__(self, args, cfg):
        self.args, self.cfg = args, cfg
        self.acfg = ac.AlbumConfig(args.config)
        self.tcfg = at.ToolConfig(args.config)
        self.dcfg = dd.DedupeConfig(args.config)
        self.ctx = pc.setup(args, cfg)
        self.me = Home(args.user, self.ctx.pw, self.ctx.home, self.ctx.photos, cfg)
        self.others = []
        for u in self.acfg.shared_with or partners(args.config):
            if u.lower() != args.user.lower():
                pw, home, photos = xc.home_of(u)
                self.others.append(Home(u, pw, home, photos, cfg))
        self.homes = [self.me] + self.others
        self.shared_root = ac.shared_space_root(cfg, self.acfg, self.ctx)
        self.side = dd.side_folders(self.ctx, cfg)          # phone backup, uploads, sort, keep_as_is
        self.side_names = {"mobilebackup", "photolibrary"} | {
            os.path.basename(x.rstrip("/")).lower() for x in cfg.backup_folders + cfg.sort_folders}
        self.claimed = {}         # path -> decision line that moves it already

    # ---- helpers
    def home_of_path(self, path):
        for h in self.homes:
            if pc.inside(path, h.photos):
                return h
        return None

    def rec(self, path):
        h = self.home_of_path(path)
        return h.rec(path) if h else None

    def rel(self, path):
        for h in self.homes:
            if pc.inside(path, h.photos):
                r = os.path.relpath(path, h.photos)
                return r if h is self.me else "%s: %s" % (h.user, r)
        if self.shared_root and pc.inside(path, self.shared_root):
            return "Shared Space/" + os.path.relpath(path, self.shared_root)
        return path

    def protected(self, path):
        """Why a file may not be moved, else None."""
        if any(pc.inside(path, s) for s in self.side):
            return "phone backup, upload, sort or keep_as_is folder"
        if premiere_key(path) in self.premiere:
            return "a Premiere project uses it"
        return None

    def old_scans(self, path):
        """Why path is in a folder of old scans (dated before 2002 or without a date), else None."""
        h = self.home_of_path(path)
        if h is None:
            return "outside Photos"
        rel = os.path.relpath(path, h.photos)
        if rel == "." or "/" not in rel and os.path.isfile(path):
            return "loose in Photos"
        top = rel.split("/")[0]
        if top.lower() in self.side_names:
            return None                   # a phone backup or upload folder: photos, not scans
        return dd.scan_folder(top, self.dcfg)

    def claim(self, d, path):
        if path in self.claimed:
            d.problems.append("%s: already in line %d" % (self.rel(path), self.claimed[path]))
            return False
        self.claimed[path] = d.line
        return True

    def item_id(self, path):
        if path in self.albums.id_of:
            return self.albums.id_of[path]
        h = self.home_of_path(path)
        if h is None:
            return None
        if h.user not in self.libs:
            self.libs[h.user] = ps.Lib(self.cfg, h.user)
        try:
            return self.libs[h.user].item_id(os.path.relpath(path, h.photos))
        except pc.ApiError:
            return None

    def folder(self, d, rel, must=True):
        p = resolve(self.me.photos, rel)
        if p is None or not os.path.isdir(p) or os.path.islink(p):
            if must and self.handled_before(os.path.join(self.me.photos, rel.strip("/"))):
                d.notes.append("done already: an earlier run moved or renamed %s" % rel)
            elif must:
                d.problems.append("folder not found: %s" % rel)
            return None
        return p

    def handled_before(self, path):
        """An earlier run (journal not undone) moved or renamed this folder or files out of it."""
        key = unicodedata.normalize("NFC", path).lower()
        return any(x == key or x.startswith(key + "/") for x in self.srcs_before)

    def find_album(self, text):
        """[(owner, Album)] by name or [id]; an album an "album name" line renames is found by either name."""
        hits = self.albums.find(text)
        if not hits and ac.norm_name(text) in self.alias:
            hits = self.albums.find(self.alias[ac.norm_name(text)])
        return hits

    def own_albums_of(self, path, owner_only=None):
        return [(o, al, iid) for o, al, iid in self.albums.of_path.get(path, ()) if owner_only is None or o == owner_only]

    def made_from(self, al, folder):
        """The album is made from the folder: most of the album's photos are in it, most of the album's photos
        of this home are (an Album Pairs album may hold more of the other user's photos), or the album holds most of the
        folder's photos (whole_folder of [albums])."""
        if folder in (self.albums.main_folder(al, [h.photos for h in self.homes]),
                      self.albums.main_folder(al, [self.me.photos])):
            return True
        n = len(self.by_top.get(folder) or ())
        k = sum(1 for it in al.items if it.path and pc.inside(it.path, folder))
        return bool(n) and k >= self.acfg.whole * n

    def home_month(self, day):
        return os.path.join(self.me.photos, "%04d-%02d %s" % (day.year, day.month, self.cfg.home_name))

    def existing(self, path):
        """An existing folder of this name (case and "ä" either way), else the path itself."""
        return resolve(os.path.dirname(path), os.path.basename(path)) or path

    # ---- reading everything once
    def read(self):
        t0 = time.time()
        self.premiere, nproj = premiere_keys(self.ctx, self.args)
        pc.log("Premiere projects read: %d (%s they use never moved)" % (nproj, sc.plural(len(self.premiere), "file")))
        self.albums, notes = load_albums(self.cfg, self.acfg, self.me, self.others, self.shared_root)
        for n in notes:
            pc.log("note: %s" % n)
        pc.log("%s read (%d of %s)" % (sc.plural(len(self.albums.albums), "album"),
                                      sum(1 for o, _a in self.albums.albums if o == self.me.user), self.me.user))
        self.libs = {}
        self.files = []                     # (path, rec) of the user's Photos, side folders left out
        self.by_top = defaultdict(list)     # top folder -> [sc.F]
        for path, st in pc.walk_files(self.me.photos):
            if pc.kind_of(os.path.splitext(path)[1][1:].lower()) is None:
                continue
            rec = self.me.rec(path)
            if rec is None:
                continue
            if any(pc.inside(path, s) for s in self.side):
                continue
            self.files.append((path, rec))
            top = top_of(path, self.me.photos)
            if top:
                self.by_top[top].append(sc.F(path, rec, self.me.user, "folder", top, self.me))
        pc.log("%s: %d photos and videos in %d folders (%d s)" % (self.me.user, len(self.files), len(self.by_top),
                                                                 round(time.time() - t0)))

    def event_index(self, skip):
        """{day: [(top, [F])]}: event folders' photos by day (no themes, collections, home months, date-only
        folders)."""
        idx = defaultdict(list)
        for top, fs in self.by_top.items():
            name = os.path.basename(top)
            if top in skip or sc.home_month(name, self.cfg.home_name) or not sc.title_of(name):
                continue
            fd = pc.folder_date(name.replace("–", "-"))
            if fd is None or fd[0] == "years":
                continue
            if sc.is_theme(name, sc.main_and_strays(fs)[0]):
                continue
            per = defaultdict(list)
            for f in fs:
                if f.day():
                    per[f.day()].append(f)
            for day, lst in per.items():
                idx[day].append((top, lst))
        return idx

    def event_of(self, f, exclude):
        """The one event folder f belongs to by day, hours and place (or camera, without GPS); else None."""
        day, t = f.day(), secs(f.rec)
        if not day or t is None:
            return None
        hits = []
        for top, lst in self.events.get(day, ()):
            if top in exclude:
                continue
            lst = [x for x in lst if x.path not in self.claimed]       # not the ones an earlier line takes out
            times = [secs(x.rec) for x in lst if secs(x.rec) is not None]
            if not times or not (min(times) - PAD_SECONDS <= t <= max(times) + PAD_SECONDS):
                continue
            pts = [x for x in lst if "lat" in x.rec]
            if "lat" in f.rec and pts:
                dmin = min(pc.distance_km(f.rec["lat"], f.rec["lon"], x.rec["lat"], x.rec["lon"]) for x in pts)
                if dmin > NEAR_KM:
                    continue
            elif not (f.rec.get("model") and any(x.rec.get("model") == f.rec.get("model") for x in lst)):
                continue
            hits.append(top)
        return hits[0] if len(hits) == 1 else None

    # ---- decisions
    def plan(self, decisions):
        self.read()
        self.made_before = {}             # collection folder -> album id an earlier apply (not undone) made
        self.srcs_before = set()          # paths earlier runs moved away (lower case, NFC)
        work = os.path.join(self.ctx.work, WORK_SUB)
        for path in sorted(pc.glob.glob(os.path.join(work, "journal-*.jsonl"))):
            try:
                with open(path, encoding="utf-8") as f:
                    for line in f:
                        op = json.loads(line) if line.strip() else {}
                        if op.get("op") == "create" and op.get("folder"):
                            self.made_before[op["folder"]] = op.get("album")
                        if op.get("op") in ("move", "rename") and op.get("src"):
                            self.srcs_before.add(unicodedata.normalize("NFC", op["src"]).lower())
            except (OSError, ValueError):
                continue
        self.collections = {}
        for d in decisions:
            if d.kind == "collection":
                name, _s, album = d.text.partition("=>")
                p = self.folder(d, name.strip())
                if p:
                    self.collections[p] = (d, album.strip())
        sorts = set()
        for d in decisions:
            if d.kind == "sort":
                p = self.folder(d, d.text, must=False)
                if p:
                    sorts.add(p)
        self.events = self.event_index(set(self.collections) | sorts)
        self.renames = {}                 # new folder path -> old folder path (a move into it goes to the old one)
        self.alias = {}                   # album name decided -> new name (and back): lines work before and after
        for d in decisions:
            if d.kind == "album name" and "=>" in d.text:
                old, new = [x.strip() for x in d.text.split("=>", 1)]
                self.alias[ac.norm_name(old)], self.alias[ac.norm_name(new)] = new, old
        self.plan_copies(decisions)
        # date-only folders last: by then the photos the home lines take out of an event are claimed
        for d in sorted(decisions, key=lambda d: (d.kind == "sort", d.line)):
            fn = {"home": self.plan_home, "sort": self.plan_sort, "move": self.plan_move, "rename": self.plan_rename,
                  "versions": self.plan_versions, "out": self.plan_out, "album name": self.plan_album_name,
                  "empty": self.plan_empty, "clock": self.plan_clock, "day": self.plan_day}.get(d.kind)
            if fn:
                fn(d)
        # a move into a folder that a rename makes: into the folder being renamed (it carries it along)
        for d in decisions:
            for op in d.ops:
                if op["op"] == "move":
                    folder = os.path.dirname(op["dst"])
                    if folder in self.renames and not os.path.isdir(folder):
                        op["dst"] = os.path.join(self.renames[folder], os.path.basename(op["dst"]))

    # copies: collections and keep lines, by identical files
    def plan_copies(self, decisions):
        keeps = []
        for d in decisions:
            if d.kind != "keep":
                continue
            parts = split_parts(d.text, "|")
            if len(parts) < 2 or len(parts) > 3 or (len(parts) == 3 and parts[2].lower() != "not in albums"):
                d.problems.append("expected '<folder> | <other folder>' or '… | not in albums'")
                continue
            a, b = self.folder(d, parts[0]), self.folder(d, parts[1])
            if a and b:
                if a == b or pc.inside(a, b) or pc.inside(b, a):
                    d.problems.append("the two folders must not contain each other")
                    continue
                keeps.append((d, a, b, len(parts) == 2))
        wanted = list(self.collections) + [b for _d, _a, b, _t in keeps]
        if not wanted:
            return
        by_size = defaultdict(list)
        for p, r in self.files:
            if r.get("s"):
                by_size[r["s"]].append((p, r))
        cand = []
        for size, fs in by_size.items():
            if len(fs) > 1 and any(pc.inside(p, w) for p, _r in fs for w in wanted):
                cand.extend(fs)
        groups = dd.Hasher().groups(cand)
        pc.log("identical photos: %d groups among %d files of the same size" % (len(groups), len(cand)))

        def coll_of(p):
            return next((c for c in self.collections if pc.inside(p, c)), None)

        for g in sorted(groups, key=lambda g: sorted(p for p, _r in g)):
            paths = [p for p, _r in g]
            recs = dict(g)
            done = False
            for d, a, b, takeover in keeps:
                ina = [p for p in paths if pc.inside(p, a)]
                inb = [p for p in paths if pc.inside(p, b)]
                if ina and inb:
                    keeper = sorted(ina, key=lambda p: (dd.has_copy_mark(p), p))[0]
                    for p in inb:
                        self.add_copy(d, p, recs[p], keeper, recs[keeper], takeover, None)
                    done = True
            if done:
                continue
            colls = [p for p in paths if coll_of(p)]
            if not colls:
                continue
            # the photo that stays: in an event folder (not a collection), the name without a copy mark
            keeper = sorted(paths, key=lambda p: (coll_of(p) is not None, dd.has_copy_mark(p), not dd.camera_name(p),
                                                  p.count("/"), p))[0]
            for p in colls:
                if p == keeper:
                    continue
                c = coll_of(p)
                if coll_of(keeper) == c:
                    continue                  # twice inside the collection: dedupe's work, not this
                self.add_copy(self.collections[c][0], p, recs[p], keeper, recs[keeper], True, c)
        for c, (d, album) in self.collections.items():
            self.plan_collection_album(d, c, album)

    def add_copy(self, d, src, rec, keeper, krec, takeover, coll, why=None, no_takeover=(), same_photo=False):
        """src to the holding folder; with takeover the photo that stays takes its album places (not those in
        no_takeover, album ids: the copy was wrong there; undo still puts it back into all)."""
        p = self.protected(src)
        if p:
            d.notes.append("%s stays: %s" % (self.rel(src), p))
            return
        if not self.claim(d, src):
            return
        albums = [ref(o, al, iid) for o, al, iid in self.albums.of_path.get(src, ())]
        d.ops.append({"op": "copy", "src": src, "size": rec["s"], "mtime": rec["m"], "keeper": keeper,
                      "keeper_size": krec["s"], "keeper_mtime": krec["m"], "keeper_item": None,
                      "albums": albums, "takeover": takeover, "collection": coll,
                      "no_takeover": [a["id"] for a in albums if a["id"] in no_takeover], "same_photo": same_photo,
                      "why": "the same %s as %s%s" % ("photo" if same_photo else "file", self.rel(keeper),
                                                    "; " + why if why else "")})

    def plan_collection_album(self, d, folder, album_text):
        copies = [op for op in d.ops if op["op"] == "copy" and op["collection"] == folder]
        going = {op["src"] for op in copies}
        own = [p for p, _st in pc.walk_files(folder) if p not in going and          # keep_as_is subfolders too
               pc.kind_of(os.path.splitext(p)[1][1:].lower()) and self.me.rec(p)]
        keepers = OrderedDict((op["keeper"], 1) for op in copies)
        existing = [(o, al) for o, al in self.albums.albums if o == self.me.user and self.made_from(al, folder)]
        if album_text and not existing:
            existing = [(o, al) for o, al in self.albums.find(album_text.replace("{years}", "").strip())
                        if o == self.me.user] if "{years}" not in album_text else []
        if existing:
            o, al = existing[0]
            d.notes.append("album: “%s” (there already); the event photos take the places of the copies" %
                           html.unescape(al.name))
            return
        sources = {top_of(k, self.me.photos) for k in keepers}
        if not own and len(sources) <= 1:
            d.notes.append("no album: every photo of the folder is a copy of %s" % (
                self.rel(next(iter(sources))) if sources else "nothing"))
            return
        per_year = Counter(pc.day_of(self.me.rec(p)).year for p in own + list(keepers) if dated(self.me.rec(p)))
        years = sorted(per_year)
        span = "" if not years else (str(years[0]) if years[0] == years[-1] else "%d–%d" % (years[0], years[-1]))
        if album_text:
            name = " ".join(album_text.replace("{years}", span).split())
        else:
            date = at.folder_date(os.path.basename(folder))
            name = "%s %s" % (date or span, at.clean_title(ac.strip_date(ac.tidy_folder_name(os.path.basename(folder)))))
        gone = self.made_before.get(folder)
        if gone is not None and not any(str(al.id) == str(gone) for _o, al in self.albums.albums):
            d.notes.append("the album an earlier run made for this folder was deleted since: not made again")
            d.ops[:] = [op for op in d.ops if op.get("collection") != folder]
            return
        mine = [al for o, al in self.albums.find(name) if o == self.me.user] or \
            [al for o, al in self.albums.albums if o == self.me.user and str(al.id) == str(self.made_before.get(folder))]
        if mine:
            # made before (e.g. by apply --test): it holds the folder's photos and the event photos already
            d.notes.append("album: “%s” (there already)" % html.unescape(mine[0].name))
            return
        if "{years}" in (album_text or "") and len(years) > 1:
            d.notes.append("years of the album: " + ", ".join("%d (%d)" % (y, per_year[y]) for y in years))
        ids, missing = [], []
        for p in own + list(keepers):
            iid = self.item_id(p)
            if iid is None:
                missing.append(p)
            else:
                ids.append(iid)
        if missing:
            d.problems.append("%s not in Synology Photos yet (not indexed): no album, the copies stay; scan again "
                              "later" % sc.plural(len(missing), "photo"))
            d.ops[:] = [op for op in d.ops if op.get("collection") != folder]
            return
        d.ops.insert(0, {"op": "create", "folder": folder, "name": name.strip(), "items": ids,
                         "share": [o.user for o in self.others], "role": self.tcfg.share_role,
                         "why": "%s of the folder, %s for its copies" % (
                             sc.plural(len(own), "photo"), sc.plural(len(keepers), "event photo"))})
        if len(name) > ac.LONG_NAME:
            d.notes.append("album name over %d characters (cut off on the phone): %s" % (ac.LONG_NAME, name))

    def move_op(self, d, src, dst_folder, why, out_folder=None, out_albums=None, into=None):
        """A photo into another folder of the same home (album places are kept by Synology Photos); it leaves the
        albums made from out_folder, and the albums out_albums names."""
        p = self.protected(src)
        if p:
            d.notes.append("%s stays: %s" % (self.rel(src), p))
            return
        dst = os.path.join(self.existing(dst_folder), os.path.basename(src))
        rec = self.rec(src)
        out = []
        for o, al, iid in self.albums.of_path.get(src, ()):
            if (out_folder and self.made_from(al, out_folder)) or any(a == (o, al) for a in out_albums or ()):
                out.append(ref(o, al, iid))
        if os.path.lexists(dst):
            drec = self.rec(dst) if os.path.isfile(dst) else None
            try:
                same = bool(drec) and drec.get("s") == rec.get("s") and pc.file_sha1(src) == pc.file_sha1(dst)
            except OSError:
                same = False
            if same:
                # its twin is there already: this one goes to the holding folder; the twin takes its other places
                self.add_copy(d, src, rec, dst, drec, True, None, why, no_takeover={a["id"] for a in out})
                return
            if drec and pc.clearly_same(pc.Entry(src, rec), pc.Entry(dst, drec)) and \
                    abs(pc.aspect(rec) - pc.aspect(drec)) < 0.02:
                if pc.pixels(rec) > pc.pixels(drec):
                    # the same photo, smaller, in the target folder: it goes, this one takes its place
                    self.add_copy(d, dst, drec, src, rec, True, None, "a smaller copy of the same photo (%s; the one "
                                  "coming in %s)" % (dims(drec), dims(rec)), same_photo=True)
                    if d.ops and d.ops[-1].get("src") == dst:
                        self.move_op_plain(d, src, dst, rec, why, out, into)
                else:
                    self.add_copy(d, src, rec, dst, drec, True, None, "%s; this one is the same photo, %s (there %s)" % (
                        why, dims(rec), dims(drec)), no_takeover={a["id"] for a in out}, same_photo=True)
                return
            d.problems.append("%s: a different photo of that name is in %s: stays (this one %s, %s; that one %s, %s)" % (
                self.rel(src), self.rel(os.path.dirname(dst)), shot_text(rec), dims(rec),
                shot_text(drec) if drec else "?", dims(drec) if drec else "?"))
            return
        self.move_op_plain(d, src, dst, rec, why, out, into)

    def move_op_plain(self, d, src, dst, rec, why, out, into):
        if not self.claim(d, src):
            return
        d.ops.append({"op": "move", "src": src, "dst": dst, "size": rec["s"], "mtime": rec["m"], "out": out,
                      "into": into or [], "item": self.albums.id_of.get(src), "why": why})

    def plan_home(self, d):
        top = self.folder(d, d.text)
        if not top:
            return
        fs = [f for f in self.by_top.get(top, ())]
        # the trip's days away from all of you (her folder of the same name too), as the sanity check counts them
        for h in self.others:
            twin = resolve(h.photos, os.path.basename(top))
            if twin and os.path.isdir(twin):
                for path, _st in pc.walk_files(twin):
                    r = h.rec(path)
                    if r and pc.kind_of(os.path.splitext(path)[1][1:].lower()):
                        fs.append(sc.F(path, r, h.user, "folder", twin, h))
        away = [f for f in sc.home_on_trip(fs, self.cfg) if pc.inside(f.path, top) and f.path not in self.claimed]
        if not away:
            d.notes.append("no photo taken at home outside the days away")
        for f in sorted(away, key=lambda f: f.path):
            ev = self.event_of(f, {top})
            if ev:
                self.move_op(d, f.path, ev, "taken at home on %s, the time of “%s”" % (
                    sc.fmt_day(f.day()), os.path.basename(ev)), out_folder=top)
            elif f.day() >= HOME_SINCE:
                self.move_op(d, f.path, self.home_month(f.day()), "taken at home on %s" % sc.fmt_day(f.day()),
                             out_folder=top)
            else:
                d.notes.append("%s stays: before April 2014, no home month" % self.rel(f.path))

    def plan_sort(self, d):
        folder = self.folder(d, d.text, must=False)
        if not folder:
            done = resolve(self.me.photos, "%s %s" % (d.text.strip(), self.cfg.home_name))
            d.notes.append("renamed already: “%s”" % os.path.basename(done) if done and os.path.isdir(done)
                           else "the folder is not there (any more): nothing to do")
            return
        name = os.path.basename(folder)
        if sc.title_of(name) or pc.folder_date(name) is None:
            d.problems.append("not a folder named only with a date")
            return
        if self.old_scans(folder):
            d.problems.append("old scans (%s): left alone" % self.old_scans(folder))
            return
        targets = []
        for path, rec in self.files:
            if not pc.inside(path, folder) or path in self.claimed:
                continue                      # copies an earlier line takes out

            f = sc.F(path, rec, self.me.user, "folder", folder, self.me)
            ev = self.event_of(f, {folder})
            if ev:
                targets.append((path, ev, "%s, the time and place of “%s”" % (sc.fmt_day(f.day()), os.path.basename(ev))))
            elif f.day() and f.day() >= HOME_SINCE and pc.side_of(rec, self.cfg) == "home":
                targets.append((path, self.home_month(f.day()), "taken at home on %s" % sc.fmt_day(f.day())))
            else:
                why = "no date inside" if not f.day() else ("no GPS" if "lat" not in rec else (
                    "taken away from home, no event that day" if pc.side_of(rec, self.cfg) == "away"
                    else "before April 2014"))
                d.notes.append("%s stays: %s" % (self.rel(path), why))
                targets.append((path, None, why))
        dests = {t for _p, t, _w in targets}
        if len(dests) == 1 and None not in dests:
            dst = next(iter(dests))
            if sc.home_month(os.path.basename(dst), self.cfg.home_name) and not os.path.lexists(self.existing(dst)) \
                    and dst not in self.renames \
                    and not any(self.protected(p) for p, _t, _w in targets) and \
                    all(not os.path.dirname(os.path.relpath(p, folder)) for p, _t, _w in targets):
                d.ops.append({"op": "rename", "src": folder, "dst": dst,
                              "why": "all %s taken at home" % sc.plural(len(targets), "photo")})
                self.renames[dst] = folder
                return
        for p, t, why in targets:
            if t:
                self.move_op(d, p, t, why)

    def plan_move(self, d):
        parts = split_parts(d.text, "|")
        main = parts[0]
        if " -> " not in main:
            d.problems.append("expected '<file> -> <folder>'")
            return
        src_rel, dst_rel = [x.strip() for x in main.split(" -> ", 1)]
        src = resolve(self.me.photos, src_rel)
        if src is None or not os.path.isfile(src):
            d.problems.append("file not found: %s" % src_rel)
            return
        dst = resolve(self.me.photos, dst_rel) or os.path.join(self.me.photos, dst_rel.strip("/"))
        outs, into = [], []
        for p in parts[1:]:
            low = p.lower()
            if low.startswith("out of "):
                hits = self.find_album(p[7:])
                if len(hits) != 1:
                    d.problems.append("album %s: %s" % (p[7:], "not found" if not hits else "more than one"))
                    return
                outs.append(hits[0])
            elif low.startswith("into "):
                hits = self.find_album(p[5:])
                if len(hits) != 1:
                    d.problems.append("album %s: %s" % (p[5:], "not found" if not hits else "more than one"))
                    return
                into.append(ref(*hits[0]))
            else:
                d.problems.append("unknown part %r" % p)
                return
        self.move_op(d, src, dst, d.why or "decided", out_albums=outs, into=into)

    def plan_rename(self, d):
        parts = split_parts(d.text, "|")
        if " -> " not in parts[0] or any(p.lower() != "relink premiere" for p in parts[1:]):
            d.problems.append("expected '<folder> -> <new name>' or '… | relink Premiere'")
            return
        relink = len(parts) > 1
        old_rel, new = [x.strip() for x in parts[0].split(" -> ", 1)]
        old = self.folder(d, old_rel, must=False)
        if not old:
            parent = resolve(self.me.photos, os.path.dirname(old_rel.strip("/"))) if "/" in old_rel.strip("/") \
                else self.me.photos
            done = resolve(parent, new) if parent and new and "/" not in new else None
            if done and os.path.isdir(done):
                d.notes.append("renamed already: “%s”" % os.path.basename(done))
            else:
                d.problems.append("folder not found: %s" % old_rel)
            return
        if not old or not new or "/" in new:
            if old:
                d.problems.append("the new name must be a name, not a path")
            return
        dst = os.path.join(os.path.dirname(old), new)
        target = resolve(os.path.dirname(old), new)
        if target and target != old:
            # merge: each file into the folder of that name; an identical file of the same name goes as a copy
            for path, _st in pc.walk_files(old, include_all=False):
                if pc.kind_of(os.path.splitext(path)[1][1:].lower()) is None:
                    continue
                to = os.path.join(target, os.path.relpath(path, old))
                if os.path.lexists(to):
                    try:
                        same = pc.file_sha1(path) == pc.file_sha1(to)
                    except OSError:
                        same = False
                    if same:
                        self.add_copy(d, path, self.rec(path), to, self.rec(to), True, None)
                    else:
                        d.problems.append("%s: a different file of that name is in “%s”: stays" % (
                            self.rel(path), new))
                    continue
                self.move_op(d, path, os.path.dirname(to), "merged into “%s”" % new)
            return
        files = [p for p, _st in pc.walk_files(old)]
        used = [p for p in files if premiere_key(p) in self.premiere and not any(pc.inside(p, x) for x in self.side)]
        bad = [p for p in files if self.protected(p) and not (relink and p in used)]
        if bad:
            d.problems.append("%s stays: %s%s" % (self.rel(bad[0]), self.protected(bad[0]), "" if relink or bad[0] not in used
                                                 else " (add '| relink Premiere' to rename it anyway)"))
            return
        if used:
            projects = sorted({n for p in used for n in self.premiere[premiere_key(p)]})
            d.notes.append("%s %s %s in it: Premiere asks for %s when the project is opened again; relinking one "
                           "file finds the others in the renamed folder" % (
                               ", ".join(projects), "uses" if len(projects) == 1 else "use",
                               sc.plural(len(used), "file"), "it" if len(used) == 1 else "them"))
        d.ops.append({"op": "rename", "src": old, "dst": dst, "why": d.why or "the name by the rule"})
        self.renames[dst] = old

    def plan_versions(self, d):
        hits = self.find_album(d.text)
        if len(hits) != 1:
            d.problems.append("album %s" % ("not found" if not hits else "found more than once"))
            return
        owner, al = hits[0]
        looks = dd.Looks()
        main = self.albums.main_folder(al, [h.photos for h in self.homes])
        items = [(it.path, self.rec(it.path), it.id) for it in al.items if it.path and self.rec(it.path)]
        shots = defaultdict(list)
        for p, r, iid in items:
            k = pc.shot_key(r)
            if k:
                shots[k].append((p, r, iid))
        hasher = dd.Hasher()
        found = 0
        for k, g in sorted(shots.items()):
            if len(g) < 2:
                continue
            if any(self.old_scans(p) for p, _r, _i in g):
                d.notes.append("%s: old scans, left alone" % self.rel(g[0][0]))
                continue
            # identical files (two items): the one in the album's own folder stays
            same = hasher.groups([(p, r) for p, r, _i in g])
            ids = {p: i for p, _r, i in g}
            gone = set()
            for grp in same:
                found += 1
                ps_ = sorted((p for p, _r in grp), key=lambda p: (not (main and pc.inside(p, main)),
                                                                  "/mobilebackup/" in p.lower(), dd.has_copy_mark(p),
                                                                  not camera_folder(p, self.rec(p)), p))
                for p in ps_[1:]:
                    self.album_out(d, owner, al, ids[p], p, "the same file as %s, which stays" % self.rel(ps_[0]))
                    gone.add(p)
            rest = [(p, r, i) for p, r, i in g if p not in gone]
            if len(rest) < 2:
                continue
            es = [pc.Entry(p, r) for p, r, _i in rest]
            if not all(pc.clearly_same(es[0], e) for e in es[1:]):
                continue
            found += 1
            stay, why = self.better_version(rest, looks)
            if stay is None:
                d.notes.append("%s and %s: both stay (%s)" % (self.rel(rest[0][0]), os.path.basename(rest[1][0]), why))
                continue
            for p, _r, iid in rest:
                if p != stay:
                    self.album_out(d, owner, al, iid, p, "%s stays in the album (%s)" % (os.path.basename(stay), why))
        if not found:
            d.notes.append("no two versions of one photo in the album (any more)")

    def better_version(self, rest, looks):
        """(path that stays in the album, why) or (None, why both stay)."""
        a, ra, _ = rest[0]
        for b, rb, _ in rest[1:]:
            why = looks.why_not(a, ra, b, rb)
            if why and not why.startswith("brighter"):
                return None, why.split(":")[0]
        edits = [x for x in rest if dd.is_edit(x[0], x[1])]
        if edits:
            return edits[0][0], "the edit"
        if any(looks.why_not(a, ra, b, rb) for b, rb, _ in rest[1:]):       # brighter or retouched
            marked = [x for x in rest if dd.has_copy_mark(x[0])]
            pick = marked[0] if len(marked) == 1 else max(rest, key=lambda x: x[1].get("m", 0))
            return pick[0], "the edit (brighter, darker or retouched; saved later)"
        best = sorted(rest, key=lambda x: (-pc.pixels(x[1]), dd.has_copy_mark(x[0]), not dd.camera_name(x[0]),
                                           -x[1].get("s", 0), x[0]))[0]
        return best[0], "the larger one, without a copy mark"

    def album_out(self, d, owner, al, iid, path, why):
        d.ops.append({"op": "out", "album": ref(owner, al, iid), "path": path, "why": why})

    def plan_out(self, d):
        parts = split_parts(d.text, "|")
        if len(parts) != 2:
            d.problems.append("expected '<album> | <file>'")
            return
        hits = self.find_album(parts[0])
        if len(hits) != 1:
            d.problems.append("album %s" % ("not found" if not hits else "found more than once"))
            return
        owner, al = hits[0]
        want = None
        for h in self.homes:
            p = resolve(h.photos, parts[1])
            if p and os.path.isfile(p):
                want = p
                break
        hit = [it for it in al.items if it.path == want] if want else []
        if not hit:
            if want:
                d.notes.append("not in the album (any more): nothing to do")
            else:
                d.problems.append("file not found: %s" % parts[1])
            return
        self.album_out(d, owner, al, hit[0].id, want, d.why or "decided")

    def plan_album_name(self, d):
        if "=>" not in d.text:
            d.problems.append("expected '<album> => <new name>'")
            return
        old, new = [x.strip() for x in d.text.split("=>", 1)]
        hits = self.find_album(old)
        if len(hits) != 1:
            d.problems.append("album %s" % ("not found" if not hits else "found more than once"))
            return
        owner, al = hits[0]
        if html.unescape(al.name) == new:
            d.notes.append("named so already")
            return
        d.ops.append({"op": "name", "album": ref(owner, al), "old": html.unescape(al.name), "new": " ".join(new.split()),
                      "why": d.why or "decided"})

    def plan_clock(self, d):
        m = CLOCK_RE.match(d.text)
        if not m:
            d.problems.append("expected '<folder>/<first file> … <last file> = YYYY-MM-DD HH:MM'")
            return
        first = resolve(self.me.photos, m.group(1))
        if first is None or not os.path.isfile(first):
            d.problems.append("file not found: %s" % m.group(1))
            return
        frec = self.rec(first)
        if not dated(frec) or frec.get("ds") != "exif":
            d.problems.append("%s has no date from its camera inside" % self.rel(first))
            return
        last = m.group(2).strip() if m.group(2) else os.path.basename(first)
        lo, hi = sorted((file_number(first), file_number(last)))
        when = m.group(3).replace("T", " ")
        when = when if len(when) == 19 else when + ":00"
        try:
            shift = dt.datetime.strptime(when, "%Y-%m-%d %H:%M:%S") - dt.datetime.strptime(frec["d"][:19],
                                                                                          "%Y-%m-%d %H:%M:%S")
        except ValueError:
            d.problems.append("not a date: %s" % m.group(3))
            return
        if abs(shift.total_seconds()) < 1:
            d.notes.append("set right already: %s has that date" % os.path.basename(first))
            return
        folder = os.path.dirname(first)
        for path, _st in sorted(pc.walk_files(folder)):
            if os.path.dirname(path) != folder or not lo <= file_number(path) <= hi:
                continue
            r = self.rec(path)
            if not r or r.get("k") != "photo" or r.get("model") != frec.get("model"):
                continue
            if dated(r) and abs((pc.day_of(r) - pc.day_of(frec)).days) > CLOCK_DAYS:
                d.notes.append("%s stays: its camera date (%s) is from another clock period" % (
                    self.rel(path), r["d"][:10]))
                continue
            if r.get("ds") != "exif":
                d.notes.append("%s stays: no camera date inside" % self.rel(path))
                continue
            p = self.protected(path)
            if p:
                d.notes.append("%s stays: %s" % (self.rel(path), p))
                continue
            if not self.claim(d, path):
                continue
            old = dt.datetime.strptime(r["d"][:19], "%Y-%m-%d %H:%M:%S")
            d.ops.append({"op": "clock", "src": path, "size": r["s"], "mtime": r["m"], "old": r["d"][:19],
                          "new": (old + shift).strftime("%Y-%m-%d %H:%M:%S"),
                          "why": "camera clock off by %s" % fmt_shift(shift)})
        if not d.ops:
            d.problems.append("no photo of %s found from %s to %s" % (frec.get("model"), os.path.basename(first), last))

    def plan_day(self, d):
        m = DAY_RE.match(d.text)
        if not m:
            d.problems.append("expected '<folder> | YYYY-MM-DD -> <folder>'")
            return
        src = self.folder(d, m.group(1).strip())
        dst = self.folder(d, m.group(3).strip())
        if not src or not dst:
            return
        try:
            day = dt.datetime.strptime(m.group(2), "%Y-%m-%d").date()
        except ValueError:
            d.problems.append("not a date: %s" % m.group(2))
            return
        n = 0
        for path, rec in sorted(self.files):
            if not pc.inside(path, src) or path in self.claimed or not dated(rec) or pc.day_of(rec) != day:
                continue
            sub = os.path.dirname(os.path.relpath(path, src))
            self.move_op(d, path, os.path.join(dst, sub) if sub else dst, d.why or "taken on %s" % sc.fmt_day(day),
                         out_folder=src)
            n += 1
        if not n:
            d.notes.append("no photo of %s in the folder (any more)" % sc.fmt_day(day))

    def plan_empty(self, d):
        p = self.folder(d, d.text, must=False)
        if not p:
            d.notes.append("the folder is not there (any more): nothing to do")
            return
        if p == self.me.photos or not pc.empty_tree(p):
            d.problems.append("not empty: has files (Synology's thumbnails don't count)")
            return
        d.ops.append({"op": "empty", "src": p, "why": "only Synology's thumbnails in it"})


def cmd_scan(args, cfg):
    t0 = time.time()
    dpath, decisions = read_decisions(args.user)
    if decisions is None:
        raise pc.ConfigError("no %s next to sanityfix.py" % os.path.basename(dpath))
    s = Scan(args, cfg)
    s.plan(decisions)
    ops = [dict(op, line=d.line) for d in decisions for op in d.ops]
    plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"), "user": args.user,
            "decisions": os.path.basename(dpath), "ops": ops,
            "lines": [{"line": d.line, "kind": d.kind, "text": d.text, "why": d.why, "notes": d.notes,
                       "problems": d.problems} for d in decisions]}
    work = os.path.join(s.ctx.work, WORK_SUB)
    report = build_report(plan, s, decisions, time.time() - t0)
    with pc.AsUser(s.ctx.pw):
        os.makedirs(work, exist_ok=True)
        with open(os.path.join(work, PLAN), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
        with open(os.path.join(work, "report.html"), "w", encoding="utf-8") as f:
            f.write(report)
    log_plan(plan, decisions)
    pc.log("report: %s" % os.path.join(work, "report.html"))
    return 0


def copy_albums(op):
    """What happens to the copy's album places (report text)."""
    nt = set(op.get("no_takeover") or ())
    take = [a["name"] for a in op["albums"] if op["takeover"] and a["id"] not in nt]
    leave = [a["name"] for a in op["albums"] if not op["takeover"] or a["id"] in nt]
    t = "; the photo that stays takes its places in " + ", ".join("“%s”" % n for n in take) if take else ""
    return t + (" (leaves %s)" % ", ".join("“%s”" % n for n in leave) if leave else "")


OP_TEXT = {"copy": ("copy to the holding folder", "copies to the holding folder"),
           "clock": ("photo with its date set right", "photos with their date set right"),
           "create": ("album made", "albums made"), "move": ("photo moved", "photos moved"),
           "rename": ("folder renamed", "folders renamed"), "out": ("photo out of an album", "photos out of albums"),
           "name": ("album renamed", "albums renamed"), "empty": ("empty folder to the holding folder",
                                                              "empty folders to the holding folder")}


def op_count(cnt):
    return ", ".join("%d %s" % (cnt[k], OP_TEXT[k][0] if cnt[k] == 1 else OP_TEXT[k][1])
                     for k in OP_ORDER if cnt[k]) or "nothing to do"


def log_plan(plan, decisions):
    cnt = Counter(op["op"] for op in plan["ops"])
    pc.log("plan (%s): %s" % (plan["decisions"], op_count(cnt)))
    takeovers = sum(1 for op in plan["ops"] if op["op"] == "copy" and op["takeover"] for a in op["albums"]
                    if a["id"] not in (op.get("no_takeover") or ()))
    if takeovers:
        pc.log("  album places the photo that stays takes over: %d" % takeovers)
    for d in decisions:
        if d.kind == "accept":
            continue
        c = Counter(op["op"] for op in d.ops)
        pc.log("  line %d %s: %s%s" % (d.line, d.kind, d.text[:70], ": " + op_count(c) if d.ops else ""))
        for p in d.problems[:10]:
            pc.log("      problem: %s" % p)
        if len(d.problems) > 10:
            pc.log("      … %d more problems in the report" % (len(d.problems) - 10))


def build_report(plan, s, decisions, seconds):
    e = html.escape
    thumbs = pc.Thumbs(s.cfg.report_thumbnails)

    def img(path):
        uri = thumbs.src(path) if path and os.path.isfile(path) else ""
        return '<img src="%s" alt="">' % uri if uri else '<div class="noimg">–</div>'

    p = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Sanity fix</title><style>%s'
         '.row{display:flex;gap:10px;align-items:center;margin:4px 0;font-size:13px;overflow-wrap:anywhere}'
         '.row img,.row .noimg{width:72px;height:54px;object-fit:cover;border-radius:4px;flex:none;background:#e9e4dc}'
         '.prob{color:#9b2c1d}.dec{background:#fff;border-radius:8px;padding:8px 12px;margin:8px 0}'
         '</style></head><body><main>' % pc.CSS]
    p.append("<h1>Sanity fix: %s</h1>" % e(plan["user"]))
    p.append('<p class="muted">%s · %s · %d s · read-only, nothing was changed.</p>' % (
        e(plan["created"].replace("T", " ")), e(plan["decisions"]), round(seconds)))
    cnt = Counter(op["op"] for op in plan["ops"])
    p.append("<p><b>%s.</b></p>" % e(op_count(cnt)))
    probs = sum(len(d.problems) for d in decisions)
    if probs:
        p.append('<p class="prob">%s: see the lines marked below.</p>' % e(sc.plural(probs, "problem")))
    for d in decisions:
        if d.kind == "accept":
            continue
        c = Counter(op["op"] for op in d.ops)
        p.append('<div class="dec"><div><b>%s</b></div>' % e(d.label()))
        if d.why:
            p.append('<div class="muted">%s</div>' % e(d.why))
        p.append("<div>%s</div>" % e(op_count(c)))
        for op in d.ops[:MAX_ROWS]:
            if op["op"] == "copy":
                p.append('<div class="row">%s%s<div>%s → holding<br><span class="muted">%s%s</span></div></div>' % (
                    img(op["src"]), img(op["keeper"]), e(s.rel(op["src"])), e(op["why"]), e(copy_albums(op))))
            elif op["op"] == "move":
                p.append('<div class="row">%s<div>%s → %s<br><span class="muted">%s%s</span></div></div>' % (
                    img(op["src"]), e(s.rel(op["src"])), e(s.rel(os.path.dirname(op["dst"]))), e(op["why"]),
                    (" · leaves " + ", ".join("“%s”" % a["name"] for a in op["out"])) if op["out"] else ""))
            elif op["op"] == "out":
                p.append('<div class="row">%s<div>%s out of “%s”<br><span class="muted">%s</span></div></div>' % (
                    img(op["path"]), e(s.rel(op["path"])), e(op["album"]["name"]), e(op["why"])))
            elif op["op"] == "create":
                p.append("<div>album “%s” (%s), shared with %s</div>" % (e(op["name"]), e(op["why"]),
                                                                      e(", ".join(op["share"]) or "nobody")))
            elif op["op"] == "rename":
                p.append("<div>%s → %s (%s)</div>" % (e(s.rel(op["src"])), e(os.path.basename(op["dst"])), e(op["why"])))
            elif op["op"] == "name":
                p.append("<div>“%s” → “%s”</div>" % (e(op["old"]), e(op["new"])))
            elif op["op"] == "empty":
                p.append("<div>%s → holding</div>" % e(s.rel(op["src"])))
            elif op["op"] == "clock":
                p.append('<div class="row">%s<div>%s: %s → %s<br><span class="muted">%s</span></div></div>' % (
                    img(op["src"]), e(s.rel(op["src"])), e(op["old"]), e(op["new"]), e(op["why"])))
        if len(d.ops) > MAX_ROWS:
            p.append('<div class="muted">… %d more (plan.json)</div>' % (len(d.ops) - MAX_ROWS))
        for n in d.notes[:MAX_ROWS]:
            p.append('<div class="muted">%s</div>' % e(n))
        if len(d.notes) > MAX_ROWS:
            p.append('<div class="muted">… %d more notes (plan.json)</div>' % (len(d.notes) - MAX_ROWS))
        for x in d.problems:
            p.append('<div class="prob">%s</div>' % e(x))
        p.append("</div>")
    p.append("<h2>Next step</h2><p><code>apply --test</code> does one of each kind; look at the folders and albums "
             "named in the log, then <code>apply</code>. <code>undo</code> reverses the last apply.</p>")
    p.append('<p class="muted">sanityfix %s</p></main></body></html>' % VERSION)
    return "".join(p)


# --------------------------------------------------------------------------
# facts: camera clocks and GPS, read-only

NUM_RE = re.compile(r"(\d+)")
# film scans carry the film camera (Negative Lab Pro presets), the scanner or the scan software: no clock, no GPS
FILM_WORDS = ("pentacon", "ikonta", "zeiss ikon", "negative lab", "epson", "coolscan", "noritsu", "frontier")
NEAR_MINUTES = 10                  # a phone photo this close in time, in the same event folder, gives the place


def file_number(path):
    m = NUM_RE.findall(os.path.splitext(os.path.basename(path))[0])
    return int(m[-1]) if m else -1


def software(rec):
    """'Adobe Photoshop Lightroom Classic' from 'Adobe Photoshop Lightroom Classic 13.2 (Windows)'; '' if none."""
    sw = (rec.get("sw") or "").strip()
    return re.split(r"\s+v?\d", sw, 1)[0].strip() if sw else ""


def film_scan(path, rec):
    text = " ".join((rec.get("model") or "", rec.get("sw") or "", os.path.basename(path))).lower()
    return any(w in text for w in FILM_WORDS)


def sources(files):
    """{model: 'phone' | 'camera' | 'film'}: phones set GPS (and their clock) themselves, on most photos."""
    n, g = Counter(), Counter()
    out = {}
    for path, r in files:
        m = r.get("model")
        if not m or r.get("k") != "photo":
            continue
        if film_scan(path, r):
            out[m] = "film"
            continue
        n[m] += 1
        g[m] += "lat" in r
    for m in n:
        if m not in out:
            out[m] = "phone" if g[m] * 2 >= n[m] else "camera"
    return out


def clock_batches(s, kinds):
    """[batch]: per folder and digital camera without GPS, photos more than GAP_DAYS from the folder's main days
    and outside the dates of its name, split where camera time jumps more than GAP_DAYS (a clock set again).
    Phones and film scans are left out (network time; a scan's date is the scan's)."""
    out = []
    for top, fs in sorted(s.by_top.items()):
        name = os.path.basename(top)
        if dd.scan_folder(name, s.dcfg):
            continue                       # old scans: their dates are the scan's
        mainst = sc.main_and_strays(fs)[0]
        if not mainst or sc.is_theme(name, mainst):
            continue
        span = sc.name_span(name)
        lo, hi = mainst[0] - dt.timedelta(days=sc.GAP_DAYS), mainst[1] + dt.timedelta(days=sc.GAP_DAYS)
        by_model = defaultdict(list)
        for f in fs:
            d = f.day()
            if d and kinds.get(f.rec.get("model")) == "camera" and "lat" not in f.rec and not film_scan(f.path, f.rec) \
                    and not lo <= d <= hi and not sc.inside_span(d, span):
                by_model[f.rec["model"]].append(f)
        for model, lst in sorted(by_model.items()):
            lst.sort(key=lambda f: (f.rec["d"], file_number(f.path)))
            batch = []
            for f in lst:
                if batch and (f.day() - batch[-1].day()).days > sc.GAP_DAYS:
                    out.append((top, model, batch, mainst))
                    batch = []
                batch.append(f)
            if batch:
                out.append((top, model, batch, mainst))
    return out


def stamp(rec):
    try:
        return dt.datetime.strptime((rec.get("d") or "")[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def gps_facts(s, kinds, batches):
    """Per photo without GPS, where a place could come from: its own phone copy with GPS (same camera, second and
    name: exact), a phone photo with GPS within NEAR_MINUTES in the same event folder (close), else none.
    Returns ({kind: {model: Counter}}, {model: Counter(software of those without GPS)}, [twins], [nears])."""
    stats, sws = defaultdict(lambda: defaultdict(Counter)), defaultdict(Counter)
    twins, nears = [], []
    clocked = {f.path for _t, _m, b, _s in batches for f in b}       # wrong clock: no time match until fixed
    phone = defaultdict(list)                  # (model, second) -> [(path, rec)] in the phone backup
    for side in s.side:
        if os.path.basename(side).lower() not in s.side_names:
            continue
        for path, _st in pc.walk_files(side):
            if pc.kind_of(os.path.splitext(path)[1][1:].lower()) != "photo":
                continue
            r = s.me.rec(path)
            if r and r.get("model") and r.get("d") and "lat" in r:
                phone[(r["model"], r["d"][:19])].append((path, r))
    near = defaultdict(list)                   # top folder -> [(time, path, rec)] of GPS photos
    for top, fs in s.by_top.items():
        for f in fs:
            t = stamp(f.rec)
            if t and "lat" in f.rec and f.rec.get("k") == "photo":
                near[top].append((t, f.path, f.rec))
    for path, r in s.files:
        m = r.get("model")
        if r.get("k") != "photo" or not m:
            continue
        kind = kinds.get(m, "camera")
        st = stats[kind][m]
        st["total"] += 1
        if "lat" in r:
            st["gps"] += 1
            continue
        st["nogps"] += 1
        sws[m][software(r) or "(none)"] += 1
        if kind == "film":
            continue                           # no time to match: the event's place only, by hand
        hit = None
        for pp, pr in phone.get((m, (r.get("d") or "")[:19]), ()):
            if pc.clearly_same(pc.Entry(path, r), pc.Entry(pp, pr)):
                hit = (pp, pr)
                break
        if hit:
            st["exact"] += 1
            twins.append((path, hit[0], hit[1]["lat"], hit[1]["lon"]))
            continue
        t, top = stamp(r), top_of(path, s.me.photos)
        if t and top and path not in clocked:
            best = min(((abs((t2 - t).total_seconds()), p2, r2) for t2, p2, r2 in near.get(top, ())),
                       default=None, key=lambda x: x[0])
            if best and best[0] <= NEAR_MINUTES * 60:
                st["near"] += 1
                nears.append((path, best[1], best[2]["lat"], best[2]["lon"], int(best[0] // 60)))
                continue
        st["none"] += 1
    return stats, sws, twins, nears


KIND_TITLE = OrderedDict([("phone", "Phones (GPS by themselves)"), ("camera", "Digital cameras"),
                          ("film", "Film scans (no GPS, no clock: the folder's date)")])


def cmd_facts(args, cfg):
    t0 = time.time()
    s = Scan(args, cfg)
    s.premiere = set()
    s.libs = {}
    s.files, s.by_top = [], defaultdict(list)
    for path, st in pc.walk_files(s.me.photos):
        if pc.kind_of(os.path.splitext(path)[1][1:].lower()) is None or any(pc.inside(path, x) for x in s.side):
            continue
        rec = s.me.rec(path)
        if rec is None:
            continue
        s.files.append((path, rec))
        top = top_of(path, s.me.photos)
        if top:
            s.by_top[top].append(sc.F(path, rec, s.me.user, "folder", top, s.me))
    places = pc.Places(cfg, os.path.join(s.ctx.work, "places.json"))
    places.enabled = False                     # names already looked up only; no lookups from here

    def place(r):
        return places.name(r["lat"], r["lon"]) if "lat" in r else ""

    kinds = sources(s.files)
    batches = clock_batches(s, kinds)
    stats, sws, twins, nears = gps_facts(s, kinds, batches)
    pc.log("camera clocks: %s in %s" % (sc.plural(sum(len(b) for _t, _m, b, _s in batches), "photo"),
                                         sc.plural(len(batches), "batch", "batches")))
    data = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"), "user": args.user,
            "batches": [], "gps": {}, "twins": [[a, b, la, lo] for a, b, la, lo in twins],
            "near": [[a, b, la, lo, mins] for a, b, la, lo, mins in nears]}
    for top, model, b, mainst in batches:
        off = (mainst[0] - b[0].day()).days
        span = (b[-1].day() - b[0].day()).days
        fits = span <= (mainst[1] - mainst[0]).days + 1
        pc.log("  %s · %s · %s, %s … %s: camera %s – %s, the event %s; about %+d days%s" % (
            os.path.basename(top), model, sc.plural(len(b), "photo"), os.path.basename(b[0].path),
            os.path.basename(b[-1].path), sc.fmt_day(b[0].day()), sc.fmt_day(b[-1].day()),
            sc.fmt_range(mainst[0], mainst[1]), off, "" if fits else " (spans longer than the event)"))
        data["batches"].append({"folder": top, "model": model, "files": [f.path for f in b],
                                "camera": [f.rec["d"] for f in b], "event": [str(mainst[0]), str(mainst[1])],
                                "offset_days": off, "fits": fits})
    for kind, title in KIND_TITLE.items():
        tot = Counter()
        for model, st in stats[kind].items():
            tot.update(st)
            data["gps"].setdefault(kind, {})[model] = dict(st, software=dict(sws[model]))
        if not tot:
            continue
        if kind == "phone":
            pc.log("GPS phones: %d photos, %d with GPS" % (tot["total"], tot["gps"]))
        elif kind == "film":
            pc.log("film scans: %s (%s)" % (sc.plural(tot["total"], "photo"), ", ".join(
                "%s %d" % (m, st["total"]) for m, st in sorted(stats[kind].items(), key=lambda kv: -kv[1]["total"]))))
        else:
            pc.log("GPS digital cameras: %d photos, %d with GPS; without: %d from their own phone copy, %d from a "
                   "phone photo within %d minutes, %d none" % (tot["total"], tot["gps"], tot["exact"], tot["near"],
                                                               NEAR_MINUTES, tot["none"]))
            for model, st in sorted(stats[kind].items(), key=lambda kv: -kv[1]["total"]):
                if st["nogps"]:
                    pc.log("  %s: %d without GPS (exact %d, close %d, none %d); written by %s" % (
                        model, st["nogps"], st["exact"], st["near"], st["none"],
                        ", ".join("%s %d" % kv for kv in sws[model].most_common(3))))
    page = facts_report(s, cfg, batches, stats, sws, twins, nears, place, time.time() - t0)
    work = os.path.join(s.ctx.work, WORK_SUB)
    with pc.AsUser(s.ctx.pw):
        os.makedirs(work, exist_ok=True)
        with open(os.path.join(work, "facts.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        with open(os.path.join(work, "facts.html"), "w", encoding="utf-8") as f:
            f.write(page)
    pc.log("report: %s" % os.path.join(work, "facts.html"))
    return 0


def facts_report(s, cfg, batches, stats, sws, twins, nears, place, seconds):
    e = html.escape
    thumbs = pc.Thumbs(max(cfg.report_thumbnails, 3000))

    def tile(path, r, extra=""):
        uri = thumbs.src(path)
        img = '<img src="%s" alt="">' % uri if uri else '<div class="noimg">–</div>'
        return '<div class="t">%s<div>%s<br>%s %s%s</div></div>' % (
            img, e(os.path.basename(path)), e((r.get("d") or "")[5:16]), e(r.get("model") or ""), e(extra))

    p = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Sanity fix facts</title><style>%s'
         '.ts{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0}.t{width:132px;font-size:11px;overflow-wrap:anywhere}'
         '.t img,.t .noimg{width:132px;height:99px;object-fit:cover;border-radius:4px;display:block;background:#e9e4dc}'
         '.dec{background:#fff;border-radius:8px;padding:8px 12px;margin:10px 0}</style></head><body><main>' % pc.CSS]
    p.append("<h1>Camera clocks and GPS: %s</h1>" % e(s.me.user))
    p.append('<p class="muted">%s · %d s · read-only, nothing was changed.</p>' % (
        e(dt.datetime.now().strftime("%Y-%m-%d %H:%M")), round(seconds)))
    p.append("<h2>Camera clocks (%d batches)</h2><p class='muted'>Digital cameras without GPS; phones and film "
             "scans are left out.</p>" % len(batches))
    for top, model, b, mainst in batches:
        p.append('<div class="dec"><b>%s</b> · %s · %s, camera %s – %s; the event %s</div>' % (
            e(os.path.basename(top)), e(model), sc.plural(len(b), "photo"), sc.fmt_day(b[0].day()),
            sc.fmt_day(b[-1].day()), sc.fmt_range(mainst[0], mainst[1])))
        p.append('<div class="ts">%s</div>' % "".join(tile(f.path, f.rec) for f in b[:24]))
        days = defaultdict(list)
        for f in s.by_top[top]:
            if f.day() and mainst[0] <= f.day() <= mainst[1] and f not in b:
                days[f.day()].append(f)
        for day in sorted(days):
            fs = sorted(days[day], key=lambda f: f.rec["d"])
            pick = fs if len(fs) <= 6 else [fs[int(len(fs) * (k + 0.5) / 6)] for k in range(6)]
            where = next((place(f.rec) for f in fs if place(f.rec)), "")
            p.append('<div class="muted">%s · %s%s</div><div class="ts">%s</div>' % (
                sc.fmt_day(day), sc.plural(len(fs), "photo"), (" · " + e(where)) if where else "",
                "".join(tile(f.path, f.rec) for f in pick)))
    p.append("<h2>GPS</h2>")
    for kind, title in KIND_TITLE.items():
        rows = sorted(stats[kind].items(), key=lambda kv: -kv[1]["total"])
        if not rows:
            continue
        p.append("<h3>%s</h3><table class='sum'><tr><th>Camera</th><th>Photos</th><th>GPS</th><th>No GPS</th>"
                 "<th>Own phone copy</th><th>Phone photo ≤ %d min</th><th>None</th><th>Written by (no GPS)</th></tr>"
                 % (e(title), NEAR_MINUTES))
        for model, st in rows:
            p.append("<tr><td>%s</td>%s<td>%s</td></tr>" % (e(model), "".join(
                "<td class='n'>%d</td>" % st[k] for k in ("total", "gps", "nogps", "exact", "near", "none")),
                e(", ".join("%s %d" % kv for kv in sws[model].most_common(3)))))
        p.append("</table>")
    if twins:
        p.append("<h3>Own phone copy with GPS (%d)</h3><ul class='files'>%s</ul>" % (len(twins), "".join(
            "<li>%s ← %s (%.4f, %.4f)</li>" % (e(os.path.relpath(a, s.me.photos)), e(os.path.relpath(b, s.me.photos)),
                                              la, lo) for a, b, la, lo in twins[:300])))
    if nears:
        p.append("<h3>Phone photo with GPS within %d minutes (%d)</h3><ul class='files'>%s</ul>" % (
            NEAR_MINUTES, len(nears), "".join("<li>%s ← %s, %d min (%.4f, %.4f)</li>" % (
                e(os.path.relpath(a, s.me.photos)), e(os.path.basename(b)), mins, la, lo)
                for a, b, la, lo, mins in nears[:300])))
    p.append('<p class="muted">sanityfix %s</p></main></body></html>' % VERSION)
    return "".join(p)


# --------------------------------------------------------------------------
# Synology Photos, as the album's owner

class Photos(object):
    def __init__(self, cfg):
        self.cfg = cfg
        self.apis, self.libs, self.codes = {}, {}, {}

    def api(self, user):
        if user not in self.apis:
            self.apis[user] = at.Api(self.cfg, user)
        return self.apis[user]

    def lib(self, user):
        if user not in self.libs:
            self.libs[user] = ps.Lib(self.cfg, user)
        return self.libs[user]

    def items(self, a):
        return self.api(a["owner"]).album_item_ids(a["id"])

    def add(self, a, iid, as_user=None):
        """Into the album: as its owner; a photo of someone else's by that person, with the album's share code."""
        try:
            self.api(a["owner"]).add(a["id"], [iid])
            return
        except pc.ApiError as err:
            if not as_user or as_user == a["owner"]:
                raise
            first = err
        code = self.share_code(as_user, a["id"])
        if not code:
            raise first
        self.lib(as_user).api.call("SYNO.Foto.Browse.NormalAlbum", "add_item", 1, passphrase=code, item=[iid])

    def share_code(self, user, aid):
        if user not in self.codes:
            self.codes[user] = {s.get("id"): s.get("passphrase") for s in self.lib(user).api.pages(
                "SYNO.Foto.Sharing.Misc", "list_shared_with_me_album", 1, 100)}
        return self.codes[user].get(aid)

    def remove(self, a, iid):
        self.api(a["owner"]).remove(a["id"], [iid])


# --------------------------------------------------------------------------
# apply

def cmd_apply(args, cfg):
    ctx = pc.setup(args, cfg)
    work = os.path.join(ctx.work, WORK_SUB)
    with pc.AsUser(ctx.pw):
        try:
            with open(os.path.join(work, PLAN), encoding="utf-8") as f:
                plan = json.load(f)
        except (OSError, ValueError):
            raise pc.ConfigError("no plan: run scan first")
        lock = pc.Lock(os.path.join(ctx.work, ".lock"))
        lock.__enter__()
        journal = pc.Journal(work)
    try:
        return apply_inner(args, cfg, plan, ctx, work, journal)
    finally:
        journal.close()
        with pc.AsUser(ctx.pw):
            if journal.count == 0:
                os.remove(journal.path)
            else:
                # what this run did is marked in the plan: a later apply (after --test) skips it
                try:
                    tmp = os.path.join(work, PLAN + ".tmp")
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(plan, f, ensure_ascii=False, indent=1)
                    os.replace(tmp, os.path.join(work, PLAN))
                except OSError as err:
                    pc.log("note: plan.json not updated (%s): run scan again before the next apply" % err)
            lock.__exit__()


def live_runs(work):
    """Run ids whose journal is there and not undone."""
    return {os.path.basename(p)[len("journal-"):-len(".jsonl")]
            for p in pc.glob.glob(os.path.join(work, "journal-*.jsonl"))}


def pick_test(ops):
    """One of each kind; the smallest new album with its copies; a copy whose photo takes over an album place."""
    out = []
    creates = sorted((op for op in ops if op["op"] == "create"), key=lambda op: len(op["items"]))
    if creates:
        c = creates[0]
        out.append(c)
        out += [op for op in ops if op["op"] == "copy" and op.get("collection") == c["folder"]]
    copies = sorted((op for op in ops if op["op"] == "copy" and not op.get("collection")),
                    key=lambda op: (not (op["albums"] and op["takeover"]), op["src"]))
    out += copies[:1]
    clocks = [op for op in ops if op["op"] == "clock"]
    if clocks:                            # a clock line as a whole: its first photo is the anchor of a later scan
        out += [op for op in clocks if op.get("line") == clocks[0].get("line")]
    for k in ("move", "rename", "out", "name", "empty"):
        out += [op for op in ops if op["op"] == k][:1]
    # a move into the place of a smaller copy of the same photo needs that copy out first
    for op in [o for o in out if o["op"] == "move"]:
        out += [c for c in ops if c["op"] == "copy" and c["src"] == op["dst"] and c not in out]
    return out


def apply_inner(args, cfg, plan, ctx, work, journal):
    if plan.get("user") != args.user:
        raise pc.ConfigError("the plan was made for %s: run scan again" % plan.get("user"))
    if plan.get("version") != VERSION:
        raise pc.ConfigError("the plan was made by sanityfix %s, this is %s: run scan again" % (
            plan.get("version"), VERSION))
    live = live_runs(work) - {journal.run_id}
    before = [op for op in plan["ops"] if op.get("done") in live]
    ops = [op for op in plan["ops"] if op.get("done") not in live]
    for op in ops:
        op.pop("done", None)                  # its run was undone: to do again
    if args.test:
        ops = pick_test(ops)
    pc.log("apply%s: %d steps from the scan of %s" % (" --test" if args.test else "", len(ops), plan["created"]))
    if before:
        pc.log("  %d steps done already by %s (not repeated)" % (
            len(before), ", ".join(sorted({"the run " + op["done"] for op in before}))))
    made = {op["folder"]: op["album_id"] for op in before if op["op"] == "create" and op.get("album_id")}
    # folders an earlier run (the test) renamed: the paths of the steps still to do follow them
    renamed = sorted(((op["src"], op["dst"]) for op in before if op["op"] == "rename"), key=lambda x: -len(x[0]))
    for op in ops:
        for k in ("src", "keeper", "dst", "path"):
            for a, b in renamed:
                if op.get(k) and (op[k] == a or op[k].startswith(a + "/")):
                    op[k] = b + op[k][len(a):]
                    break
    photos = Photos(cfg)
    done, left = Counter(), []
    holding = os.path.join(work, "holding", journal.run_id)
    touched = set()
    tested = []

    def gone(path):
        return not os.path.lexists(path)

    # 1. album names
    for op in [o for o in ops if o["op"] == "name"]:
        try:
            photos.api(op["album"]["owner"]).rename(op["album"]["id"], op["new"])
            journal.write(op="name", album=op["album"], old=op["old"], new=op["new"])
            op["done"] = journal.run_id
            done["name"] += 1
            tested.append("album “%s” is now “%s”" % (op["old"], op["new"]))
        except pc.ApiError as err:
            left.append((op, "renaming the album: %s" % err))
    # 1b. dates of photos whose camera clock was wrong (photocleanup's own writer: checked after writing)
    with pc.AsUser(ctx.pw):
        for op in [o for o in ops if o["op"] == "clock"]:
            it = _Ctx()
            it.path, it.rec, it.new = op["src"], {"s": op["size"], "m": op["mtime"]}, op["new"]
            try:
                pc.fix_one(it, ctx, holding, journal)
                op["done"] = journal.run_id
                done["clock"] += 1
                tested.append("%s: %s → %s" % (os.path.relpath(op["src"], ctx.photos), op["old"], op["new"]))
            except (OSError, ValueError) as err:
                left.append((op, "date not written: %s" % err))
    # 2. new albums of collection folders (shared like the others)
    for op in [o for o in ops if o["op"] == "create"]:
        api = photos.api(args.user)
        try:
            aid = api.create(op["name"], op["items"])
        except pc.ApiError as err:
            left.append((op, "making the album: %s" % err))
            continue
        journal.write(op="create", album=aid, owner=args.user, name=op["name"], folder=op["folder"])
        op["done"], op["album_id"] = journal.run_id, aid
        made[op["folder"]] = aid
        done["create"] += 1
        tested.append("album “%s” made" % op["name"])
        for who in op["share"]:
            try:
                member = api.member_id(who)
                if member is None:
                    raise pc.ApiError("user %s not found" % who)
                api.share(aid, member, op["role"])
            except pc.ApiError as err:
                pc.log("  note: album “%s” not shared with %s (%s): share it by hand" % (op["name"], who, err))
    # 3. copies: the photo that stays into the copy's albums (checked), then the copy to the holding folder
    copies = []
    with pc.AsUser(ctx.pw):
        for op in [o for o in ops if o["op"] == "copy"]:
            if op.get("collection") and op["collection"] not in made and any(
                    o["op"] == "create" and o["folder"] == op["collection"] for o in plan["ops"]):
                left.append((op, "its album was not made"))
                continue
            if not pc.unchanged(op["src"], op["size"], op["mtime"]):
                if gone(op["src"]):
                    done["already gone"] += 1
                else:
                    left.append((op, "changed since the scan"))
                continue
            if not pc.unchanged(op["keeper"], op["keeper_size"], op["keeper_mtime"]):
                left.append((op, "the photo that stays changed or is gone since the scan"))
                continue
            try:
                if not op.get("same_photo") and pc.file_sha1(op["src"]) != pc.file_sha1(op["keeper"]):
                    left.append((op, "no longer the same file"))
                    continue
            except OSError as err:
                left.append((op, "reading: %s" % err))
                continue
            copies.append(op)
    present, failed = {}, {}
    lib = photos.lib(args.user)
    ok = []
    for op in copies:
        need = [a for a in op["albums"] if op["takeover"] and a["id"] not in (op.get("no_takeover") or ())]
        if need and op.get("keeper_item") is None:
            try:
                op["keeper_item"] = lib.item_id(os.path.relpath(op["keeper"], ctx.photos))
            except pc.ApiError:
                op["keeper_item"] = None
            if op["keeper_item"] is None:
                left.append((op, "the photo that stays is not in Synology Photos (not indexed)"))
                continue
        bad = []
        for a in need:
            if a["id"] in failed:
                bad.append(a)
                continue
            try:
                if a["id"] not in present:
                    present[a["id"]] = photos.items(a)
                had = op["keeper_item"] in present[a["id"]]
                if not had:
                    photos.add(a, op["keeper_item"], args.user)
                    present[a["id"]] = photos.items(a)
                    if op["keeper_item"] not in present[a["id"]]:
                        raise pc.ApiError("not in the album after adding")
                    done["album places taken over"] += 1
                journal.write(op="add", album=a, item=op["keeper_item"], added=not had, src=op["src"],
                              keeper=op["keeper"])
            except pc.ApiError as err:
                failed[a["id"]] = str(err)
                bad.append(a)
        if bad:
            left.append((op, "album %s: %s; the copy stays" % (", ".join(a["name"] for a in bad),
                                                             "; ".join(sorted({failed.get(a["id"], "?") for a in bad})))))
            continue
        ok.append(op)
    with pc.AsUser(ctx.pw):
        for op in ok:
            dst = os.path.join(holding, "removed", os.path.relpath(op["src"], ctx.home))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                pc.move(op["src"], dst)
                journal.write(op="move", src=op["src"], dst=dst, kind="copy",
                              albums=[a for a in op["albums"]])
                op["done"] = journal.run_id
                touched.add(os.path.dirname(op["src"]))
                done["copy"] += 1
                tested.append("%s → holding (%s stays)" % (os.path.relpath(op["src"], ctx.photos),
                                                           os.path.relpath(op["keeper"], ctx.photos)))
            except OSError as err:
                left.append((op, "moving: %s" % err))
    # 4. photos out of albums (the files stay)
    for op in [o for o in ops if o["op"] == "out"]:
        a = op["album"]
        try:
            if a["item"] in photos.items(a):
                photos.remove(a, a["item"])
                journal.write(op="out", album=a, item=a["item"], path=op["path"])
                op["done"] = journal.run_id
                done["out"] += 1
                tested.append("%s out of “%s”" % (op["path"], a["name"]))
        except pc.ApiError as err:
            left.append((op, "out of the album: %s" % err))
    # 5. moves inside Photos (albums go with the photo): first out of the albums named, then the move
    for op in [o for o in ops if o["op"] == "move"]:
        with pc.AsUser(ctx.pw):
            if not pc.unchanged(op["src"], op["size"], op["mtime"]):
                left.append((op, "changed or gone since the scan"))
                continue
            if os.path.lexists(op["dst"]):
                left.append((op, "%s exists already" % op["dst"]))
                continue
        try:
            for a in op["out"]:
                if a["item"] in photos.items(a):
                    photos.remove(a, a["item"])
                    journal.write(op="out", album=a, item=a["item"], path=op["src"])
        except pc.ApiError as err:
            left.append((op, "out of the album: %s; the photo stays" % err))
            continue
        with pc.AsUser(ctx.pw):
            try:
                pc.makedirs_logged(os.path.dirname(op["dst"]), journal, ctx.photos)
                pc.move(op["src"], op["dst"])
                journal.write(op="move", src=op["src"], dst=op["dst"], kind="move")
                op["done"] = journal.run_id
                touched.add(os.path.dirname(op["src"]))
                done["move"] += 1
                tested.append("%s → %s%s" % (os.path.relpath(op["src"], ctx.photos),
                                             os.path.relpath(os.path.dirname(op["dst"]), ctx.photos),
                                             (" (out of %s)" % ", ".join("“%s”" % a["name"] for a in op["out"]))
                                             if op["out"] else ""))
            except OSError as err:
                left.append((op, "moving: %s" % err))
                continue
        for a in op.get("into") or []:
            iid = op.get("item")
            try:
                if iid is None:
                    lib.forget()
                    iid = lib.item_id(os.path.relpath(op["dst"], ctx.photos))
                if iid is None:
                    raise pc.ApiError("not indexed yet")
                if iid not in photos.items(a):
                    photos.add(a, iid, args.user)
                    journal.write(op="into", album=a, item=iid, path=op["dst"])
            except pc.ApiError as err:
                pc.log("  note: %s not added to “%s” (%s): Album Pairs or by hand" % (op["dst"], a["name"], err))
    # 6. folder renames
    with pc.AsUser(ctx.pw):
        for op in [o for o in ops if o["op"] == "rename"]:
            if not os.path.isdir(op["src"]):
                left.append((op, "the folder is gone"))
                continue
            if pc.empty_tree(op["src"]):
                left.append((op, "nothing left in it (it goes to the holding folder as an empty folder)"))
                touched.add(op["src"])
                continue
            if os.path.lexists(op["dst"]):
                left.append((op, "%s exists already" % os.path.basename(op["dst"])))
                continue
            try:
                pc.move(op["src"], op["dst"])
                journal.write(op="rename", src=op["src"], dst=op["dst"])
                op["done"] = journal.run_id
                done["rename"] += 1
                tested.append("folder %s → %s" % (os.path.basename(op["src"]), os.path.basename(op["dst"])))
            except OSError as err:
                left.append((op, "renaming: %s" % err))
    # 7. empty folders (decided, and the ones this run left without files) to the holding folder
    with pc.AsUser(ctx.pw):
        tops, decided = set(), {}
        for op in [o for o in ops if o["op"] == "empty"]:
            if os.path.isdir(op["src"]) and pc.empty_tree(op["src"]):
                tops.add(op["src"])
                decided[op["src"]] = op
            else:
                left.append((op, "not empty any more, or gone"))
        for d in touched:
            if not (pc.inside(d, ctx.photos) and d != ctx.photos and pc.empty_tree(d)):
                continue
            while os.path.dirname(d) != ctx.photos and pc.empty_tree(os.path.dirname(d)):
                d = os.path.dirname(d)
            tops.add(d)
        for d in sorted(tops):
            if any(t != d and pc.inside(d, t) for t in tops) or not os.path.isdir(d):
                continue
            dst = os.path.join(holding, "emptied", os.path.relpath(d, ctx.home))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                pc.move(d, dst)
                journal.write(op="move", src=d, dst=dst, kind="emptied")
                for src, op in decided.items():
                    if src == d or pc.inside(src, d):
                        op["done"] = journal.run_id
                done["empty"] += 1
                tested.append("empty folder %s → holding" % os.path.relpath(d, ctx.photos))
            except OSError as err:
                pc.log("  note: %s is empty, but could not be moved (%s)" % (d, err))
    pc.log("done: %s%s" % (op_count(done), "".join(", %d %s" % (done[k], k) for k in ("album places taken over",
                                                                                     "already gone") if done[k])))
    for why, n in sorted(Counter(w for _o, w in left).items()):
        pc.log("  not done: %d × %s" % (n, why))
    for op, why in left[:30]:
        pc.log("    line %s %s: %s" % (op.get("line"), op["op"], why))
    if args.test:
        for t in tested:
            pc.log("test: %s" % t)
        if journal.count:
            pc.log("test run finished: check the folders and albums above and PhotoCleanup/SanityFix/holding; "
                   "'undo' reverses it")
    return 1 if left else 0


# --------------------------------------------------------------------------
# undo

def cmd_undo(args, cfg):
    ctx = pc.setup(args, cfg)
    work = os.path.join(ctx.work, WORK_SUB)
    with pc.AsUser(ctx.pw):
        journals = sorted(pc.glob.glob(os.path.join(work, "journal-*.jsonl")), key=pc.journal_order)
        if not journals:
            pc.log("nothing to undo")
            return 0
        path = journals[-1]
        with open(path, encoding="utf-8") as f:
            ops = [json.loads(line) for line in f if line.strip()]
        lock = pc.Lock(os.path.join(ctx.work, ".lock"))
        lock.__enter__()
    try:
        return undo_inner(args, cfg, ctx, work, path, ops)
    finally:
        with pc.AsUser(ctx.pw):
            lock.__exit__()


def undo_inner(args, cfg, ctx, work, path, ops):
    """Files and folders back; once Synology Photos has indexed the copies, into their albums again; the photos
    that stayed out of the albums they were put into; albums made are deleted, names and album places restored.
    Can run again after a problem."""
    run_id = os.path.basename(path)[len("journal-"):-len(".jsonl")]
    pc.log("undo %s: %d steps" % (os.path.basename(path), len(ops)))
    problems, back = [], set()
    photos = Photos(cfg)
    with pc.AsUser(ctx.pw):
        for op in reversed(ops):
            if op["op"] in ("patch", "tiffappend", "replace"):
                try:
                    pc.reverse_op(op)             # a date written into a photo (clock), as fixdates undoes it
                except (OSError, ValueError) as err:
                    problems.append("date back in %s: %s" % (op.get("path") or op.get("target"), err))
                continue
            if op["op"] in ("move", "rename"):
                try:
                    if os.path.lexists(op["dst"]) and not os.path.lexists(op["src"]):
                        os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
                        pc.move(op["dst"], op["src"])
                        back.add(op["src"])
                    elif os.path.lexists(op["src"]) and not os.path.lexists(op["dst"]):
                        back.add(op["src"])
                    else:
                        problems.append("can't move back %s" % op["dst"])
                except OSError as err:
                    problems.append("moving back %s: %s" % (op["src"], err))
            elif op["op"] == "mkdir":
                try:
                    if os.path.isdir(op["path"]) and pc.empty_tree(op["path"]):
                        eadir = os.path.join(op["path"], "@eaDir")
                        if os.path.isdir(eadir) and not os.listdir(eadir):
                            os.rmdir(eadir)
                        if not os.listdir(op["path"]):
                            os.rmdir(op["path"])
                except OSError as err:
                    problems.append("removing the folder %s: %s" % (op["path"], err))
    # albums: copies back in (once indexed), photos that stayed out again, albums made deleted, names back
    lib = photos.lib(args.user)
    want = {op["src"]: op["albums"] for op in ops if op["op"] == "move" and op.get("kind") == "copy" and op.get("albums")
            and op["src"] in back}
    ids, deadline = {}, time.time() + WAIT_MINUTES * 60
    while want:
        for src in sorted(set(want) - set(ids)):
            try:
                iid = lib.item_id(os.path.relpath(src, ctx.photos))
            except pc.ApiError:
                iid = None
            if iid is not None:
                ids[src] = iid
        if not (set(want) - set(ids)) or time.time() > deadline:
            break
        lib.forget()
        time.sleep(15)
    made = {op["album"] for op in ops if op["op"] == "create"}
    for src, albums in want.items():
        for a in albums:
            if a["id"] in made:
                continue
            try:
                if src not in ids:
                    raise pc.ApiError("the copy is back but not indexed by Synology Photos yet")
                if ids[src] not in photos.items(a):
                    photos.add(a, ids[src], args.user)
            except pc.ApiError as err:
                problems.append("album %s, %s: %s" % (a["name"], os.path.basename(src), err))
    for op in reversed(ops):
        try:
            if op["op"] == "add" and op["added"] and op["album"]["id"] not in made:
                if op["item"] in photos.items(op["album"]):
                    photos.remove(op["album"], op["item"])
            elif op["op"] == "into":
                if op["item"] in photos.items(op["album"]):
                    photos.remove(op["album"], op["item"])
            elif op["op"] == "out":
                if op["item"] not in photos.items(op["album"]):
                    photos.add(op["album"], op["item"], owner_of(op["path"], args.user, ctx))
            elif op["op"] == "name":
                photos.api(op["album"]["owner"]).rename(op["album"]["id"], op["old"])
            elif op["op"] == "create":
                photos.api(op["owner"]).delete_album(op["album"])
        except pc.ApiError as err:
            problems.append("%s, album %s: %s" % (op["op"], (op.get("album") or {}).get("name", op.get("name")), err))
    for p in problems:
        pc.log("  problem: %s" % p)
    with pc.AsUser(ctx.pw):
        if not problems:
            os.replace(path, path[:-len(".jsonl")] + ".undone")
            base = os.path.join(work, "holding", run_id)
            for d, _dirs, _files in os.walk(base, topdown=False) if os.path.isdir(base) else ():
                if not os.listdir(d):
                    os.rmdir(d)
    pc.log("undo finished%s" % ("" if not problems else " with %d problems (see above); the journal is kept, "
                                "run undo again later" % len(problems)))
    return 1 if problems else 0


def owner_of(path, user, ctx):
    """The DSM user whose Photos hold path (for adding it back to an album by its share code)."""
    if not path or pc.inside(path, ctx.photos):
        return user
    m = re.match(r"^/volume\d+/homes/([^/]+)/", path)
    return m.group(1) if m else user


# --------------------------------------------------------------------------

def main(argv=None):
    global HOME_SINCE
    ap = argparse.ArgumentParser(description="Does what was decided about the sanity check's findings")
    ap.add_argument("command", choices=("scan", "apply", "undo", "facts"))
    ap.add_argument("--user", required=True, help="DSM user whose Photos are fixed")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (photocleanup.conf)")
    ap.add_argument("--test", action="store_true", help="apply: one of each kind")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("sanityfix %s %s --user %s%s (photocleanup %s)" % (VERSION, args.command, args.user,
                                                            " --test" if args.test else "", pc.VERSION))
    cfg = None
    try:
        if xc.version_tuple(pc.VERSION) < NEEDS_PHOTOCLEANUP:
            raise pc.ConfigError("photocleanup.py %s is too old (1.7.6 or later needed)" % pc.VERSION)
        if os.geteuid() != 0:
            raise pc.ConfigError("run it as root (Task Scheduler, user root): it reads both homes and asks Synology "
                                 "Photos about albums")
        cfg = pc.Config(args.config)
        HOME_SINCE = home_since(args.config)
        if args.command == "scan":
            return cmd_scan(args, cfg)
        if args.command == "apply":
            return cmd_apply(args, cfg)
        if args.command == "facts":
            return cmd_facts(args, cfg)
        return cmd_undo(args, cfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1
    finally:
        # the shared log of the photo scripts (the catalog's Scripts tab reads it)
        try:
            if cfg is not None:
                ctx = pc.setup(args, cfg)
                with pc.AsUser(ctx.pw):
                    pc.write_log(ctx)
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
