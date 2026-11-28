#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
catalog.py 1.2.3 - a local catalog of the NAS with three tabs.

  Events    where everything is, event by event, with thumbnails: the Photos
            folder, its album, the video footage, the finished film, the
            Premiere project, and phone photos from the same days that are
            still only in MobileBackup. Also the other user's Photos (e.g.
            alice's, [albums] shared_with): her folder of the same event next
            to yours, her other folders as their own entries. Photos added to
            an album straight from a phone backup (MobileBackup, PhotoLibrary)
            count for the album, not as a folder. "Needs a look" marks entries
            that may be one event under two names. Search and filters; every
            item links to Synology Photos, File Station or Plex.
  Cookbook  your own pages, written as Markdown files in home/Cookbook.
  Scripts   every script with its version, last run and result, its latest
            report and its cookbook page.

Read-only. It writes nothing but the catalog folder (default: Catalog in the
home folder): index.html, scripts.html, cookbook/, thumbs/ (copies of
Synology's own thumbnails) and reports/ (copies of the latest script reports).
Open index.html from the Mac, or serve the folder with a small web server
container (see README). The other user's photos are read as root (her home
is hers only); her thumbnails are copied into your catalog like yours.

  catalog.py --user alice

Needs mediacheck.py (1.2 or later) and photocleanup.py (1.6 or later) in the
same folder and uses their settings file (optional section [catalog]). Run it
from DSM's Task Scheduler as root; root is only used to ask Synology Photos
about albums and folders and to read the other user's Photos and log; your
files are read with your own rights.

Only the Python 3.8 standard library is used. Egbert H. Schroeer. MIT license,
see LICENSE.
"""

import argparse
import configparser
import datetime as dt
import _strptime  # noqa: F401  (loaded while the script can still read everything, see photocleanup)
import encodings.utf_8_sig  # noqa: F401
import hashlib
import html
import json
import os
import pwd
import re
import shutil
import stat
import sys
import time
import unicodedata
import urllib.parse
from collections import Counter, OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import mediacheck as mc
except ImportError:
    sys.stderr.write("catalog.py needs mediacheck.py and photocleanup.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)
pc = mc.pc

__author__ = "Egbert H. Schroeer"
VERSION = "1.2.3"
NEEDS_MEDIACHECK = (1, 2)
THUMB_FILES = ("SYNOPHOTO_THUMB_SM.jpg", "SYNOPHOTO_THUMB_M.jpg", "SYNOPHOTO_THUMB_S.jpg")
THUMB_RE = re.compile(r"^[0-9a-f]{16}\.jpg$")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
UMLAUT_WORDS = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}

CAT_DEFAULTS = {
    "folder": "Catalog",
    "cookbook": "Cookbook",
    "thumbs_per_event": "4",
    "nas_address": "",
    "dsm_port": "5000",
    "plex_port": "32400",
    "phone_recent_days": "60",
    "copy_reports": "yes",
    "others": "",                              # default: [albums] shared_with; none = only yours
    "others_skip": "MobileBackup, PhotoLibrary",
}

# the latest reports of the other scripts, copied into Catalog/reports/
REPORTS = (
    ("Media check", "media.html"),
    ("Album tool", "AlbumTool/report.html"),
    ("Album check", "AlbumCheck/report.html"),
    ("Media sort", "MediaSort/report.html"),
    ("Video tidy", "VideoTidy/report.html"),
    ("Photo cleanup", "report.html"),
    ("Photo dates", "dates.html"),
    ("Album pairs", "AlbumPairs/report.html"),
    ("Shared check", "SharedCheck/report.html"),
    ("Handover", "Handover/report.html"),
    ("Handback", "Handover/handback.html"),
    ("Crosscheck", "CrossCheck/report.html"),
    ("Dedupe", "Dedupe/report.html"),
    ("Join", "Join/report.html"),
    ("Sanity check", "SanityCheck/report.html"),
    ("Phone swap", "PhoneSwap/report.html"),
)
# logs of the scripts that keep their own (in PhotoCleanup/), besides photocleanup.log
EXTRA_LOGS = ("AlbumPairs/albumpairs.log", "Handover/handover.log", "Join/joinfolders.log", "CrossCheck/crosscheck.log",
              "SanityCheck/sanitycheck.log", "PhoneSwap/phoneswap.log")

FILTERS = (
    ("", "All"),
    ("film", "With film"),
    ("video", "With video footage"),
    ("noalbum", "No album"),
    ("phone", "Phone photos waiting"),
    ("collection", "Collections"),
    ("shared", "Shared Space"),
    ("look", "Needs a look"),
)
NAME_FOLD = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e"}
HOME_MONTH_RE = re.compile(r"^(?:18|19|20)\d{2}-\d{2}(?:-\d{2})?(?:\s+(.+))?$")


# --------------------------------------------------------------------------
# Settings

class CatalogConfig(object):
    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        cp.read_dict({"catalog": CAT_DEFAULTS, "albums": {"photos_link": "", "whole_folder": "80", "shared_with": ""}})
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    cp.read_file(f)
            except configparser.Error as e:
                raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
        c = cp["catalog"]
        self.folder = c["folder"].strip()
        if not self.folder or self.folder.startswith("/") or ".." in self.folder.split("/"):
            raise pc.ConfigError("[catalog] folder must be a folder name inside the home folder")
        self.cookbook = c["cookbook"].strip()
        if not self.cookbook or self.cookbook.startswith("/") or ".." in self.cookbook.split("/") \
                or self.cookbook == self.folder:
            raise pc.ConfigError("[catalog] cookbook must be a folder name inside the home folder (not the "
                                 "catalog folder)")
        try:
            self.per_event = min(8, max(1, int(c["thumbs_per_event"])))
            self.dsm_port = int(c["dsm_port"])
            self.plex_port = int(c["plex_port"])
            self.recent_days = max(0, int(c["phone_recent_days"]))
            self.whole = max(1, min(100, int(cp["albums"]["whole_folder"]))) / 100.0
        except ValueError as e:
            raise pc.ConfigError("[catalog]: %s" % e)
        self.copy_reports = c["copy_reports"].strip().lower() in ("yes", "true", "1", "on")
        # the NAS address for links when the page is opened as a file (from Finder);
        # served over http, the page uses the address it was opened with
        self.nas = c["nas_address"].strip() or urllib.parse.urlparse(cp["albums"]["photos_link"].strip()).hostname \
            or ""
        # other users whose Photos are shown too (default: the ones your albums are shared with)
        others = c["others"].strip() or cp["albums"]["shared_with"].strip()
        self.others = [] if others.lower() in ("none", "no", "-") else pc.split_list(others)
        self.others_skip = {" ".join(x.lower().split()) for x in pc.split_list(c["others_skip"])}


# --------------------------------------------------------------------------
# Synology Photos: albums and folder ids (read-only, as root)

class Album(object):
    def __init__(self, raw):
        self.id = raw.get("id")
        self.name = str(raw.get("name") or "album %s" % self.id)
        self.shared = bool(raw.get("shared"))
        self.conditional = str(raw.get("type") or "normal").lower() == "condition"
        self.items = []          # (path, space)
        self.others = 0          # photos from other users' spaces (e.g. alice's)
        self.phone = Counter()   # (whose, label, folder) -> photos added straight from a phone backup
        self.extra = []          # [(row key, n)]: photos from other folders in an album made from one
        self.row = None


class PhotosIndex(object):
    def __init__(self):
        self.albums = []
        self.folder_ids = {}     # folder path -> "personal_space/folder/<id>" or "shared_space/folder/<id>"
        self.note = ""


def load_photos(cfg, user, ctx, shared_roots, others=()):
    """Albums with the paths of their photos (also the other users' photos in
    them), and the ids of the top-level folders (for links). Only reads; fails soft."""
    idx = PhotosIndex()
    api = pc.PhotosApi(cfg.synowebapi, user)
    shared_root = shared_roots[0] if shared_roots else None
    folders = {}
    other_by_id, other_folders = {}, {}

    def other_folder(o, oapi, fid):
        key = (o.name, fid)
        if key not in other_folders:
            try:
                other_folders[key] = str((oapi.call("SYNO.Foto.Browse.Folder", "get", 1, id=fid).get("folder")
                                          or {}).get("name") or "/")
            except pc.ApiError:
                other_folders[key] = None
        return other_folders[key]

    def folder(space, fid):
        key = (space, fid)
        if key not in folders:
            name = "SYNO.Foto.Browse.Folder" if space == "personal" else "SYNO.FotoTeam.Browse.Folder"
            f = api.call(name, "get", 1, id=fid).get("folder") or {}
            folders[key] = (str(f.get("name") or "/"), f.get("parent"))
        return folders[key]

    try:
        raw, err = None, None
        for version in (2, 1):
            try:
                raw = api.pages("SYNO.Foto.Browse.Album", "list", version, 100)
                break
            except pc.ApiError as e:
                err = e
        if raw is None:
            raise err
        try:
            me = api.call("SYNO.Foto.UserInfo", "me", 1).get("id")
        except pc.ApiError:
            me = None
        for o in others:
            try:
                oapi = pc.PhotosApi(cfg.synowebapi, o.name)
                oid = oapi.call("SYNO.Foto.UserInfo", "me", 1).get("id")
                if oid is not None:
                    other_by_id[oid] = (o, oapi)
            except pc.ApiError as e:
                pc.log("%s's photos in albums not placed (%s)" % (o.name, e))
        known = {}
        for a in raw:
            al = Album(a)
            try:
                items = api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, album_id=al.id)
            except pc.ApiError as e:
                pc.log("album %r: photos not listed (%s)" % (al.name, e))
                items = []
            for it in items:
                owner, fid, fn = it.get("owner_user_id"), it.get("folder_id"), it.get("filename")
                if fid is None or not fn:
                    al.others += 1
                    continue
                if owner == 0 and shared_root:
                    space, root = "shared", shared_root
                elif me is not None and owner is not None and owner != me:
                    hit = other_by_id.get(owner)
                    name = other_folder(hit[0], hit[1], fid) if hit else None
                    if name is None:
                        al.others += 1
                    else:
                        al.items.append((os.path.normpath(os.path.join(hit[0].photos, name.lstrip("/"), str(fn))),
                                         "other"))
                    continue
                else:
                    space, root = "personal", ctx.photos
                try:
                    name, _ = folder(space, fid)
                except pc.ApiError:
                    al.others += 1
                    continue
                path = os.path.normpath(os.path.join(root, name.lstrip("/"), str(fn)))
                al.items.append((path, space))
                known.setdefault(space, fid)
                idx.folder_ids.setdefault(os.path.dirname(path), "%s_space/folder/%s" % (space, fid))
            idx.albums.append(al)
        # ids of all top-level folders: walk up to the root from a known folder and
        # list it; without a known folder (e.g. Shared Space with no photo in an
        # album) ask for the root's folders directly (id 0)
        for space, root in (("personal", ctx.photos), ("shared", shared_root)):
            if not root:
                continue
            api_name = "SYNO.Foto.Browse.Folder" if space == "personal" else "SYNO.FotoTeam.Browse.Folder"
            tries = []
            if space in known:
                fid = known[space]
                try:
                    for _ in range(60):
                        name, parent = folder(space, fid)
                        if name in ("/", "") or parent in (None, 0, fid):
                            break
                        fid = parent
                    if folder(space, fid)[0] in ("/", ""):
                        tries.append(fid)
                except pc.ApiError:
                    pass
            tries.append(0)
            added = 0
            for fid in tries:
                listing = None
                for version in (1, 2):
                    try:
                        listing = api.pages(api_name, "list", version, 1000, id=fid)
                        break
                    except pc.ApiError:
                        continue
                for f in listing or []:
                    if f.get("id") is not None and f.get("name"):
                        path = os.path.normpath(os.path.join(root, str(f["name"]).lstrip("/")))
                        # only real top-level folders (a wrong answer must not give wrong links)
                        if os.path.dirname(path) == root and os.path.isdir(path):
                            idx.folder_ids[path] = "%s_space/folder/%s" % (space, f["id"])
                            added += 1
                if added:
                    break
        idx.note = "%d albums, %d folder links (%d requests)" % (len(idx.albums), len(idx.folder_ids),
                                                                api.calls + sum(a.calls for _, a in other_by_id.values()))
    except pc.ApiError as e:
        idx.albums, idx.folder_ids = [], {}
        idx.note = "Synology Photos didn't answer (%s): no albums and no folder links this time" % e
    pc.log(idx.note)
    return idx


# --------------------------------------------------------------------------
# The other users' Photos (e.g. alice's): read as root, before the catalog is
# built with your rights; nothing of theirs is changed or saved

class Other(object):
    def __init__(self, name, pw, home, photos):
        self.name, self.pw, self.home, self.photos = name, pw, home, photos
        self.col = mc.Collection()
        self.side = []            # her MobileBackup, PhotoLibrary ([catalog] others_skip): not event folders
        self.thumbs = {}          # photo path -> (thumbnail name, bytes)
        self.log_lines = []       # her photocleanup.log (tail)
        self.reports = []         # (label, mtime, bytes)


def read_tail(path, limit=4 << 20):
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > limit:
                f.seek(size - limit)
                f.readline()
            return f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def load_others(cfg, ccfg, ctx):
    """[Other] for the users in [catalog] others (default: [albums] shared_with): their
    photos and videos (MobileBackup and PhotoLibrary left out), the thumbnails the
    catalog will show, their photocleanup log and report. Read as root."""
    out = []
    for name in ccfg.others:
        if name.lower() == ctx.pw.pw_name.lower():
            continue
        try:
            pw = pwd.getpwnam(name)
        except KeyError:
            pc.log("note: user %s not found ([catalog] others)" % name)
            continue
        home = pw.pw_dir if os.path.isdir(pw.pw_dir) else "/var/services/homes/" + name
        photos = os.path.join(home, "Photos")
        if os.path.islink(photos) or not os.path.isdir(photos):
            pc.log("note: %s has no Photos folder" % name)
            continue
        o = Other(name, pw, os.path.realpath(home), os.path.realpath(photos))
        work = os.path.join(o.home, cfg.work_folder)
        o.side = [os.path.join(o.photos, n) for n in sorted(os.listdir(o.photos)) if norm(n) in ccfg.others_skip]
        skip = [work] + o.side
        cache = pc.Cache(os.path.join(work, "cache.json"))      # read only, never saved
        mc.collect(o.col, "photos", o.photos, skip, cache)
        tops = defaultdict(list)
        for e in o.col.by_area["photos"]:
            t = top_dir(e.file, o.photos)
            if t and t != e.file:
                tops[t].append(e)
        for es in tops.values():
            preload_thumbs(o.thumbs, es, ccfg.per_event)
        o.log_lines = read_tail(os.path.join(work, "photocleanup.log"))
        for label, rel in (("Photo cleanup %s" % name, "report.html"), ("Photo dates %s" % name, "dates.html"),
                           ("Dedupe %s" % name, "Dedupe/report.html")):
            try:
                rp = os.path.join(work, rel)
                with open(rp, "rb") as f:
                    o.reports.append((label, os.path.getmtime(rp), f.read()))
            except OSError:
                pass
        pc.log("%s's Photos: %d photos and videos in %d folders (%d files read), %d thumbnails" % (
            name, len(o.col.by_area["photos"]), len(tops), cache.parsed, len(o.thumbs)))
        out.append(o)
    return out


# --------------------------------------------------------------------------
# Rows: one per event (Photos folder), video event without one, film without
# an event, collection album, Premiere project without an event

class Row(object):
    def __init__(self, key, kind, title):
        self.key, self.kind, self.title = key, kind, title
        self.folder = None
        self.space = None
        self.photos = []
        self.videos = 0
        self.stems = set()
        self.size = 0
        self.days = []
        self.subs = Counter()
        self.events = []          # mediacheck Events (Videos folder)
        self.films = []           # Entries in the film library
        self.projects = []        # mediacheck Projects
        self.album = None         # (Album, photos of this folder in it): album made from this folder
        self.in_albums = []       # [(Album, n)]: other albums with photos of this folder
        self.members = []         # album rows: [(top folder, n)]
        self.phone = []           # MobileBackup entries from these days
        self.owner = None         # "other" rows: whose folder it is
        self.album_own = None     # photos of the entry's own folder in its album
        self.others = OrderedDict()   # your event's folder of the same name in another user's Photos
        self.look = []            # why this entry needs a look (one event under two names?)
        self.range = None
        self.thumbs = []
        self.anchor = "r-" + hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:10]

    def sort_key(self):
        fd = pc.folder_date(self.title)
        if fd:
            return (fd[1], fd[3] or 0, fd[4] or 0)
        if self.range:
            lo = self.range[0]
            return (lo.year, lo.month, lo.day)
        years = sorted(mc.title_years(self.title))
        if years:
            return (int(years[0]), 0, 0)
        if self.days:
            d = min(self.days)
            return (d.year, 0, 0)
        return (0, 0, 0)


def norm(name):
    return " ".join(name.lower().split())


def same_key(name):
    """A name without case, umlauts and punctuation: "2017-07 - Lake Trip" and
    "2017-07 Lake Trip", or "…Garden – Tea Time" and "…Garden Tea Time", are the same."""
    low = "".join(NAME_FOLD.get(c, c) for c in name.lower())
    return " ".join(re.sub(r"[\s\-–—_,.:;/&+()]+", " ", low).split())


def home_month(name, home_name):
    """'2018-03', '2018-03 Springfield' (home_name) or '2018-03-14': a folder for photos around home."""
    m = HOME_MONTH_RE.match(" ".join(name.split()))
    return bool(m) and (not m.group(1) or (bool(home_name) and same_key(m.group(1)) == same_key(home_name)))


def top_dir(path, root):
    """root/<first part> for a path below root, else None."""
    if not root or not pc.inside(path, root) or path == root:
        return None
    return os.path.join(root, os.path.relpath(path, root).split("/")[0])


def event_range(name, days, max_days):
    """(first, last) day of a folder's photos, within the date in its name."""
    if not days:
        return None
    fd = pc.folder_date(name)
    if fd and fd[0] in ("month", "day"):
        named = dt.date(fd[1], fd[3], fd[4] or 1)
        lo_ok = named - dt.timedelta(days=3)
        hi_ok = named + dt.timedelta(days=max_days + (0 if fd[4] else 31))
        inside = [d for d in days if lo_ok <= d <= hi_ok]
    elif fd is None:
        inside = days
    else:
        return None
    if inside and (max(inside) - min(inside)).days <= max_days:
        return min(inside), max(inside)
    return None


def fmt_day(d):
    return "%d %s %d" % (d.day, MONTHS[d.month - 1], d.year)


def fmt_range(r):
    lo, hi = r
    if lo == hi:
        return fmt_day(lo)
    if (lo.year, lo.month) == (hi.year, hi.month):
        return "%d–%d %s %d" % (lo.day, hi.day, MONTHS[lo.month - 1], lo.year)
    if lo.year == hi.year:
        return "%d %s – %d %s %d" % (lo.day, MONTHS[lo.month - 1], hi.day, MONTHS[hi.month - 1], hi.year)
    return "%s – %s" % (fmt_day(lo), fmt_day(hi))


def fold(text):
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def search_text(parts):
    base = " ".join(p for p in parts if p)
    expanded = "".join(UMLAUT_WORDS.get(c, c) for c in base.lower())
    return " ".join(sorted({fold(base), fold(expanded)}))


def fs_path(path, ctx):
    """The path as File Station shows it: /home/... or /<shared folder>/..."""
    if pc.inside(path, ctx.home):
        rel = os.path.relpath(path, ctx.home)
        return "/home" if rel == "." else "/home/" + rel
    m = re.match(r"^/volume\d+/(.+)$", path)
    return "/" + m.group(1) if m else None


def film_title(path):
    """What Plex shows for a film file: its name without the year."""
    t = os.path.splitext(os.path.basename(path))[0]
    t = re.sub(r"[\(\[]?(?<!\d)(?:18|19|20)\d{2}(?!\d)[\)\]]?", " ", t)
    return " ".join(re.sub(r"[_.]+", " ", t).split()).strip(" -–") or os.path.basename(path)


class Builder(object):
    def __init__(self, ctx, cfg, mcfg, ccfg, pix, roots, col, an, others=()):
        self.ctx, self.cfg, self.mcfg, self.ccfg, self.pix = ctx, cfg, mcfg, ccfg, pix
        self.roots, self.col, self.an, self.others = roots, col, an, list(others)
        self.rows = OrderedDict()
        self.tops = {}
        self.by_path = {}
        # folders that are no event: phone backups (MobileBackup), uploads (PhotoLibrary), sort folders
        # (Kameraimporte); photos added to an album from them count for the album, not as a folder
        names = {norm(os.path.basename(x.rstrip("/"))) for x in cfg.backup_folders + cfg.sort_folders}
        names |= set(ccfg.others_skip)
        backup = {norm(os.path.basename(x.rstrip("/"))) for x in cfg.backup_folders} | {"mobilebackup"}
        self.side = []                    # (folder, whose, label)
        mine = []
        try:
            mine = [os.path.join(ctx.photos, n) for n in sorted(os.listdir(ctx.photos)) if norm(n) in names]
        except OSError:
            pass
        for path, who in [(p, ctx.pw.pw_name) for p in mine] + [(p, o.name) for o in self.others for p in o.side]:
            base = os.path.basename(path)
            self.side.append((path, who, "phone" if norm(base) in backup else base))

    def side_of(self, path):
        """(whose, label, folder) if the photo is in a phone backup or upload folder, else None."""
        for root, who, label in self.side:
            if pc.inside(path, root):
                return who, label, root
        return None

    def row(self, key, kind, title):
        r = self.rows.get(key)
        if r is None:
            r = self.rows[key] = Row(key, kind, title)
        return r

    def build(self):
        self.folders()
        self.video_events()
        self.films()
        self.albums()
        self.projects()
        self.phone()
        self.look()
        return self.rows

    def folders(self):
        areas = [("photos", "personal", r) for r in self.roots["photos"]] + \
                [("shared", "shared", r) for r in self.roots["shared"]]
        for area, space, root in areas:
            for e in self.col.by_area[area]:
                if not pc.inside(e.file, root):
                    continue
                self.by_path[e.file] = e
                t = top_dir(e.file, root)
                if not t or os.path.dirname(e.file) == root and t == e.file:
                    continue          # a file directly in Photos
                r = self.row(t, "event" if space == "personal" else "shared", os.path.basename(t))
                r.folder, r.space = t, space
                self.tops[t] = r
                if e.rec.get("k") == "photo":
                    r.photos.append(e)
                else:
                    r.videos += 1
                r.stems.add((os.path.dirname(e.file), mc.stem(e.file)))
                r.size += e.rec["s"]
                day = mc.rday(e.rec)
                if day:
                    r.days.append(day)
                sub = os.path.relpath(os.path.dirname(e.file), t)
                if sub != ".":
                    r.subs[sub.split("/")[0]] += 1
        self.other_folders()
        for r in self.unique_tops():
            r.range = event_range(r.title, r.days, self.cfg.max_event_days)

    def unique_tops(self):
        return list(OrderedDict((r.key, r) for r in self.tops.values()).values())

    def other_folders(self):
        """The other users' folders: one with the name of an event folder of yours joins
        that event's entry; the others get an entry of their own."""
        mine = {norm(r.title): r for r in self.tops.values() if r.space == "personal"}
        for o in self.others:
            for e in o.col.by_area["photos"]:
                t = top_dir(e.file, o.photos)
                if not t or t == e.file:
                    continue
                self.by_path[e.file] = e
                r = self.tops.get(t)
                if r is None:
                    r = mine.get(norm(os.path.basename(t)))
                    if r is None:
                        r = self.row(t, "other", os.path.basename(t))
                        r.folder, r.space, r.owner = t, "other", o.name
                    self.tops[t] = r
                video = e.rec.get("k") != "photo"
                if r.space == "other":
                    if video:
                        r.videos += 1
                    else:
                        r.photos.append(e)
                    r.stems.add((os.path.dirname(e.file), mc.stem(e.file)))
                    r.size += e.rec["s"]
                    day = mc.rday(e.rec)
                    if day:
                        r.days.append(day)
                    sub = os.path.relpath(os.path.dirname(e.file), t)
                    if sub != ".":
                        r.subs[sub.split("/")[0]] += 1
                else:
                    x = r.others.setdefault(o.name, {"folder": t, "photos": 0, "videos": 0, "size": 0, "stems": set()})
                    x["videos" if video else "photos"] += 1
                    x["size"] += e.rec["s"]
                    x["stems"].add((os.path.dirname(e.file), mc.stem(e.file)))

    def video_events(self):
        by_name = {norm(r.title): r for r in self.tops.values() if r.space == "personal"}
        self.video_row = {}
        for ev in self.an.events.values():
            r = by_name.get(norm(ev.name))
            if r is None:
                r = self.row(ev.path, "video", ev.name)
                if ev.first:
                    r.range = (ev.first, ev.last)
            r.events.append(ev)
            self.video_row[ev.path] = r

    def films(self):
        for e in sorted(self.col.by_area["films"], key=lambda x: x.file):
            if e.rec.get("k") != "video":
                continue
            ev, ph = self.an.film_match.get(e.file, (None, None))
            r = self.video_row.get(ev) if ev else None
            if r is None and ph:
                r = self.tops.get(top_dir(ph, self.ctx.photos))
            if r is None:
                root = next((x for x in self.roots["films"] if pc.inside(e.file, x)), os.path.dirname(e.file))
                key = top_dir(e.file, root) or e.file
                title = os.path.basename(key) if key != e.file else film_title(e.file)
                r = self.row(key, "film", title)
            r.films.append(e)

    def albums(self):
        roots = [(self.ctx.photos, "personal")] + [(x, "shared") for x in self.roots["shared"]] + \
                [(o.photos, "other") for o in self.others]
        for al in self.pix.albums:
            per_top = Counter()
            for path, space in al.items:
                side = self.side_of(path)
                if side:
                    al.phone[side] += 1          # added straight from a phone backup: not a folder of the album
                    continue
                for root, sp in roots:
                    t = top_dir(path, root) if sp == space else None
                    if t:
                        per_top[t] += 1
                        break
            placed = sum(per_top.values())
            # her folder of your event counts for your event's entry
            per_row = Counter()
            for t, k in per_top.items():
                tr = self.tops.get(t)
                per_row[tr.key if tr is not None else t] += k
            main, n = per_row.most_common(1)[0] if per_row else (None, 0)
            mr = self.rows.get(main)
            # the album has the name of the folder holding most of its photos (apart from punctuation):
            # made from it, also when other folders add more than a fifth
            named = mr is not None and mr.folder and same_key(mr.title) == same_key(al.name) and \
                n == max(per_row.values())
            if mr is not None and mr.folder and (n >= self.ccfg.whole * placed or named) and mr.album is None:
                mr.album = (al, n)
                mr.album_own = per_top.get(mr.folder, 0)
                al.row = mr
                al.extra = [(key, k) for key, k in per_row.most_common() if key != main]
            else:
                r = self.row("album:%s" % al.id, "album", al.name)
                r.album = (al, placed)
                r.members = per_top.most_common()
                al.row = r
                days = [d for t, _ in r.members if t in self.tops for d in self.tops[t].days]
                r.days = days
            for key, k in per_row.items():
                tr = self.rows.get(key)
                if tr is not None and tr.folder and not (tr.album and tr.album[0] is al):
                    tr.in_albums.append((al, k))

    def look(self):
        """Entries that may be one event under two names: the same name apart from
        punctuation (or a Shared Space twin); a folder whose photos are mostly in the
        album of another event; another user's folder on the days of one of your trips."""
        rows = [r for r in self.unique_tops() if r.folder]
        by_key = defaultdict(list)
        for r in rows:
            by_key[same_key(r.title)].append(r)
        for group in by_key.values():
            for r in group:
                for o in group:
                    if o is not r:
                        where = {"shared": "Shared Space", "other": "%s's" % o.owner}.get(o.space, "your Photos")
                        r.look.append("same name as %s (%s)" % (o.title, where))
        for r in rows:
            total = len(r.photos) + r.videos
            for al, k in r.in_albums:
                mr = al.row
                if mr is not None and mr is not r and mr.folder and total and k >= 0.5 * total:
                    what = ("its photo is" if total == 1 else "all %d photos are" % total) if k >= total else \
                        "%d of its %d photos are" % (k, total)
                    r.look.append("%s in the album of %s" % (what, mr.title))
        names = Counter(same_key(al.name) for al in self.pix.albums)
        for al in self.pix.albums:
            r = al.row
            if r is None or r.kind != "album":
                continue
            if names[same_key(al.name)] > 1:
                r.look.append("another album has the same name")
            if not al.items and not al.others and not al.conditional:
                r.look.append("empty album")
        home = self.cfg.home_name
        trips = [r for r in rows if r.space == "personal" and r.range and not home_month(r.title, home)]
        for r in rows:
            # her folders, not her home months ("2025-08 Springfield"); a folder with only a date
            # ("2020-09") may hold trip photos without GPS, so it counts
            if r.space != "other" or not r.range or (home_month(r.title, home) and " " in r.title.strip()):
                continue
            for t in trips:
                if r.range[0] <= t.range[1] and t.range[0] <= r.range[1]:
                    r.look.append("same days as your %s" % t.title)

    def projects(self):
        proots = self.roots["premiere"]
        for pr in self.an.projects:
            votes = Counter()
            for p, _ in pr.found:
                area = self.an.area.get(p)
                r = None
                if area == "videos":
                    r = self.video_row.get((self.an.vinfo.get(p) or {}).get("event"))
                elif area in ("photos", "shared"):
                    r = self.tops.get(top_dir(p, self.ctx.photos)) or next(
                        (self.tops.get(top_dir(p, x)) for x in self.roots["shared"] if pc.inside(p, x)), None)
                if r is not None:
                    votes[r.key] += 1
            r = self.rows[votes.most_common(1)[0][0]] if votes else None
            proot = next((x for x in proots if pc.inside(pr.path, x)), None)
            pr.folder = top_dir(pr.path, proot) if proot else os.path.dirname(pr.path)
            if pr.folder is None or pr.folder == pr.path:
                pr.folder = os.path.dirname(pr.path)
            pr.title = os.path.basename(pr.folder) if proot and pr.folder != proot else os.path.splitext(pr.name)[0]
            if r is None and self.an.vroot and pc.inside(pr.path, self.an.vroot):
                ev, _ = self.an.event_of(pr.path)
                r = self.video_row.get(ev)
            if r is None:
                best = []
                for cand in self.rows.values():
                    if cand.kind in ("event", "video"):
                        sc = mc.title_score(pr.title, cand.title)
                        if sc >= 0.6:
                            best.append((sc, -len(cand.title), cand.key))
                if best:
                    r = self.rows[max(best)[2]]
            if r is None:
                # one entry per project folder, even with several project files in it
                r = self.row("project:" + pr.folder, "project", pr.title)
            r.projects.append(pr)

    def phone(self):
        ranged = sorted(((r.range, r) for r in self.unique_tops() if r.range and r.space == "personal"),
                        key=lambda x: x[0][0])
        for e in self.col.by_area["mobile"]:
            day = mc.rday(e.rec)
            if not day:
                continue
            for (lo, hi), r in ranged:
                if lo > day:
                    break
                if day <= hi:
                    r.phone.append(e)


# --------------------------------------------------------------------------
# Thumbnails: Synology's own, copied into the catalog folder

def thumb_source(path):
    base = os.path.join(os.path.dirname(path), "@eaDir", os.path.basename(path))
    for name in THUMB_FILES:
        p = os.path.join(base, name)
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and 0 < st.st_size <= mc.MAX_THUMB_BYTES:
            return p, st
    return None, None


def thumb_name(src, st):
    return hashlib.sha1(("%s|%d|%d" % (src, st.st_size, int(st.st_mtime))).encode("utf-8", "replace")) \
        .hexdigest()[:16] + ".jpg"


def read_thumb(path):
    """(name, bytes) of Synology's thumbnail of a photo, or None."""
    src, st = thumb_source(path)
    if not src:
        return None
    try:
        with open(src, "rb") as f:
            data = f.read(mc.MAX_THUMB_BYTES)
    except OSError:
        return None
    return (thumb_name(src, st), data) if data.startswith(b"\xff\xd8") else None


def pick_slots(entries, n, prefer=()):
    """The photos to try for each of up to n thumbnails, spread over the photos by
    date (photos in prefer, e.g. the album, first)."""
    photos = sorted((e for e in entries if e.rec.get("k") == "photo"), key=lambda e: (e.rec.get("d") or "", e.file))
    if prefer:
        chosen = [e for e in photos if e.file in prefer]
        if len(chosen) >= n:
            photos = chosen
    if not photos:
        return
    step = len(photos) / float(n)
    for i in range(n):
        start = int(i * step + step / 2) if len(photos) > n else i
        if start >= len(photos):
            return
        yield photos[start:start + 12]


def preload_thumbs(store, entries, n):
    """As root: the thumbnails Thumbs.pick will want for another user's folder."""
    tried = set()
    for slot in pick_slots(entries, n):
        for e in slot:
            if e.file in tried:
                continue
            tried.add(e.file)
            got = read_thumb(e.file)
            if got:
                store[e.file] = got
                break


class Thumbs(object):
    def __init__(self, folder, preloaded=None):
        self.folder = folder
        self.used = set()
        self.new = 0
        self.preloaded = preloaded or {}

    def add(self, path):
        got = self.preloaded.get(path) or read_thumb(path)
        if not got:
            return ""
        name, data = got
        dst = os.path.join(self.folder, name)
        if name not in self.used and not os.path.exists(dst):
            try:
                with open(dst + ".tmp", "wb") as f:
                    f.write(data)
                os.replace(dst + ".tmp", dst)
                self.new += 1
            except OSError:
                return ""
        self.used.add(name)
        return "thumbs/" + name

    def pick(self, entries, n, prefer=()):
        """Up to n thumbnails spread over the photos (by date), photos in
        prefer (e.g. the album) first."""
        out, tried = [], set()
        for slot in pick_slots(entries, n, prefer):
            for e in slot:
                if e.file in tried:
                    continue
                tried.add(e.file)
                src = self.add(e.file)
                if src:
                    out.append(src)
                    break
            if len(out) >= n:
                break
        return out

    def prune(self):
        removed = 0
        for name in os.listdir(self.folder):
            if THUMB_RE.match(name) and name not in self.used:
                try:
                    os.remove(os.path.join(self.folder, name))
                    removed += 1
                except OSError:
                    pass
        return removed


# --------------------------------------------------------------------------
# The page

CSS = """
main{max-width:1180px}
.lead{margin:2px 0 12px}
.bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:12px 0 4px}
#q{flex:1 1 260px;min-width:0;font:16px/1.3 inherit;padding:9px 12px;border:1px solid #d9d1c4;border-radius:8px;background:#fff;box-sizing:border-box}
.pills{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0}
.flt{border:1px solid #d9d1c4;background:#fff;border-radius:16px;padding:4px 11px;font:13px inherit;cursor:pointer;color:#333}
.flt span{color:#8a847a;margin-left:3px}
.flt.on{background:#3b3a36;color:#fff;border-color:#3b3a36}.flt.on span{color:#d9d1c4}
.years{display:flex;flex-wrap:wrap;gap:0 10px;font-size:13px;line-height:1.9;margin:4px 0 0}.years a{color:#6b665f;text-decoration:none}
.years a:hover{text-decoration:underline}
.reports{font-size:13px;margin:6px 0 0}.reports a{color:#6b4a0c}
section.yr h2{margin:26px 0 6px}
.row{display:flex;gap:14px;background:#fff;border-radius:10px;padding:10px;margin:8px 0;scroll-margin-top:12px}
.row:target{outline:2px solid #b9ae9c}
.th{display:grid;grid-template-columns:repeat(4,72px);gap:3px;flex-shrink:0;align-content:start}
.th img,.th .ph{width:72px;height:54px;object-fit:cover;border-radius:5px;background:#e9e4dc;display:block}
.th .ph{display:flex;align-items:center;justify-content:center;color:#8a847a;font-size:11px}
.bd{min-width:0;flex:1}
.tt{font-weight:600;font-size:15px;overflow-wrap:anywhere}.tt a{color:inherit;text-decoration:none}
.tt a[href]:hover{text-decoration:underline}
.dt{font-weight:400;color:#6b665f;font-size:13px;margin-left:6px;white-space:nowrap}
.chips{display:flex;flex-wrap:wrap;gap:5px;margin-top:6px}
.chip{font-size:12px;line-height:18px;padding:1px 9px;border-radius:11px;background:#f1ede6;color:#4a463f;text-decoration:none;border:1px solid transparent;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
a.chip[href]:hover{border-color:#b9ae9c}
.chip.ok{background:#dcefdc;color:#24502a}.chip.todo{background:#fbe7c2;color:#6b4a0c}
.chip.none{background:transparent;border:1px dashed #d9d1c4;color:#8a847a}
.chip.look{background:#fff3d6;color:#7a4b00;border-color:#e8c27a}
.row details{background:none;padding:0;margin:6px 0 0}.row summary{font-size:12px;color:#6b665f}
ul.wh{margin:4px 0 2px;padding-left:18px;font-size:12.5px;color:#444;overflow-wrap:anywhere}
ul.wh li{margin:2px 0}ul.wh a{color:#6b4a0c}
#none{margin:20px 0;color:#6b665f}
nav.tabs{display:flex;gap:4px;margin:8px 0 4px;border-bottom:1px solid #ddd6cc}
nav.tabs a{padding:6px 14px;color:#6b665f;text-decoration:none;border-radius:8px 8px 0 0;font-size:15px}
nav.tabs a.on{background:#fff;color:#222;font-weight:600}
nav.tabs a:hover{color:#222}
[hidden]{display:none!important}
@media (max-width:640px){.row{flex-direction:column;gap:8px}.th{grid-template-columns:repeat(4,1fr)}
.th img,.th .ph{width:100%;height:auto;aspect-ratio:4/3}}
"""

JS = """
(function(){
var C = %s;
var host = /^https?:$/.test(location.protocol) ? location.hostname : C.nas;
function url(k, v){
  if (!host) return '';
  var dsm = 'http://' + host + ':' + C.dsm;
  if (k === 'p') return dsm + '/photo/#/' + v;
  if (k === 'f') return dsm + '/?launchApp=SYNO.SDS.App.FileStation3.Instance&launchParam=' +
    encodeURIComponent('openfile=' + encodeURIComponent(v));
  if (k === 'x') return 'http://' + host + ':' + C.plex + '/web/index.html#!/search?query=' + encodeURIComponent(v);
  return '';
}
Array.prototype.forEach.call(document.querySelectorAll('a[data-k]'), function(a){
  var u = url(a.getAttribute('data-k'), a.getAttribute('data-v'));
  if (u) { a.href = u; a.target = '_blank'; a.rel = 'noopener'; }
});
var q = document.getElementById('q'), flag = '';
var pills = document.querySelectorAll('.flt');
var rows = Array.prototype.slice.call(document.querySelectorAll('.row'));
var secs = document.querySelectorAll('section.yr');
function fold(s){ return s.normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase(); }
function apply(){
  var terms = fold(q.value).split(/\\s+/).filter(Boolean), n = 0;
  rows.forEach(function(r){
    var ok = (!flag || (' ' + r.getAttribute('data-f') + ' ').indexOf(' ' + flag + ' ') >= 0) &&
      terms.every(function(t){ return r.getAttribute('data-s').indexOf(t) >= 0; });
    r.hidden = !ok;
    if (ok) n++;
  });
  Array.prototype.forEach.call(secs, function(s){ s.hidden = !s.querySelector('.row:not([hidden])'); });
  document.getElementById('count').textContent = n + ' shown';
  document.getElementById('none').hidden = n > 0;
}
q.addEventListener('input', apply);
Array.prototype.forEach.call(pills, function(p){
  p.addEventListener('click', function(){
    var f = p.getAttribute('data-f');
    flag = (flag === f) ? '' : f;
    Array.prototype.forEach.call(pills, function(x){ x.classList.toggle('on', x.getAttribute('data-f') === flag); });
    apply();
  });
});
if (location.hash.indexOf('#q=') === 0) q.value = decodeURIComponent(location.hash.slice(3));
apply();
})();
"""


class Page(object):
    def __init__(self, b, thumbs, reports, notes, seconds):
        self.b, self.thumbs, self.reports, self.notes, self.seconds = b, thumbs, reports, notes, seconds
        self.ctx, self.an = b.ctx, b.an
        self.e = html.escape

    def filters(self):
        names = [o.name for o in self.b.others]
        if not names:
            return FILTERS
        return FILTERS + (("other", "%s's photos" % names[0] if len(names) == 1 else "Other people's photos"),)

    def link(self, kind, value, text, cls="chip", title=""):
        e = self.e
        t = ' title="%s"' % e(title) if title else ""
        if value is None:
            return '<span class="%s"%s>%s</span>' % (cls, t, e(text))
        return '<a class="%s" data-k="%s" data-v="%s"%s>%s</a>' % (cls, kind, e(value), t, e(text))

    def fs(self, path, text, cls=""):
        return self.link("f", fs_path(path, self.ctx), text, cls)

    def rel(self, path):
        for o in self.b.others:
            if pc.inside(path, o.photos):
                return "%s: Photos/%s" % (o.name, os.path.relpath(path, o.photos))
        return self.an.rel(path)

    def flags(self, r):
        f = set()
        if r.films:
            f.add("film")
        if r.events:
            f.add("video")
        if r.kind == "event" and not r.album and not r.in_albums:
            f.add("noalbum")
        if r.phone:
            f.add("phone")
        if r.kind == "album":
            f.add("collection")
        if r.kind == "shared":
            f.add("shared")
        if r.kind == "other" or r.others:
            f.add("other")
        if r.look:
            f.add("look")
        return f

    def whose(self, who):
        return "your" if who == self.ctx.pw.pw_name else "%s's" % who

    def phone_chips(self, al):
        """'+ 3 from alice's phone': photos added to the album straight from a phone backup."""
        e = self.e
        return "".join('<span class="chip" title="%s">+ %d from %s %s</span>' % (
            e("added to the album from %s" % self.rel(root)), k, e(self.whose(who)), e(label))
            for (who, label, root), k in sorted(al.phone.items()))

    def chips(self, r):
        e, out = self.e, []
        ids = self.b.pix.folder_ids
        if r.folder:
            if r.space == "other":
                label = "%s · %d" % (r.owner, len(r.photos))
            else:
                label = ("Shared Space · %d" if r.space == "shared" else "Photos · %d") % len(r.photos)
            if r.videos:
                label += " + %d video%s" % (r.videos, "" if r.videos == 1 else "s")
            if r.space == "other":
                out.append(self.link("f", fs_path(r.folder, self.ctx), label, "chip",
                                     "%s's folder (File Station)" % r.owner))
            else:
                out.append(self.link("p", ids.get(r.folder), label, "chip", "Open the folder in Synology Photos"))
            for name, x in r.others.items():
                label = "%s · %d" % (name, x["photos"])
                if x["videos"]:
                    label += " + %d video%s" % (x["videos"], "" if x["videos"] == 1 else "s")
                out.append(self.link("f", fs_path(x["folder"], self.ctx), label, "chip",
                                     "%s's folder of this event (File Station)" % name))
        if r.kind == "album" and r.album:
            al, placed = r.album
            label = "Album · %s%s" % (mc.plural(placed + al.others + sum(al.phone.values()), "photo"),
                                      " · shared" if al.shared else "")
            out.append(self.link("p", "album/%s" % al.id, label, "chip ok", "Open the album in Synology Photos"))
            if r.members:
                out.append('<span class="chip">%s</span>' % mc.plural(len(r.members), "folder"))
            out.append(self.phone_chips(al))
            if al.others:
                out.append('<span class="chip">+ %d from other people</span>' % al.others)
        elif r.album:
            al, n = r.album
            # complete = it holds (nearly) all photos of the entry's own folder; another user's photos in it
            # are counted, not checked (her copies of yours are left out on purpose)
            total, mine = len(r.stems), r.album_own if r.album_own is not None else n
            cls, label = "chip ok", "Album · %d%s" % (n, " · shared" if al.shared else "")
            if total and mine < 0.9 * total:
                cls, label = "chip todo", "Album · %d of %d%s%s" % (
                    mine, total, (" + %d" % (n - mine)) if n > mine else "", " · shared" if al.shared else "")
            out.append(self.link("p", "album/%s" % al.id, label, cls, al.name))
            out.append(self.phone_chips(al))
            extra = sum(k for _, k in al.extra)
            if extra:
                out.append('<span class="chip" title="%s">+ %d from %s</span>' % (
                    e(", ".join("%s (%d)" % (self.b.rows[key].title if key in self.b.rows else os.path.basename(key),
                                             k) for key, k in al.extra)),
                    extra, "another folder" if len(al.extra) == 1 else "other folders"))
        elif r.kind == "event" and not r.in_albums:
            out.append('<span class="chip none">No album</span>')
        for al, n in sorted((x for x in r.in_albums if not x[0].conditional), key=lambda x: -x[1])[:3]:
            if al.row is not None and al.row.kind == "album":
                out.append('<a class="chip" href="#%s" title="%s">In: %s · %d</a>' % (
                    al.row.anchor, e(al.name), e(al.name), n))
            else:
                out.append(self.link("p", "album/%s" % al.id, "In: %s · %d" % (al.name, n), "chip"))
        for ev in r.events:
            label = "Videos · %d clip%s · %s" % (ev.videos, "" if ev.videos == 1 else "s", pc.human(ev.size))
            out.append(self.fs(ev.path, label, "chip"))
        if r.films:
            main = max(r.films, key=lambda x: x.rec["s"])
            label = "Film · %s" % film_title(main.file)
            if len(r.films) > 1:
                label += " +%d" % (len(r.films) - 1)
            out.append(self.link("x", film_title(main.file), label, "chip ok", "Search Plex for the film"))
        elif r.events and r.kind in ("event", "video"):
            out.append('<span class="chip none">No film</span>')
        folders = OrderedDict((pr.folder, pr) for pr in r.projects)
        for pr in list(folders.values())[:2]:
            n = sum(1 for x in r.projects if x.folder == pr.folder)
            out.append(self.fs(pr.folder, "Premiere · %s%s" % (pr.title, " (%d projects)" % n if n > 1 else ""),
                               "chip"))
        if r.phone:
            recent = r.range and (dt.date.today() - r.range[1]).days <= self.b.ccfg.recent_days
            where = Counter(os.path.dirname(x.file) for x in r.phone).most_common(1)[0][0]
            out.append(self.fs(where, "Phone · %d more in MobileBackup" % len(r.phone),
                               "chip todo" if recent else "chip"))
        if r.kind == "video":
            out.append('<span class="chip none">No Photos folder</span>')
        if r.look:
            more = " (+%d)" % (len(r.look) - 1) if len(r.look) > 1 else ""
            out.append('<span class="chip look" title="%s">Look: %s%s</span>' % (
                e("; ".join(r.look)), e(r.look[0]), more))
        return "".join(out)

    def details(self, r):
        e, lis = self.e, []
        if r.folder:
            subs = ", ".join("%s (%d)" % (e(s), n) for s, n in r.subs.most_common(6))
            lis.append("%s · %s · %s%s" % (self.fs(r.folder, self.rel(r.folder)), mc.plural(len(r.photos), "photo"),
                                           pc.human(r.size), (" · subfolders: " + subs) if subs else ""))
        for name, x in r.others.items():
            lis.append("%s · %s · %s" % (self.fs(x["folder"], self.rel(x["folder"])), mc.plural(x["photos"], "photo"),
                                         pc.human(x["size"])))
        if r.album:
            al, n = r.album
            lis.append("Album %s%s%s" % (self.link("p", "album/%s" % al.id, "“%s”" % al.name, ""),
                                          " · shared" if al.shared else "", " · smart album" if al.conditional else ""))
            for (who, label, root), k in sorted(al.phone.items()):
                lis.append("In the album, added from %s %s: %s · %d" % (
                    e(self.whose(who)), e(label), self.fs(root, self.rel(root)), k))
            for key, k in al.extra if r.kind != "album" else ():
                xr = self.b.rows.get(key)
                name = e(xr.title if xr is not None else os.path.basename(key))
                lis.append("In the album, from %s · %d" % (
                    '<a href="#%s">%s</a>' % (xr.anchor, name) if xr is not None else name, k))
        for al, n in r.in_albums:
            lis.append("Also in album “%s” (%d)" % (e(al.name), n))
        for why in r.look:
            lis.append("Needs a look: %s" % e(why))
        if r.kind == "album":
            for t, n in r.members:
                tr = self.b.tops.get(t)
                name = e(self.rel(t) if any(pc.inside(t, o.photos) for o in self.b.others) else os.path.basename(t))
                lis.append('<a href="#%s">%s</a> · %d' % (tr.anchor, name, n) if tr else "%s · %d" % (name, n))
        for ev in r.events:
            bits = [mc.plural(ev.videos, "clip"), pc.human(ev.size)]
            if ev.day_folders:
                bits.append(mc.plural(len(ev.day_folders), "day folder"))
            if ev.first:
                bits.append("recorded " + fmt_range((ev.first, ev.last)))
            lis.append("%s · %s" % (self.fs(ev.path, self.rel(ev.path)), " · ".join(bits)))
        for f in sorted(r.films, key=lambda x: x.file):
            bits = [x for x in (mc.fmt_len(f.rec.get("du")), pc.human(f.rec["s"])) if x]
            lis.append("Film %s · %s · %s" % (self.fs(f.file, self.rel(f.file)), " · ".join(bits),
                                              self.link("x", film_title(f.file), "Plex", "")))
        for pr in r.projects:
            bits = [mc.plural(len(pr.found), "file") + " used"]
            if pr.missing:
                bits.append("%d not found" % len(pr.missing))
            if pr.mtime:
                bits.append("changed " + pr.mtime.strftime("%Y-%m-%d"))
            lis.append("Premiere %s · %s" % (self.fs(pr.path, self.rel(pr.path)), " · ".join(bits)))
        if r.phone:
            where = Counter(os.path.dirname(x.file) for x in r.phone)
            lis.append("Phone photos and videos from these days, only in MobileBackup: %s" % ", ".join(
                "%s (%d)" % (self.fs(d, self.rel(d)), n) for d, n in where.most_common(4)))
        return "<ul class=\"wh\">%s</ul>" % "".join("<li>%s</li>" % x for x in lis) if lis else ""

    def row_html(self, r):
        e = self.e
        if r.thumbs:
            th = "".join('<img loading="lazy" src="%s" alt="">' % e(s) for s in r.thumbs)
        else:
            label = {"video": "Video", "film": "Film", "project": "Premiere", "album": "Album"}.get(r.kind, "")
            th = '<div class="ph">%s</div>' % label
        title = e(r.title)
        if r.folder and r.space == "other":
            title = self.link("f", fs_path(r.folder, self.ctx), r.title, "")
        elif r.folder:
            title = self.link("p", self.b.pix.folder_ids.get(r.folder), r.title, "")
        elif r.kind == "album" and r.album:
            title = self.link("p", "album/%s" % r.album[0].id, r.title, "")
        date = '<span class="dt">%s</span>' % e(fmt_range(r.range)) if r.range else ""
        words = [r.title, self.rel(r.folder) if r.folder else "", date and fmt_range(r.range)]
        words += [ev.name for ev in r.events] + [os.path.basename(f.file) for f in r.films]
        words += [pr.title for pr in r.projects] + [al.name for al, _ in r.in_albums]
        words += [r.album[0].name] if r.album else []
        words += [os.path.basename(t) for t, _ in r.members] + list(r.subs)
        words += [r.owner or ""] + list(r.others)
        return ('<article class="row" id="%s" data-f="%s" data-s="%s"><div class="th">%s</div><div class="bd">'
                '<div class="tt">%s%s</div><div class="chips">%s</div><details><summary>Where</summary>%s'
                '</details></div></article>' % (
                    r.anchor, " ".join(sorted(self.flags(r))), e(search_text(words)), th, title, date,
                    self.chips(r), self.details(r)))

    def render(self, rows):
        e = self.e
        ordered = sorted(rows.values(), key=lambda r: (r.sort_key(), r.title.lower()), reverse=True)
        groups = OrderedDict()
        for r in ordered:
            y = r.sort_key()[0]
            groups.setdefault(y or "No date", []).append(r)
        counts = Counter(f for r in ordered for f in self.flags(r))
        kinds = Counter(r.kind for r in ordered)
        n_films = sum(len(r.films) for r in ordered)
        n_events = len(self.an.events)
        p = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             '<title>NAS catalog</title><style>%s%s</style></head><body><main>' % (pc.CSS, CSS)]
        p.append("<h1>NAS catalog</h1>")
        p.append(nav_html("events", ""))
        theirs = ""
        for o in self.b.others:
            own = sum(1 for r in ordered if r.owner == o.name)
            joined = sum(1 for r in ordered if o.name in r.others)
            theirs += " · %s: %d folders (%d with an event of yours)" % (o.name, own + joined, joined)
        p.append('<p class="muted lead">%d Photos folders · %d Shared Space%s · %d video events · %d films · '
                 '%d albums · updated %s · catalog %s</p>' % (
                     kinds["event"], kinds["shared"], e(theirs), n_events, n_films, len(self.b.pix.albums),
                     e(dt.datetime.now().strftime("%Y-%m-%d %H:%M")), VERSION))
        for n in self.notes:
            p.append('<div class="warn">%s</div>' % e(n))
        p.append('<div class="bar"><input id="q" type="search" placeholder="Search events, places, years, films" '
                 'autocomplete="off"><span class="muted" id="count"></span></div>')
        p.append('<div class="pills">%s</div>' % "".join(
            '<button class="flt%s" data-f="%s">%s<span>%s</span></button>' % (
                " on" if not f else "", f, e(label), len(ordered) if not f else counts.get(f, 0))
            for f, label in self.filters()))
        p.append('<div class="years">%s</div>' % "".join(
            '<a href="#y-%s">%s</a>' % (y, y) for y in groups))
        if self.reports:
            p.append('<div class="reports muted">Latest reports: %s</div>' % " · ".join(
                '<a href="%s">%s</a> (%s)' % (e(href), e(label), e(when)) for label, href, when in self.reports))
        for y, rs in groups.items():
            p.append('<section class="yr" id="y-%s"><h2>%s</h2>' % (y, y))
            p.extend(self.row_html(r) for r in rs)
            p.append("</section>")
        p.append('<p id="none" hidden>Nothing matches. Try fewer words, or another filter.</p>')
        p.append('<p class="muted" style="margin-top:30px;font-size:13px">Read-only catalog, rebuilt by catalog.py '
                 'from the folders on the NAS and Synology Photos (took %d s). Links open Synology Photos, '
                 'File Station and Plex on the NAS you opened this page from.</p>' % round(self.seconds))
        cfgjs = json.dumps({"nas": self.b.ccfg.nas, "dsm": self.b.ccfg.dsm_port, "plex": self.b.ccfg.plex_port})
        p.append("<script>%s</script></main></body></html>" % (JS % cfgjs))
        return "".join(p)


# --------------------------------------------------------------------------
# Tabs and page frame shared by all pages

DOC_CSS = """
.lead a{color:#6b4a0c}
article.doc{background:#fff;border-radius:10px;padding:18px 24px 22px;margin:14px 0;max-width:860px;line-height:1.55;overflow-wrap:anywhere}
article.doc h1{font:600 25px Georgia,serif;margin:0 0 10px}
article.doc h2{font-size:18px;margin:28px 0 8px;padding-top:8px;border-top:1px solid #eee}
article.doc h3{font-size:15px;margin:18px 0 6px}article.doc h4{font-size:14px;margin:14px 0 4px}
article.doc p{margin:8px 0}article.doc li{margin:3px 0}article.doc ul,article.doc ol{padding-left:22px}
article.doc li.task{list-style:none;margin-left:-18px}.box{font-size:15px}
article.doc table{border-collapse:collapse;width:100%;font-size:13.5px;margin:10px 0}
article.doc th,article.doc td{border-bottom:1px solid #eee;padding:5px 8px;text-align:left;vertical-align:top}
article.doc th{color:#555;background:#faf8f4}
article.doc pre{background:#f4f1ec;padding:10px 12px;border-radius:8px;overflow-x:auto;font-size:12.5px;line-height:1.4}
article.doc pre code{background:none;padding:0;font-size:12.5px}
article.doc blockquote{margin:10px 0;padding:6px 14px;background:#fbf6ea;border-left:3px solid #d9b56c;border-radius:0 8px 8px 0}
article.doc img{max-width:100%;border-radius:6px}
article.doc a{color:#6b4a0c}
.toc{font-size:13px;background:#faf8f4;border-radius:8px;padding:8px 14px;margin:6px 0 12px}
.toc a{color:#6b4a0c;margin-right:12px;white-space:nowrap;line-height:1.9}
.pager{display:flex;justify-content:space-between;gap:10px;font-size:13px;max-width:860px}
.pager a{color:#6b4a0c}
ul.pages{list-style:none;padding:0;max-width:860px}
ul.pages li{background:#fff;border-radius:10px;padding:10px 14px;margin:8px 0}
ul.pages a{font-weight:600;color:#222;text-decoration:none;font-size:15px}ul.pages a:hover{text-decoration:underline}
ul.pages p{margin:3px 0 0;color:#6b665f;font-size:13px}
table.runs{border-collapse:collapse;background:#fff;border-radius:10px;width:100%;font-size:13px;margin:8px 0}
table.runs th,table.runs td{padding:6px 9px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
table.runs th{color:#555}table.runs td.w{min-width:200px}table.runs a{color:#6b4a0c}
.st{display:inline-block;padding:0 8px;border-radius:10px;font-size:12px;white-space:nowrap}
.st.ok{background:#dcefdc;color:#24502a}.st.warn{background:#fbe7c2;color:#6b4a0c}.st.err{background:#f6d9d3;color:#7a2418}
.st.none{border:1px dashed #d9d1c4;color:#8a847a}
@media (max-width:640px){article.doc{padding:14px 14px 18px}}
"""


def nav_html(active, up):
    """The tabs; up is '' on the top pages and '../' inside cookbook/."""
    tabs = (("events", "index.html", "Events"), ("cookbook", "cookbook/index.html", "Cookbook"),
            ("scripts", "scripts.html", "Scripts"))
    return '<nav class="tabs">%s</nav>' % "".join(
        '<a%s href="%s%s">%s</a>' % (' class="on"' if key == active else "", up, href, label)
        for key, href, label in tabs)


def page_open(title, active, up=""):
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>%s</title><style>%s%s%s</style></head><body><main><h1>NAS catalog</h1>%s'
            % (html.escape(title), pc.CSS, CSS, DOC_CSS, nav_html(active, up)))


def write_text(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# Cookbook: Markdown pages you write in home/Cookbook, shown in the catalog

MD_EMPH = ((re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*"), r"<b>\1</b>"),
           (re.compile(r"(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])"), r"<i>\1</i>"))
LIST_RE = re.compile(r"^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$")
TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
HEADING_RE = re.compile(r"^(#{1,4})\s+(.*?)\s*#*\s*$")
MD_ASSET_EXT = {"png", "jpg", "jpeg", "gif", "svg", "webp", "pdf"}


class Markdown(object):
    """Enough Markdown for a cookbook: headings, paragraphs, lists (nested, and
    [ ] / [x] checkboxes), tables, code, quotes, links, images, and
    [[text]] = search the catalog's events for text. HTML in the text is shown
    as text, never run."""

    def __init__(self, link):
        self.link = link
        self.ids = set()
        self.headings = []

    def slug(self, text):
        s = re.sub(r"[^a-z0-9]+", "-", fold(re.sub(r"[`*]", "", text))).strip("-") or "section"
        base, k = s, 2
        while s in self.ids:
            s, k = "%s-%d" % (base, k), k + 1
        self.ids.add(s)
        return s

    def emph(self, text):
        for rx, rep in MD_EMPH:
            text = rx.sub(rep, text)
        return text

    def inline(self, text):
        e = html.escape
        keep = []

        def hold(s):
            keep.append(s)
            return "\x00%d\x00" % (len(keep) - 1)

        text = re.sub(r"`([^`]+)`", lambda m: hold("<code>%s</code>" % e(m.group(1))), text)
        text = re.sub(r"!\[([^\]]*)\]\(\s*<?([^)>]+?)>?\s*\)", lambda m: hold(
            '<img src="%s" alt="%s" loading="lazy">' % (e(self.link(m.group(2)), quote=True), e(m.group(1)))), text)
        text = re.sub(r"\[\[([^\]]+)\]\]", lambda m: hold('<a href="%s">%s</a>' % (
            e(self.link("event:" + m.group(1)), quote=True), self.emph(e(m.group(1))))), text)
        text = re.sub(r"\[([^\]]+)\]\(\s*<?([^)>]+?)>?\s*\)", lambda m: hold('<a href="%s">%s</a>' % (
            e(self.link(m.group(2)), quote=True), self.emph(e(m.group(1))))), text)
        text = re.sub(r"<(https?://[^>\s]+)>|(?<![\w\"'=/])(https?://[^\s<>()\]]+[^\s<>()\].,;:!?])",
                      lambda m: hold('<a href="%s">%s</a>' % (e(m.group(1) or m.group(2), quote=True),
                                                              e(m.group(1) or m.group(2)))), text)
        text = self.emph(e(text, quote=False))
        return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], text)

    def render(self, text):
        lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ").split("\n")
        return "\n".join(self.blocks(lines))

    def blocks(self, lines):
        out, para, i, n = [], [], 0, len(lines)

        def flush():
            if para:
                parts = [self.inline(x.strip()) + ("<br>" if x.endswith("  ") else "") for x in para]
                out.append("<p>%s</p>" % " ".join(parts))
                del para[:]

        while i < n:
            line = lines[i]
            s = line.strip()
            if not s:
                flush()
                i += 1
                continue
            if s.startswith("```"):
                flush()
                j, code = i + 1, []
                while j < n and not lines[j].strip().startswith("```"):
                    code.append(lines[j])
                    j += 1
                out.append("<pre><code>%s</code></pre>" % html.escape("\n".join(code)))
                i = j + 1
                continue
            m = HEADING_RE.match(s)
            if m:
                flush()
                level, t = len(m.group(1)), m.group(2)
                hid = self.slug(t)
                self.headings.append((level, t, hid))
                out.append('<h%d id="%s">%s</h%d>' % (level, hid, self.inline(t), level))
                i += 1
                continue
            if re.match(r"^(-{3,}|\*{3,}|_{3,})$", s.replace(" ", "")):
                flush()
                out.append("<hr>")
                i += 1
                continue
            if s.startswith("|") and i + 1 < n and TABLE_SEP_RE.match(lines[i + 1]):
                flush()
                rows, j = [s], i + 2
                while j < n and lines[j].strip().startswith("|"):
                    rows.append(lines[j].strip())
                    j += 1
                out.append(self.table(rows))
                i = j
                continue
            if s.startswith(">"):
                flush()
                quote, j = [], i
                while j < n and lines[j].strip().startswith(">"):
                    quote.append(re.sub(r"^\s*>\s?", "", lines[j]))
                    j += 1
                out.append("<blockquote>%s</blockquote>" % "\n".join(self.blocks(quote)))
                i = j
                continue
            if LIST_RE.match(line) and not para:
                items, j = [], i
                while j < n:
                    lm = LIST_RE.match(lines[j])
                    if lm:
                        items.append([len(lm.group(1)), lm.group(2)[0].isdigit(), lm.group(3)])
                        j += 1
                    elif lines[j].strip() and lines[j].startswith("  ") and items:
                        items[-1][2] += " " + lines[j].strip()      # the item goes on
                        j += 1
                    elif not lines[j].strip() and j + 1 < n and LIST_RE.match(lines[j + 1]):
                        j += 1                                       # a blank line between items
                    else:
                        break
                out.append(self.list(items))
                i = j
                continue
            para.append(line)
            i += 1
        flush()
        return out

    def list(self, items):
        tag = "ol" if items[0][1] else "ul"
        out, i = ["<%s>" % tag], 0
        while i < len(items):
            ind, _, text = items[i]
            j = i + 1
            while j < len(items) and items[j][0] > ind:
                j += 1
            box, cls = "", ""
            m = re.match(r"^\[([ xX])\]\s+(.*)$", text)
            if m:
                box = '<span class="box">%s</span> ' % ("☑" if m.group(1) != " " else "☐")
                text, cls = m.group(2), ' class="task"'
            out.append("<li%s>%s%s%s</li>" % (cls, box, self.inline(text),
                                             self.list(items[i + 1:j]) if j > i + 1 else ""))
            i = j
        out.append("</%s>" % tag)
        return "".join(out)

    def table(self, rows):
        def cells(r):
            r = r.strip()
            r = r[1:] if r.startswith("|") else r
            r = r[:-1] if r.endswith("|") and not r.endswith("\\|") else r
            return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", r)]
        head = "".join("<th>%s</th>" % self.inline(c) for c in cells(rows[0]))
        body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % self.inline(c) for c in cells(r)) for r in rows[1:])
        return '<div class="wide"><table><tr>%s</tr>%s</table></div>' % (head, body)


def md_title(text, filename):
    m = re.search(r"^#\s+(.+?)\s*#*\s*$", text, re.M)
    if m:
        return re.sub(r"[`*]", "", m.group(1)).strip()
    return re.sub(r"^\d+[\s._-]*", "", os.path.splitext(filename)[0]) or filename


def md_summary(text):
    """The first paragraph of a page as plain text (for the list of pages)."""
    for block in re.split(r"\n\s*\n", text):
        b = block.strip()
        if not b or b.startswith(("#", "|", "```", "-", "*", ">", "!")) or re.match(r"^\d+[.)]\s", b):
            continue
        b = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", b)
        b = re.sub(r"[`*]|\[\[|\]\]", "", " ".join(b.split()))
        return b if len(b) <= 180 else b[:177].rsplit(" ", 1)[0] + " …"
    return ""


def md_slug(filename):
    return re.sub(r"[^a-z0-9]+", "-", fold(os.path.splitext(filename)[0])).strip("-") or "page"


class Cookbook(object):
    def __init__(self):
        self.pages = []          # (title, href from the catalog folder, summary, search text)
        self.anchors = []        # (heading text folded, href from the catalog folder)
        self.src = ""
        self.found = False


def build_cookbook(ctx, ccfg, out):
    """Renders home/<cookbook>/*.md into <catalog>/cookbook/ (pages sorted by
    file name, e.g. '01 Start here.md'). Pictures and PDFs in the cookbook
    folder (also in subfolders) are copied along. The cookbook folder is only
    read; everything in <catalog>/cookbook/ is rebuilt on every run."""
    cb = Cookbook()
    src = os.path.join(ctx.home, ccfg.cookbook)
    dst = os.path.join(out, "cookbook")
    cb.src = src
    os.makedirs(dst, exist_ok=True)
    md, assets = [], []
    if os.path.isdir(src) and not os.path.islink(src):
        cb.found = True
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = sorted(d for d in dirnames if not pc.skip_dir(d)
                                 and not os.path.islink(os.path.join(dirpath, d)))
            for fn in sorted(filenames):
                p = os.path.join(dirpath, fn)
                if fn.startswith(".") or not os.path.isfile(p) or os.path.islink(p):
                    continue
                ext = os.path.splitext(fn)[1][1:].lower()
                if ext == "md" and dirpath == src:
                    md.append(p)
                elif ext in MD_ASSET_EXT:
                    assets.append(p)
    md.sort(key=lambda p: fold(os.path.basename(p)))
    slugs, used = {}, set()
    for p in md:
        s = md_slug(os.path.basename(p))
        while s in used or s == "index":
            s += "-2"
        used.add(s)
        slugs[os.path.basename(p).lower()] = s + ".html"
        slugs[os.path.splitext(os.path.basename(p))[0].lower()] = s + ".html"
    written = {"index.html"}

    def link(target):
        t = target.strip()
        if t.startswith("event:"):
            return "../index.html#q=" + urllib.parse.quote(t[len("event:"):].strip())
        if re.match(r"^[a-z][a-z0-9+.-]*:", t, re.I) or t.startswith("#"):
            return t
        path, _, frag = t.partition("#")
        path = urllib.parse.unquote(path)
        key = os.path.basename(path).lower()
        if key in slugs:
            return slugs[key] + ("#" + frag if frag else "")
        if key in ("index.html", "../index.html") or path in ("../index.html", "../scripts.html"):
            return t
        return urllib.parse.quote(path.lstrip("/")) + ("#" + frag if frag else "")

    for p in assets:
        rel = os.path.relpath(p, src)
        target = os.path.join(dst, rel)
        try:
            st = os.stat(p)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if not os.path.exists(target) or int(os.stat(target).st_mtime) != int(st.st_mtime) \
                    or os.stat(target).st_size != st.st_size:
                shutil.copyfile(p, target + ".tmp")
                os.utime(target + ".tmp", (st.st_atime, st.st_mtime))
                os.replace(target + ".tmp", target)
            written.add(rel)
        except OSError as err:
            pc.log("cookbook: %s not copied: %s" % (rel, err))
    rendered = []
    for p in md:
        try:
            with open(p, encoding="utf-8-sig", errors="replace") as f:
                text = f.read()
        except OSError as err:
            pc.log("cookbook: %s not read: %s" % (os.path.basename(p), err))
            continue
        fn = os.path.basename(p)
        conv = Markdown(link)
        body = conv.render(text)
        title = md_title(text, fn)
        href = slugs[fn.lower()]
        rendered.append((p, fn, title, href, body, conv.headings, text))
        cb.pages.append((title, "cookbook/" + href, md_summary(text), search_text([title, text])))
        for level, t, hid in conv.headings:
            cb.anchors.append((fold(t), "cookbook/%s#%s" % (href, hid)))
    e = html.escape
    for k, (p, fn, title, href, body, heads, text) in enumerate(rendered):
        h2 = [(t, hid) for level, t, hid in heads if level == 2]
        toc = ('<div class="toc"><b>On this page:</b> %s</div>' % " ".join(
            '<a href="#%s">%s</a>' % (hid, e(re.sub(r"[`*]", "", t))) for t, hid in h2)) if len(h2) >= 4 else ""
        if toc and body.startswith("<h1"):
            cut = body.index("</h1>") + 5
            body = body[:cut] + toc + body[cut:]
        elif toc:
            body = toc + body
        prev = rendered[k - 1] if k > 0 else None
        nxt = rendered[k + 1] if k + 1 < len(rendered) else None
        when = dt.datetime.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M")
        page = [page_open(title + " · Cookbook", "cookbook", "../"),
                '<p class="muted lead"><a href="index.html">Cookbook</a> › %s</p>' % e(title),
                '<article class="doc">%s</article>' % body,
                '<div class="pager"><span>%s</span><span>%s</span></div>' % (
                    ('← <a href="%s">%s</a>' % (prev[3], e(prev[2]))) if prev else "",
                    ('<a href="%s">%s</a> →' % (nxt[3], e(nxt[2]))) if nxt else ""),
                '<p class="muted" style="margin-top:24px;font-size:12.5px">Written in <code>%s</code> (changed %s). '
                'Edit it there with any text editor; the catalog shows the change after its next run.</p>' % (
                    e(os.path.relpath(p, ctx.home) if pc.inside(p, ctx.home) else p), e(when)),
                "</main></body></html>"]
        write_text(os.path.join(dst, href), "".join(page))
        written.add(href)
    # the list of pages
    p = [page_open("Cookbook", "cookbook", "../")]
    if cb.pages:
        p.append('<p class="muted lead">%d pages, written by you in <code>%s</code>.</p>' % (
            len(cb.pages), e(os.path.relpath(src, ctx.home))))
        p.append('<div class="bar"><input id="q" type="search" placeholder="Search the cookbook" autocomplete="off">'
                 '<span class="muted" id="count"></span></div><ul class="pages">')
        for title, href, summary, words in cb.pages:
            p.append('<li data-s="%s"><a href="%s">%s</a>%s</li>' % (
                e(words), e(href[len("cookbook/"):]), e(title), "<p>%s</p>" % e(summary) if summary else ""))
        p.append('</ul><p id="none" hidden>Nothing matches.</p>')
        p.append("<script>(function(){var q=document.getElementById('q'),li=document.querySelectorAll('ul.pages li');"
                 "function f(s){return s.normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase();}"
                 "function a(){var t=f(q.value).split(/\\s+/).filter(Boolean),n=0;Array.prototype.forEach.call(li,"
                 "function(l){var ok=t.every(function(w){return l.getAttribute('data-s').indexOf(w)>=0;});"
                 "l.hidden=!ok;if(ok)n++;});document.getElementById('count').textContent=n+' of '+li.length;"
                 "document.getElementById('none').hidden=n>0;}q.addEventListener('input',a);a();})();</script>")
    else:
        p.append('<article class="doc"><h2 style="border:0;margin-top:0">No cookbook pages yet</h2>'
                 '<p>Put your pages as Markdown files (<code>.md</code>) into <code>%s</code> in your home folder, '
                 'e.g. <code>01 Start here.md</code>. They are listed here in the order of their file names. '
                 'Pictures go next to them (or in a subfolder) and are shown with '
                 '<code>![text](picture.jpg)</code>.</p><p>%s</p></article>' % (
                     e(ccfg.cookbook), "The folder doesn't exist yet." if not cb.found else "The folder is empty."))
    p.append("</main></body></html>")
    write_text(os.path.join(dst, "index.html"), "".join(p))
    # remove what is no longer in the cookbook folder
    for dirpath, dirnames, filenames in os.walk(dst, topdown=False):
        for fn in filenames:
            rel = os.path.relpath(os.path.join(dirpath, fn), dst)
            if rel not in written:
                try:
                    os.remove(os.path.join(dirpath, fn))
                except OSError:
                    pass
        if dirpath != dst:
            try:
                os.rmdir(dirpath)
            except OSError:
                pass
    return cb


# --------------------------------------------------------------------------
# Scripts: every script with its version, its last run and its report

SCRIPT_ORDER = ("onthisday", "whatsnew", "albumtool", "catalog", "sanitycheck", "mediacheck", "albumcheck",
                "albumpairs", "sharedcheck", "photocleanup", "dedupe", "crosscheck", "handover", "joinfolders", "phoneswap",
                "videotidy", "mediasort", "findvideos")
SCRIPT_REPORTS = {"photocleanup": ("Photo cleanup", "Photo dates"), "mediacheck": ("Media check",),
                  "videotidy": ("Video tidy",), "mediasort": ("Media sort",), "albumcheck": ("Album check",),
                  "albumtool": ("Album tool",), "albumpairs": ("Album pairs",), "sharedcheck": ("Shared check",),
                  "handover": ("Handover", "Handback"), "crosscheck": ("Crosscheck",), "joinfolders": ("Join",),
                  "sanitycheck": ("Sanity check",), "phoneswap": ("Phone swap",), "dedupe": ("Dedupe",)}
LOGGED = ("photocleanup", "mediacheck", "videotidy", "mediasort", "albumcheck", "albumtool", "catalog", "findvideos",
          "sharedcheck", "albumpairs", "handover", "crosscheck", "joinfolders", "sanitycheck", "phoneswap",
          "dedupe")
USER_RE = re.compile(r"--user (\S+)")
RUN_START_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (%s) (\d+(?:\.\d+)+)\b ?(.*)$" % "|".join(LOGGED))
LINE_TIME_RE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ")
VERSION_RE = re.compile(r"^VERSION\s*=\s*[\"']([^\"']+)[\"']", re.M)
LOG_TAIL = 4 << 20
# the last lines of a finished run (scan: report, apply: done, undo, the catalog itself, ...); a run
# without one stopped early (the scripts write their log before an unexpected error is printed)
END_RE = re.compile(r"^(report: |done: |[a-z]+(?: --test)? done: |undo finished|nothing to undo|test run finished|"
                    r"skipped: |catalog: /|snapshot: |.*; list: /|discard(?: --test)?: 0 files )")
NO_END_CHECK = ("findvideos",)
DAILY = {"albumtool": "update", "catalog": ""}      # flagged when a daily run stops happening
ONTHISDAY_SCRIPTS = ("onthisday.py", "whatsnew.py")  # in ../onthisday/, with their own tasks and logs


def script_infos():
    """[(name, file, version, what it does)] for the scripts next to this one,
    and On This Day and What's New in ../onthisday/."""
    try:
        files = sorted(p for p in os.listdir(SCRIPT_DIR) if p.endswith(".py"))
    except OSError as err:
        pc.log("scripts not listed: %s" % err)
        files = []
    paths = [os.path.join(SCRIPT_DIR, p) for p in files]
    for name in ONTHISDAY_SCRIPTS:
        ot = os.path.join(os.path.dirname(SCRIPT_DIR), "onthisday", name)
        if os.path.isfile(ot):
            paths.append(ot)
    out = []
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                head = f.read(30000)
        except OSError:
            continue
        m = VERSION_RE.search(head)
        if not m:
            continue
        what = ""
        d = re.search(r'"""\s*(.*?)(?:\n\s*\n|""")', head, re.S)
        if d:
            what = " ".join(d.group(1).split())
            what = re.sub(r"^\S+\.py\s+[\d.]+\s*[-–:]\s*", "", what)
            what = what.replace("e.g.", "e\0g\0").replace("i.e.", "i\0e\0")      # not the end of a sentence
            parts = re.split(r"(?<=[a-z)])([.:])\s", what)
            what = parts[0]
            if len(what) < 20 and len(parts) > 2 and parts[1] == ":":           # "read-only: one user's ..."
                what += ": " + parts[2]
            what = what.rstrip(".:").replace("\0", ".")
            if len(what) > 150:
                what = what[:147].rsplit(" ", 1)[0] + " …"
        name = os.path.splitext(os.path.basename(p))[0]
        out.append((name, p, m.group(1), what))
    order = {n: i for i, n in enumerate(SCRIPT_ORDER)}
    return sorted(out, key=lambda x: (order.get(x[0], 99), x[0]))


def read_runs(ctx, extra=()):
    """The runs in the shared log (PhotoCleanup/photocleanup.log), the scripts' own
    logs (EXTRA_LOGS) and extra (the other users' photocleanup logs, read as root),
    oldest first, plus this run (last). A run is written to a log again at each of
    its steps, so a run seen twice keeps its last, longest copy."""
    sources = [read_tail(os.path.join(ctx.work, "photocleanup.log"), LOG_TAIL)]
    sources += [read_tail(os.path.join(ctx.work, rel), LOG_TAIL) for rel in EXTRA_LOGS]
    sources += [list(x) for x in extra]
    sources.append(list(pc.LOG_LINES))
    runs = OrderedDict()
    for lines in sources:
        cur = None                  # each log on its own: a run's lines never continue in another file
        for line in lines:
            m = RUN_START_RE.match(line)
            if m:
                key = (m.group(1), m.group(2), m.group(4))
                u = USER_RE.search(m.group(4))
                cur = {"time": m.group(1), "script": m.group(2), "version": m.group(3), "args": m.group(4),
                       "user": u.group(1) if u else "", "errors": [], "problems": [], "last": "", "ended": False}
                runs.pop(key, None)
                runs[key] = cur
                continue
            if cur is None:
                continue
            body = line[20:] if LINE_TIME_RE.match(line) else line
            b = body.strip()
            if not b:
                continue
            if b.startswith("ERROR"):
                cur["errors"].append(b)
            elif b.lower().startswith(("problem", "warning")) or re.match(r"^(skipped|not changed)\b.*error", b):
                cur["problems"].append(b)
            if END_RE.match(b):
                cur["ended"] = True
            cur["last"] = b
    out = sorted(runs.values(), key=lambda r: r["time"])
    # this run comes last (it is still going)
    m = RUN_START_RE.match(pc.LOG_LINES[0]) if pc.LOG_LINES else None
    mine = runs.get((m.group(1), m.group(2), m.group(4))) if m else None
    if mine is not None:
        out = [r for r in out if r is not mine] + [mine]
    return out


def run_status(run):
    e = html.escape
    if run["errors"]:
        return '<span class="st err">error</span> %s' % e(run["errors"][-1][:200])
    if not run["ended"] and run["script"] not in NO_END_CHECK:
        return '<span class="st err">didn\'t finish</span> <span class="muted">last line: %s</span>' % e(
            run["last"][:160] or "(none)")
    if run["problems"]:
        return '<span class="st warn">%s</span> %s' % (mc.plural(len(run["problems"]), "problem"),
                                                      e(run["problems"][-1][:200]))
    return '<span class="st ok">ok</span> <span class="muted">%s</span>' % e(run["last"][:160])


def script_rows(infos, last, me):
    """(name, path, version, what, last run, user) per script: one row per user it ran
    for (yours first; user empty for yours, or when it only ran for one user)."""
    for name, path, version, what in infos:
        by_user = last.get(name) or {}
        if not by_user:
            yield name, path, version, what, None, ""
            continue
        users = sorted(by_user, key=lambda u: (u != me.lower(), u))
        for u in users:
            who = "" if (u == me.lower() or len(users) == 1) else by_user[u]["user"]
            yield name, path, version, what, by_user[u], who


def build_scripts(ctx, out, reports, cb, infos, extra_logs=()):
    e = html.escape
    runs = read_runs(ctx, extra_logs)
    me = ctx.pw.pw_name
    last = {}                       # script -> {user: its last run}
    for r in runs:
        last.setdefault(r["script"], OrderedDict())[r["user"].lower() or me.lower()] = r
    report_href = {label: href for label, href, _ in reports}
    now = dt.datetime.now()
    p = [page_open("Scripts", "scripts")]
    p.append('<p class="muted lead">The scripts in <code>%s</code>: version, last run and result (from the shared '
             'log <code>%s/photocleanup.log</code>, the logs some scripts keep in their own folder there, and the '
             'other users\' photocleanup logs), their latest report, and their cookbook page. A script run for '
             'another user too gets a row per user. Updated %s.</p>' % (
                 e(os.path.relpath(SCRIPT_DIR, ctx.home) if pc.inside(SCRIPT_DIR, ctx.home) else SCRIPT_DIR),
                 e(os.path.relpath(ctx.work, ctx.home)), e(now.strftime("%Y-%m-%d %H:%M"))))
    rows = []
    for name, path, version, what, r, who in script_rows(infos, last, me):
        if name == "catalog" and r is not None and r["version"] == VERSION and r is runs[-1]:
            status = '<span class="st ok">ok</span> <span class="muted">this run made the page you are reading</span>'
        elif r is not None:
            status = run_status(r)
        elif name in ("onthisday", "whatsnew"):
            status = '<span class="st none">its own log</span> <span class="muted">runs from its own tasks; ' \
                     'Task Scheduler emails you if a run fails</span>'
        elif name in LOGGED:
            status = '<span class="st none">no run in the log</span>'
        else:
            status = '<span class="st none">no log</span>'
        when = ""
        if r is not None:
            t = dt.datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S")
            when = "%s<br><span class=\"muted\"><code>%s</code></span>" % (e(t.strftime("%Y-%m-%d %H:%M")),
                                                                         e(r["args"][:80]))
            if r["version"] != version:
                when += '<br><span class="muted">ran %s, the file is %s now</span>' % (e(r["version"]), e(version))
        daily = DAILY.get(name) if not who else None
        if daily is not None:
            dl = [x for x in runs if x["script"] == name and x["args"].startswith(daily)
                  and x["user"].lower() in ("", me.lower())]
            if dl:
                t = dt.datetime.strptime(dl[-1]["time"], "%Y-%m-%d %H:%M:%S")
                if (now - t).total_seconds() > 50 * 3600:
                    status = '<span class="st warn">no daily run since %s</span> %s' % (
                        e(t.strftime("%Y-%m-%d")), status)
        labels = SCRIPT_REPORTS.get(name, ())
        if who and name in ("photocleanup", "dedupe"):
            labels = tuple("%s %s" % (x, who) for x in labels)      # her own reports
        links = ['<a href="%s">%s</a>' % (e(report_href[label]), e(label.lower() if len(labels) > 1 else "report"))
                 for label in labels if label in report_href]
        if name == "catalog":
            links.append('<a href="index.html">events</a>')
        how = next((href for text, href in cb.anchors if text.startswith(name + ".py")), None) or \
            next((href for text, href in cb.anchors if (name + ".py") in text), None)
        if how:
            links.append('<a href="%s">how to</a>' % e(how))
        rows.append('<tr><td><b>%s</b>%s <span class="muted">%s</span><br><span class="muted">%s</span></td>'
                    '<td>%s</td><td class="w">%s</td><td>%s</td></tr>' % (
                        e(name), (" · %s" % e(who)) if who else "", e(version), e(what),
                        when or '<span class="muted">–</span>', status, " · ".join(links)))
    p.append('<div class="wide"><table class="runs"><tr><th>Script</th><th>Last run</th><th>Result</th>'
             '<th>More</th></tr>%s</table></div>' % "".join(rows))
    recent = [r for r in reversed(runs)][:25]
    if recent:
        p.append("<h2>Recent runs</h2>")
        p.append('<div class="wide"><table class="runs"><tr><th>When</th><th>Script</th><th>Command</th>'
                 '<th>Result</th></tr>%s</table></div>' % "".join(
                     '<tr><td style="white-space:nowrap">%s</td><td>%s <span class="muted">%s</span></td>'
                     '<td><code>%s</code></td><td class="w">%s</td></tr>' % (
                         e(r["time"][:16]), e(r["script"]), e(r["version"]), e(r["args"][:90]),
                         '<span class="st ok">ok</span> <span class="muted">this run made the page</span>' if r is runs[-1] and r["script"] == "catalog"
                         else run_status(r)) for r in recent))
    p.append("</main></body></html>")
    write_text(os.path.join(out, "scripts.html"), "".join(p))
    return len(infos)


# --------------------------------------------------------------------------

def copy_reports(ctx, out, others=()):
    """Copy the latest report of each script into out/reports/ (when newer); the
    other users' reports were read as root beforehand."""
    dst_dir = os.path.join(out, "reports")
    found = []
    for o in others:
        for label, mtime, data in o.reports:
            name = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") + ".html"
            dst = os.path.join(dst_dir, name)
            try:
                os.makedirs(dst_dir, exist_ok=True)
                dst_st = os.stat(dst) if os.path.exists(dst) else None
                if dst_st is None or int(dst_st.st_mtime) != int(mtime) or dst_st.st_size != len(data):
                    with open(dst + ".tmp", "wb") as f:
                        f.write(data)
                    os.utime(dst + ".tmp", (mtime, mtime))
                    os.replace(dst + ".tmp", dst)
            except OSError as err:
                pc.log("report %s not copied: %s" % (label, err))
                continue
            when = dt.datetime.fromtimestamp(mtime)
            found.append((label, "reports/" + name, "%d %s" % (when.day, MONTHS[when.month - 1])))
    for label, rel in REPORTS:
        src = os.path.join(ctx.work, rel)
        try:
            st = os.stat(src)
        except OSError:
            continue
        name = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") + ".html"
        dst = os.path.join(dst_dir, name)
        try:
            os.makedirs(dst_dir, exist_ok=True)
            dst_st = os.stat(dst) if os.path.exists(dst) else None
            if dst_st is None or int(dst_st.st_mtime) != int(st.st_mtime) or dst_st.st_size != st.st_size:
                shutil.copyfile(src, dst + ".tmp")
                os.utime(dst + ".tmp", (st.st_atime, st.st_mtime))
                os.replace(dst + ".tmp", dst)
        except OSError as err:
            pc.log("report %s not copied: %s" % (label, err))
            continue
        when = dt.datetime.fromtimestamp(st.st_mtime)
        found.append((label, "reports/" + name, "%d %s" % (when.day, MONTHS[when.month - 1])))
    return found


def save_cache(cache):
    """Save what was read, keeping the entries other scripts need (photocleanup's
    Cache.save keeps only the files looked up in this run)."""
    for path, rec in cache.old.items():
        cache.data.setdefault(path, rec)
    cache.save()


def run(args, cfg, mcfg, ccfg):
    ctx = pc.setup(args, cfg)
    t0 = time.time()
    shared = [os.path.realpath(p) for p in cfg.compare_also
              if p.startswith("/") and os.path.isdir(p) and not os.path.islink(p)]
    others = load_others(cfg, ccfg, ctx)      # read now: their homes are theirs only
    pix = load_photos(cfg, args.user, ctx, shared, others)
    infos = script_infos()          # read now: the scripts' folder may be admin-only
    with pc.AsUser(ctx.pw):
        os.makedirs(ctx.work, exist_ok=True)
        try:
            with pc.Lock(os.path.join(ctx.work, ".lock")):
                return build(args, ctx, cfg, mcfg, ccfg, pix, infos, t0, others)
        except Exception as err:
            pc.log("ERROR: %s: %s" % (err.__class__.__name__, err))      # into the log file too
            raise
        finally:
            pc.write_log(ctx)


def build(args, ctx, cfg, mcfg, ccfg, pix, infos, t0, others=()):
    roots, skip, notes = mc.resolve_roots(ctx, cfg, mcfg)
    roots["holding"] = []
    cache = pc.Cache(os.path.join(ctx.work, "cache.json"))
    col = mc.Collection()
    for area in mc.AREAS:
        for r in roots[area]:
            mc.collect(col, area, r, skip.get(area, [ctx.work]), cache)
    pc.log("found %s (%d files read)" % (", ".join("%s %d" % (a, len(col.by_area[a])) for a in mc.AREAS
                                                   if col.by_area[a]), cache.parsed))
    an = mc.Analysis(ctx, cfg, mcfg, col, roots, {})
    an.index_photos()
    an.index_videos()
    an.index_films()
    an.index_names()
    an.read_projects()
    save_cache(cache)
    if pix.note.startswith("Synology Photos didn't answer"):
        notes.append(pix.note + ". The task must run as root (Task Scheduler, user root).")

    b = Builder(ctx, cfg, mcfg, ccfg, pix, roots, col, an, others)
    rows = b.build()
    out = os.path.join(ctx.home, ccfg.folder)
    tdir = os.path.join(out, "thumbs")
    os.makedirs(tdir, exist_ok=True)
    preloaded = {}
    for o in others:
        preloaded.update(o.thumbs)
    thumbs = Thumbs(tdir, preloaded)
    for r in rows.values():
        if r.folder:
            # another user's folder: the thumbnails picked (and read) as root, in the same order
            prefer = {p for p, _ in r.album[0].items} if r.album and r.kind not in ("album", "other") else ()
            r.thumbs = thumbs.pick(r.photos, ccfg.per_event, prefer)
        elif r.kind == "album" and r.album:
            entries = [b.by_path[p] for p, _ in r.album[0].items if p in b.by_path]
            r.thumbs = thumbs.pick(entries, ccfg.per_event)
    removed = thumbs.prune()
    reports = copy_reports(ctx, out, others) if ccfg.copy_reports else []
    cb = build_cookbook(ctx, ccfg, out)
    page = Page(b, thumbs, reports, notes, time.time() - t0).render(rows)
    write_text(os.path.join(out, "index.html"), page)
    n_scripts = build_scripts(ctx, out, reports, cb, infos, [o.log_lines for o in others])
    pc.log("cookbook: %d pages from %s%s; scripts: %d" % (
        len(cb.pages), cb.src, "" if cb.found else " (folder not found)", n_scripts))
    kinds = Counter(r.kind for r in rows.values())
    pc.log("catalog: %d entries (%d Photos folders, %d Shared Space, %d video events without a Photos folder, "
           "%d films without an event, %d collections, %d Premiere projects without an event)" % (
               len(rows), kinds["event"], kinds["shared"], kinds["video"], kinds["film"], kinds["album"],
               kinds["project"]))
    for o in others:
        joined = sum(1 for r in rows.values() if o.name in r.others)
        pc.log("%s's folders: %d with an event of yours (one entry), %d entries of their own" % (
            o.name, joined, sum(1 for r in rows.values() if r.owner == o.name)))
    pc.log("thumbnails: %d (%d new, %d removed); reports copied: %d" % (len(thumbs.used), thumbs.new, removed,
                                                                         len(reports)))
    pc.log("for the web server container: user: \"%d:%d\"" % (ctx.pw.pw_uid, ctx.pw.pw_gid))
    pc.log("catalog: %s (took %d s)" % (os.path.join(out, "index.html"), round(time.time() - t0)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Catalog of photos, videos and films by event, with thumbnails")
    ap.add_argument("--user", required=True, help="DSM user name, e.g. alice")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (default: photocleanup.conf)")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("catalog %s --user %s (mediacheck %s, photocleanup %s)" % (VERSION, args.user, mc.VERSION, pc.VERSION))
    try:
        have = tuple(int(x) for x in re.findall(r"\d+", mc.VERSION)[:2])
        if have < NEEDS_MEDIACHECK:
            raise pc.ConfigError("mediacheck.py %s is too old, %d.%d or later is needed" % (
                (mc.VERSION,) + NEEDS_MEDIACHECK))
        cfg = pc.Config(args.config)
        mcfg = mc.MediaConfig(args.config)
        ccfg = CatalogConfig(args.config)
        return run(args, cfg, mcfg, ccfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
