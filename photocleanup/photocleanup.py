#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
photocleanup.py 1.8.4 - tidy up camera imports and phone backups for Synology Photos,
and give scans of old photos the date of their folder.

Two kinds of folders are handled:

  sort_folders (e.g. OneDrive's "Camera imports" / "Kameraimporte", or an old
  OneDrive camera roll such as "SkyDrive camera roll", unpacked into the home
  folder next to Photos; or a folder inside Photos such as PhotoLibrary,
  where Synology Photos keeps uploads: its photos move into dated folders,
  and moves inside Photos keep their albums)
    * A photo that is already in one of your folders is removed here.
    * If this copy is clearly better (more pixels, same shape), it replaces
      the copy in your folder, under the same name and in the same place, so
      albums keep showing it. The old version is kept in the holding folder.
      A Lumia's high-res twin ("WP_..._Pro__highres.jpg") counts as the same
      photo as its 5 MP copy ("WP_..._Pro.jpg").
      Never in a keep_as_is folder (e.g. the phone backup): the larger copy
      goes to holding/<run>/versions/ and the folder stays as it is.
    * The same photo more than once in the folder (e.g. the 5 MP copy next
      to its high-res twin, or a re-saved copy): only the largest is kept.
    * A photo that is not in your folders goes into the folder whose dates
      cover it (e.g. "2011-08 Road Trip - West Coast"), or into a new folder:
      "YYYY-MM-DD Place" for a trip (place from the photo's GPS, looked up on
      OpenStreetMap), "YYYY-MM Hometown" for photos around home. A day that
      only a video event covers (camcorder footage, no Photos folder yet)
      gives the new folder that event's name.
    * A video goes into the Videos folder under the same event name as the
      photos: Videos/<event>/RAW/<YYYY-MM-DD>/, named by its recording date
      and time (20130807_124818.mp4) when its name or the clip says it
      (videos_split = no: next to the photos, as before 1.7).
    * same_moment = holding: a photo taken in the same second with the same
      camera as one in your folder that is neither the same file nor a
      clearly better copy (an edit or crop made on the phone, a re-saved
      copy, a second version from a camera app) goes to
      holding/<run>/versions/; your folder's version stays. (review = list it.)
    * album_copies = move: a photo in a sort folder inside Photos that is in an
      album and has a copy elsewhere moves into a dated folder like a new
      photo (the album keeps it) instead of being listed. (review = list it.)
    * hold: file names (e.g. P[1-9A-C]??????.jpg) left where they are for now.
    * discard: file names (e.g. IMG-*-WA*.* for WhatsApp images) go to the
      holding folder instead of into your folders (not if in an album).
    * When nothing is left, the folder itself goes to the holding folder.

  backup_folders (default: MobileBackup, where the Synology Photos app backs up phones)
    * A photo that is clearly already in one of your folders is removed here:
      the same file, or the same camera and moment with matching names or the
      same camera preview. Nothing else is touched (also not a second version
      of a phone photo, e.g. "20260530_160316(1).jpg" or "..._remastered.jpg").

Nothing is ever deleted. "Removed" means moved to PhotoCleanup/holding/<run>
in the home folder (outside Photos), so Synology Photos no longer shows it:
  holding/<run>/removed/   duplicates and leftover files
  holding/<run>/replaced/  old versions of photos that got a better copy
  holding/<run>/versions/  other versions of photos in your folders (same_moment)
  holding/<run>/emptied/   the sort folder itself, once nothing is left in it
  holding/<run>/datefix/   JPEGs as they were before a date was added
Delete the holding folder yourself once you are happy. Every change goes into
an undo journal (PhotoCleanup/journal-<run>.jsonl).

A photo that is in one of your albums, or in an album someone shared with
you, is never removed (that would take it out of the album); it is listed for
you to check instead.

Run it from DSM's Task Scheduler as root (it works with the user's own rights;
root is only needed to ask Synology Photos which photos are in albums):

  photocleanup.py scan  --user alice          read-only, writes PhotoCleanup/report.html
  photocleanup.py apply --user alice --test   one change of each kind, to check
  photocleanup.py apply --user alice          all changes from the last scan
  photocleanup.py undo  --user alice          reverses the last apply or fixdates
  photocleanup.py discard --user alice [--test]  files in Photos named like discard (not in
                                              keep_as_is or backup folders, not in an album)
                                              to the holding folder (undo reverses it)
  photocleanup.py putback --user alice [--test]  puts backup-folder files back from the
                                              holding folder that aren't clearly in your
                                              folders (undo reverses it)
  photocleanup.py dates --user alice          read-only: photos dated years after their
                                              folder's date (e.g. scans), PhotoCleanup/dates.html
  photocleanup.py fixdates --user alice [--test]  writes the folder's date into those photos
                                              ([dates] section of the settings for exceptions)

A phone backup copy that has the place (GPS) its photo in your folders lacks
stays where it is (1.7.7, 3 Oct 2026: e.g. the Imaging Edge copies of the
camcorder photos; listed as left alone).

1.8.0 (5 Oct 2026, an old phone's backup goes into the event folders; camera
photos and collages only):
  phone_folders (e.g. MobileBackup/Old Phone): an old phone's backup, sorted out
    once like a sort folder, also when it sits inside a backup or keep_as_is
    folder (MobileBackup); the rest of that folder stays as it was.
  phone_sort (default: Camera, Collage): only photos and videos in subfolders
    of these names are sorted. Everything else in the phone's folder
    (screenshots, downloads, app folders) goes to holding/<run>/notcamera/,
    unless it is in an album: then it is sorted like a camera photo.
  A copy in the current phone's backup next to it (inside the same
  MobileBackup) doesn't count as "already there": the old phone's photo
  still goes into its event folder.
  names_from (e.g. bob, in alice's settings): a photo with no folder of
    hers that is taken during the dates of one of his event folders goes into
    a folder of the same name in her Photos, so Album pairs finds the two.
  putback leaves files from phone folders in the holding folder.

1.8.1 (5 Oct 2026):
  phone_skip_names (default Screenshot_*, SmartSelect_*, *_temp.*): screenshots
    and temp files the phone keeps in its camera folder go with the rest to
    notcamera/.
  An edit the phone saved next to its original (20220827_152631_1.jpg) goes
    with the original into its folder (edits stay next to the
    original); the phone's small copy of a camera photo (Imaging Edge PICT_...),
    whose original is filed in the same run, goes to versions/.
  Samsung video sidecars (..._mp4.HDP) count as leftover files.
  A phone photo without any date goes into a folder named after the month
    the phone filed it under (.../2017/03/ -> 2017-03), not "Undated from ...".

1.8.2 (5 Oct 2026): a phone photo whose event folder already holds a file of the
  same name (most likely your edit of it) goes to versions/, so your file stays
  and the folder gets no "... (2).jpg".

Only the Python 3.8 standard library is used (built into DSM 7).
Egbert H. Schroeer. MIT license, see LICENSE.
"""

import argparse
import base64
import calendar
import configparser
import csv
import datetime as dt
import errno
import fcntl
import fnmatch
import glob
import hashlib
import html
import io
import json
import math
import os
import pwd
import re
import shutil
import stat
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import OrderedDict, defaultdict

# Loaded now, while the script can still read everything: later it works with
# the user's rights, and Python loads these only when first needed.
import encodings.idna  # noqa: F401  (host names in the place lookup)
import encodings.latin_1  # noqa: F401

VERSION = "1.8.4"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG = os.path.join(SCRIPT_DIR, "photocleanup.conf")
USER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PLAN_NAME = "plan.json"
CACHE_VERSION = 1
THUMB_NAMES = ("SYNOPHOTO_THUMB_SM.jpg", "SYNOPHOTO_THUMB_S.jpg", "SYNOPHOTO_THUMB_M.jpg")
MAX_THUMB_BYTES = 1024 * 1024

JPEG_EXT = {"jpg", "jpeg", "jpe", "jfif"}
TIFF_EXT = {"tif", "tiff", "dng", "cr2", "nef", "nrw", "arw", "srf", "sr2", "orf", "rw2",
            "pef", "srw", "erf", "3fr", "iiq", "mef", "mos", "kdc", "dcr", "x3f"}
HEIF_EXT = {"heic", "heif", "hif", "avif"}
OTHER_PHOTO_EXT = {"png", "gif", "bmp", "webp", "raf", "cr3"}
PHOTO_EXT = JPEG_EXT | TIFF_EXT | HEIF_EXT | OTHER_PHOTO_EXT
BMFF_VIDEO_EXT = {"mp4", "m4v", "mov", "qt", "3gp", "3g2"}
VIDEO_EXT = BMFF_VIDEO_EXT | {"avi", "mts", "m2ts", "mpg", "mpeg", "wmv", "mkv", "webm", "vob",
                              "mod", "tod", "flv", "asf"}
FAMILY = {"jpeg": "jpg", "jpe": "jpg", "jfif": "jpg", "heif": "heic", "hif": "heic",
          "tiff": "tif", "qt": "mov"}
# Files in a sort folder that are clearly leftovers (sidecars, thumbnails, system files)
JUNK_NAMES = {"thumbs.db", "desktop.ini", ".ds_store", ".picasa.ini", "picasa.ini", "zbthumbnail.info",
              ".nomedia", "sync.ffs_db"}
JUNK_EXT = {"thm", "aae", "xmp", "ini", "db", "tmp", "lnk", "ctg", "info", "dat", "log", "url",
            "mxc3", "tnl"}  # mxc3: Windows Photos cache; tnl: Windows Phone preview
EDITOR_RE = re.compile(r"lightroom|photoshop|camera raw|snapseed|gimp|affinity|luminar|capture one|"
                       r"darktable|pixelmator|dxo|on1 |acdsee|picasa|negative lab|topaz|polarr|vsco|"
                       r"photoscape|paint\.net|photo ?director|photolab", re.I)
DATE_PREFIX_RE = re.compile(r"^((?:18|19|20)\d{2})-(\d{2})(?:-(\d{2}))?(?!\d)")
NAME_DT_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_.]?(\d{2})[-_.]?(\d{2})[ _T-]?(\d{2})[-_.:]?"
                        r"(\d{2})[-_.:]?(\d{2})(?!\d{2})")
NAME_D_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_.]?(\d{2})[-_.]?(\d{2})(?!\d)")
EXIF_DT_RE = re.compile(r"^\s*(\d{4})[:\-.](\d{2})[:\-.](\d{2})[ T](\d{2}):(\d{2}):(\d{2})")
MAC_EPOCH = 2082844800  # seconds from 1904-01-01 to 1970-01-01

DEFAULTS = {
    "general": {
        "sort_folders": "Camera imports\nKameraimporte",
        "backup_folders": "MobileBackup",
        "compare_also": "/volume1/photo\nVideos",
        "work_folder": "PhotoCleanup",
        "new_folder_gap_days": "1",
        "max_event_days": "45",
        "keep_originals": "review",
        "same_moment": "review",
        "place_names": "yes",
        "place_language": "en",
        "max_places": "3",
        "check_albums": "yes",
        "home": "",
        "home_name": "",
        "home_radius_km": "30",
        "home_folders": "month",
        "join_trip_days": "2",
        "scan_titles": "yes",
        "videos_split": "yes",
        "keep_as_is": "",
        "album_copies": "review",
        "hold": "",
        "discard": "",
        "phone_folders": "",
        "phone_sort": "Camera\nCollage",
        "phone_skip_names": "Screenshot_*\nSmartSelect_*\n*_temp.*",
        "names_from": "",
        "report_thumbnails": "1500",
        "date_roots": "Photos\n/volume1/photo",
        "year_only_date": "skip",
        "synowebapi": "/usr/syno/bin/synowebapi",
        "nominatim_url": "https://nominatim.openstreetmap.org/reverse",
    },
}

LOG_LINES = []


class ConfigError(Exception):
    pass


class ApiError(Exception):
    pass


def log(msg):
    line = "%s %s" % (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    LOG_LINES.append(line)
    print(line, flush=True)


def human(n):
    n = float(n or 0)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "bytes" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def split_list(value):
    out = []
    for line in value.replace(",", "\n").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


# --------------------------------------------------------------------------
# Configuration

class Config(object):
    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        cp.read_dict(DEFAULTS)
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    cp.read_file(f)
            except configparser.Error as e:
                raise ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
        elif path != DEFAULT_CONFIG:
            raise ConfigError("config file not found: %s" % path)
        g = cp["general"]
        try:
            self.sort_folders = split_list(g["sort_folders"])
            self.backup_folders = split_list(g["backup_folders"])
            self.compare_also = split_list(g["compare_also"])
            self.work_folder = g["work_folder"].strip()
            self.gap_days = max(0, g.getint("new_folder_gap_days"))
            self.max_event_days = max(1, g.getint("max_event_days"))
            self.keep_originals = g["keep_originals"].strip().lower()
            self.place_names = g.getboolean("place_names")
            self.place_language = g["place_language"].strip() or "en"
            self.max_places = max(1, g.getint("max_places"))
            self.check_albums = g.getboolean("check_albums")
            self.report_thumbnails = max(0, g.getint("report_thumbnails"))
            self.date_roots = split_list(g["date_roots"])
            yo = g["year_only_date"].strip().lower()
            if yo == "skip":
                self.year_only_date = None
            else:
                m = re.match(r"^(\d{2})-(\d{2})$", yo)
                if not m:
                    raise ValueError("year_only_date must be skip or MM-DD, e.g. 07-01")
                dt.date(2000, int(m.group(1)), int(m.group(2)))
                self.year_only_date = (int(m.group(1)), int(m.group(2)))
            self.home_radius = max(1.0, g.getfloat("home_radius_km"))
            self.join_days = max(0, g.getint("join_trip_days"))
            self.scan_titles = g.getboolean("scan_titles")
            self.videos_split = g.getboolean("videos_split")
            self.keep_as_is = split_list(g["keep_as_is"])
            self.hold = split_list(g["hold"])
            self.discard = split_list(g["discard"])
            self.phone_folders = split_list(g["phone_folders"])
            self.phone_sort = {x.lower() for x in split_list(g["phone_sort"])}
            self.phone_skip_names = [x.lower() for x in split_list(g["phone_skip_names"])]
            self.names_from = g["names_from"].strip()
        except ValueError as e:
            raise ConfigError(str(e))
        # where videos from a sort folder go: the [media] settings of mediacheck
        self.videos_folder = (cp.get("media", "videos_folder", fallback="") or "").strip() or "Videos"
        self.raw_folder = (cp.get("media", "raw_folder", fallback="") or "").strip() or "RAW"
        self.home = None
        if g["home"].strip():
            try:
                lat, lon = [float(x) for x in g["home"].split(",")]
            except ValueError:
                raise ConfigError("home must be 'latitude, longitude', e.g. 40.7128, -74.0060")
            self.home = (lat, lon)
        self.home_name = g["home_name"].strip()
        self.home_folders = g["home_folders"].strip().lower()
        if self.home_folders not in ("month", "day"):
            raise ConfigError("home_folders must be 'month' or 'day'")
        if self.keep_originals not in ("review", "add"):
            raise ConfigError("keep_originals must be 'review' or 'add'")
        self.album_copies = g["album_copies"].strip().lower()
        if self.album_copies not in ("review", "move"):
            raise ConfigError("album_copies must be 'review' or 'move'")
        self.same_moment = g["same_moment"].strip().lower()
        if self.same_moment not in ("review", "holding"):
            raise ConfigError("same_moment must be 'review' or 'holding'")
        if not self.work_folder or self.work_folder.startswith("/") or ".." in self.work_folder.split("/"):
            raise ConfigError("work_folder must be a folder name inside the home folder")
        for name in self.phone_folders:
            if not name.startswith("/") and "/" not in name:
                raise ConfigError("phone_folders: %r must be a path inside Photos, e.g. MobileBackup/Old Phone" % name)
        if self.names_from and not USER_RE.match(self.names_from):
            raise ConfigError("names_from must be a DSM user name, e.g. bob")
        self.synowebapi = g["synowebapi"].strip()
        self.nominatim_url = g["nominatim_url"].strip()
        self.date_overrides = {}
        self.used_overrides = set()
        if cp.has_section("dates"):
            for key, value in cp.items("dates"):
                if key not in DEFAULTS["general"]:
                    self.date_overrides[key.strip().strip("/").lower()] = parse_date_spec(value)
        # [into]: a new folder the scan would make = your existing folder it goes into instead
        self.into = {}
        if cp.has_section("into"):
            for key, value in cp.items("into"):
                if key not in DEFAULTS["general"] and value.strip():
                    self.into[" ".join(key.split())] = value.strip()


# --------------------------------------------------------------------------
# Reading dates, camera, size and GPS from photo and video files

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}
INT_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 13: "I"}


class Tiff(object):
    """Minimal TIFF/EXIF reader. get(offset, n) returns bytes relative to the
    TIFF header."""

    def __init__(self, get):
        self.get = get
        head = get(0, 8)
        if len(head) < 8 or head[:2] not in (b"II", b"MM"):
            raise ValueError("no TIFF header")
        self.e = "<" if head[:2] == b"II" else ">"
        self.ifd0 = struct.unpack(self.e + "I", head[4:8])[0]

    def ifd(self, off):
        if not off:
            return {}, 0
        raw = self.get(off, 2)
        if len(raw) < 2:
            return {}, 0
        n = struct.unpack(self.e + "H", raw)[0]
        if n == 0 or n > 1000:
            return {}, 0
        data = self.get(off + 2, 12 * n + 4)
        entries = {}
        for i in range(n):
            ent = data[12 * i:12 * i + 12]
            if len(ent) < 12:
                break
            tag, typ, cnt = struct.unpack(self.e + "HHI", ent[:8])
            entries[tag] = (typ, cnt, ent[8:12])
        nxt = 0
        if len(data) >= 12 * n + 4:
            nxt = struct.unpack(self.e + "I", data[12 * n:12 * n + 4])[0]
        return entries, nxt

    def raw(self, entry, limit=65536):
        typ, cnt, raw4 = entry
        size = TYPE_SIZES.get(typ, 1) * cnt
        if size <= 4:
            return raw4[:size]
        if size > limit:
            return b""
        return self.get(struct.unpack(self.e + "I", raw4)[0], size)

    def ints(self, entry):
        fmt = INT_FMT.get(entry[0])
        if not fmt:
            return []
        data = self.raw(entry)
        size = struct.calcsize(fmt)
        n = len(data) // size
        return list(struct.unpack(self.e + fmt * n, data[:n * size]))

    def text(self, entry):
        if entry[0] not in (1, 2, 7):
            return ""
        return self.raw(entry).split(b"\0", 1)[0].decode("utf-8", "replace").strip()

    def rationals(self, entry):
        if entry[0] not in (5, 10):
            return []
        fmt = "I" if entry[0] == 5 else "i"
        data = self.raw(entry)
        out = []
        for i in range(len(data) // 8):
            a, b = struct.unpack(self.e + fmt + fmt, data[8 * i:8 * i + 8])
            out.append(a / float(b) if b else 0.0)
        return out


def exif_datetime(text):
    m = EXIF_DT_RE.match(text or "")
    if not m:
        return None
    try:
        d = dt.datetime(*[int(x) for x in m.groups()])
    except ValueError:
        return None
    if d.year < 1900:
        return None
    return d.strftime("%Y-%m-%d %H:%M:%S")


def gps_value(t, g, val_tag, ref_tag):
    if val_tag not in g:
        return None
    parts = t.rationals(g[val_tag])
    if not parts:
        return None
    v = parts[0] + (parts[1] / 60.0 if len(parts) > 1 else 0) + (parts[2] / 3600.0 if len(parts) > 2 else 0)
    ref = t.text(g[ref_tag]).upper() if ref_tag in g else ""
    if ref in ("S", "W"):
        v = -v
    return v


def parse_tiff_meta(t, meta, dims_from_ifds=False):
    ifd0, nxt = t.ifd(t.ifd0)

    def txt(d, tag):
        return t.text(d[tag]) if tag in d else ""

    make, model = txt(ifd0, 0x10F), txt(ifd0, 0x110)
    if model:
        if make and not model.lower().startswith(make.split()[0].lower()):
            model = make + " " + model
        meta["model"] = " ".join(model.lower().split())
    sw = txt(ifd0, 0x131)
    if sw:
        meta["sw"] = sw[:80]
    if 0x112 in ifd0:
        o = t.ints(ifd0[0x112])
        if o and 1 <= o[0] <= 8:
            meta["o"] = o[0]
    mod = exif_datetime(txt(ifd0, 0x132))
    if mod:
        meta["dtmod"] = mod
    dims = []
    if dims_from_ifds:
        for d in [ifd0] + [t.ifd(off)[0] for off in (t.ints(ifd0[0x14A])[:4] if 0x14A in ifd0 else [])]:
            w = t.ints(d[0x100]) if 0x100 in d else []
            h = t.ints(d[0x101]) if 0x101 in d else []
            if w and h:
                dims.append((w[0], h[0]))
    if 0x8769 in ifd0:
        offs = t.ints(ifd0[0x8769])
        exif = t.ifd(offs[0])[0] if offs else {}
        dto = exif_datetime(txt(exif, 0x9003))
        dtd = exif_datetime(txt(exif, 0x9004))
        if dto:
            meta["dto"] = dto
        elif dtd:
            meta["dto"] = dtd
        sub = re.sub(r"\D", "", txt(exif, 0x9291))
        if sub:
            meta["subsec"] = sub[:3].ljust(3, "0")
        uid = txt(exif, 0xA420)
        if uid:
            meta["uid"] = uid[:64]
        pw = t.ints(exif[0xA002]) if 0xA002 in exif else []
        ph = t.ints(exif[0xA003]) if 0xA003 in exif else []
        if pw and ph and pw[0] and ph[0]:
            dims.append((pw[0], ph[0]))
            meta["exif_dims"] = (pw[0], ph[0])
    if 0x8825 in ifd0:
        offs = t.ints(ifd0[0x8825])
        g = t.ifd(offs[0])[0] if offs else {}
        lat, lon = gps_value(t, g, 2, 1), gps_value(t, g, 4, 3)
        if lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180 \
                and not (abs(lat) < 1e-6 and abs(lon) < 1e-6):
            meta["lat"], meta["lon"] = round(lat, 5), round(lon, 5)
    if nxt:
        ifd1 = t.ifd(nxt)[0]
        if 0x201 in ifd1 and 0x202 in ifd1:
            off, ln = t.ints(ifd1[0x201]), t.ints(ifd1[0x202])
            if off and ln and 0 < ln[0] <= 256 * 1024:
                thumb = t.get(off[0], ln[0])
                if len(thumb) == ln[0]:
                    meta["th"] = hashlib.sha1(thumb).hexdigest()[:16]
    if dims_from_ifds and dims:
        meta["w"], meta["h"] = max(dims, key=lambda d: d[0] * d[1])


def tiff_from_bytes(data):
    return Tiff(lambda o, n: data[o:o + n])


def parse_jpeg(f, meta, base=0):
    f.seek(base)
    if f.read(2) != b"\xff\xd8":
        return
    for _ in range(10000):
        b = f.read(1)
        if not b:
            return
        if b != b"\xff":
            continue
        m = f.read(1)
        while m == b"\xff":
            m = f.read(1)
        if not m:
            return
        m = m[0]
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            continue
        if m in (0xD9, 0xDA):
            return
        ln = f.read(2)
        if len(ln) < 2:
            return
        size = struct.unpack(">H", ln)[0] - 2
        if size < 0:
            return
        if m == 0xE1 and "exif_done" not in meta:
            seg = f.read(size)
            if seg[:6] == b"Exif\0\0":
                meta["exif_done"] = True
                try:
                    parse_tiff_meta(tiff_from_bytes(seg[6:]), meta)
                except (ValueError, struct.error, IndexError):
                    pass
            continue
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            seg = f.read(min(size, 16))
            if len(seg) >= 5:
                h, w = struct.unpack(">HH", seg[1:5])
                if w and h:
                    meta["w"], meta["h"] = w, h
            return
        f.seek(size, 1)


def parse_tiff_file(f, meta):
    def get(o, n):
        f.seek(o)
        return f.read(n)
    parse_tiff_meta(Tiff(get), meta, dims_from_ifds=True)


def parse_raf(f, meta):
    head = f.read(100)
    if not head.startswith(b"FUJIFILMCCD-RAW"):
        return
    off = struct.unpack(">I", head[84:88])[0]
    parse_jpeg(f, meta, base=off)


def boxes(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        size, typ = struct.unpack(">I4s", hdr)
        hlen = 8
        if size == 1:
            ext = f.read(8)
            if len(ext) < 8:
                return
            size = struct.unpack(">Q", ext)[0]
            hlen = 16
        elif size == 0:
            size = end - pos
        if size < hlen or pos + size > end + 8:
            return
        yield typ, pos + hlen, min(pos + size, end)
        pos += size


def parse_heif(f, end, meta):
    for typ, s, e in boxes(f, 0, end):
        if typ == b"meta":
            parse_heif_meta(f, s + 4, e, meta)
            return


def parse_heif_meta(f, start, end, meta):
    exif_ids, locs, sizes = set(), {}, []
    for typ, s, e in boxes(f, start, end):
        if typ == b"iinf":
            f.seek(s)
            ver = f.read(4)[0]
            p = s + 4 + (2 if ver == 0 else 4)
            for t2, s2, e2 in boxes(f, p, e):
                if t2 != b"infe":
                    continue
                f.seek(s2)
                d = f.read(min(e2 - s2, 32))
                if d[:1] == b"\x02" and len(d) >= 12:
                    iid, itype = struct.unpack(">H", d[4:6])[0], d[8:12]
                elif d[:1] == b"\x03" and len(d) >= 14:
                    iid, itype = struct.unpack(">I", d[4:8])[0], d[10:14]
                else:
                    continue
                if itype == b"Exif":
                    exif_ids.add(iid)
        elif typ == b"iloc":
            f.seek(s)
            locs = parse_iloc(f.read(min(e - s, 1 << 20)))
        elif typ == b"iprp":
            for t2, s2, e2 in boxes(f, s, e):
                if t2 != b"ipco":
                    continue
                for t3, s3, e3 in boxes(f, s2, e2):
                    if t3 == b"ispe":
                        f.seek(s3)
                        d = f.read(12)
                        if len(d) == 12:
                            sizes.append(struct.unpack(">II", d[4:12]))
    if sizes:
        meta["w"], meta["h"] = max(sizes, key=lambda x: x[0] * x[1])
    for iid in sorted(exif_ids):
        method, extents = locs.get(iid, (None, []))
        if method != 0 or not extents:
            continue
        data = b""
        for off, ln in extents:
            f.seek(off)
            data += f.read(min(ln, 1 << 20))
        if len(data) < 8:
            continue
        skip = struct.unpack(">I", data[:4])[0]
        tiff = data[4 + skip:]
        if tiff[:2] not in (b"II", b"MM"):
            k = data.find(b"Exif\0\0")
            tiff = data[k + 6:] if k >= 0 else b""
        if tiff[:2] in (b"II", b"MM"):
            parse_tiff_meta(tiff_from_bytes(tiff), meta)
            break


def parse_iloc(d):
    locs = {}
    ver = d[0]
    p = 4
    offset_size, length_size = d[p] >> 4, d[p] & 15
    base_size = d[p + 1] >> 4
    index_size = (d[p + 1] & 15) if ver in (1, 2) else 0
    p += 2

    def rd(n):
        nonlocal p
        v = int.from_bytes(d[p:p + n], "big") if n else 0
        p += n
        return v

    count = rd(2 if ver < 2 else 4)
    for _ in range(count):
        iid = rd(2 if ver < 2 else 4)
        method = (rd(2) & 15) if ver in (1, 2) else 0
        rd(2)  # data_reference_index
        base = rd(base_size)
        extents = []
        for _ in range(rd(2)):
            if index_size:
                rd(index_size)
            off = rd(offset_size)
            extents.append((base + off, rd(length_size)))
        locs[iid] = (method, extents)
        if p > len(d):
            break
    return locs


def parse_png(f, meta):
    if f.read(8) != b"\x89PNG\r\n\x1a\n":
        return
    for _ in range(10000):
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        ln, typ = struct.unpack(">I4s", hdr)
        if typ == b"IHDR":
            d = f.read(ln)
            meta["w"], meta["h"] = struct.unpack(">II", d[:8])
            f.seek(4, 1)
        elif typ == b"eXIf":
            d = f.read(ln)
            if d[:6] == b"Exif\0\0":
                d = d[6:]
            try:
                parse_tiff_meta(tiff_from_bytes(d), meta)
            except (ValueError, struct.error, IndexError):
                pass
            f.seek(4, 1)
        elif typ == b"IEND":
            return
        else:
            f.seek(ln + 4, 1)


def parse_riff(f, end, meta):
    head = f.read(12)
    if len(head) < 12 or head[:4] != b"RIFF":
        return
    form = head[8:12]
    if form == b"WEBP":
        pos = 12
        while pos + 8 <= end:
            f.seek(pos)
            cid, ln = struct.unpack("<4sI", f.read(8))
            if cid == b"VP8X":
                d = f.read(10)
                meta["w"] = int.from_bytes(d[4:7], "little") + 1
                meta["h"] = int.from_bytes(d[7:10], "little") + 1
            elif cid == b"VP8 " and "w" not in meta:
                d = f.read(10)
                meta["w"] = struct.unpack("<H", d[6:8])[0] & 0x3FFF
                meta["h"] = struct.unpack("<H", d[8:10])[0] & 0x3FFF
            elif cid == b"VP8L" and "w" not in meta:
                b = int.from_bytes(f.read(5)[1:5], "little")
                meta["w"], meta["h"] = (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1
            elif cid == b"EXIF":
                d = f.read(min(ln, 1 << 20))
                if d[:6] == b"Exif\0\0":
                    d = d[6:]
                try:
                    parse_tiff_meta(tiff_from_bytes(d), meta)
                except (ValueError, struct.error, IndexError):
                    pass
            pos += 8 + ln + (ln & 1)
    elif form == b"AVI ":
        riff_chunks(f, 12, end, meta, 0)


def riff_chunks(f, start, end, meta, depth):
    pos = start
    for _ in range(2000):
        if pos + 8 > end:
            return
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        cid, ln = struct.unpack("<4sI", hdr)
        if cid == b"LIST":
            kind = f.read(4)
            if kind in (b"hdrl", b"INFO") and depth < 3:
                riff_chunks(f, pos + 12, min(pos + 8 + ln, end), meta, depth + 1)
        elif cid == b"avih":
            d = f.read(min(ln, 56))
            if len(d) >= 40:
                w, h = struct.unpack("<II", d[32:40])
                if w and h:
                    meta["w"], meta["h"] = w, h
        elif cid in (b"IDIT", b"ICRD") and "vdate" not in meta:
            text = f.read(min(ln, 64)).split(b"\0", 1)[0].decode("latin-1", "replace").strip()
            d = loose_datetime(text)
            if d:
                meta["vdate"] = d
        pos += 8 + ln + (ln & 1)


def loose_datetime(text):
    d = exif_datetime(text)
    if d:
        return d
    for fmt in ("%a %b %d %H:%M:%S %Y", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(" ".join(text.split()), fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return None


ISO6709_RE = re.compile(r"([+-]\d{1,2}(?:\.\d+)?)([+-]\d{1,3}(?:\.\d+)?)")


def parse_bmff_video(f, end, meta):
    for typ, s, e in boxes(f, 0, end):
        if typ == b"moov":
            parse_moov(f, s, e, meta)
            return


def parse_moov(f, start, end, meta):
    dims = []
    for typ, s, e in boxes(f, start, end):
        if typ == b"mvhd":
            f.seek(s)
            d = f.read(32)
            if d[0] == 1:
                created, _, scale, dur = struct.unpack(">QQIQ", d[4:32])
            else:
                created, _, scale, dur = struct.unpack(">IIII", d[4:20])
            if scale:
                meta["du"] = round(dur / float(scale), 2)
            if created > MAC_EPOCH:
                meta["vt"] = created
        elif typ == b"trak":
            for t2, s2, e2 in boxes(f, s, e):
                if t2 == b"tkhd":
                    f.seek(s2)
                    d = f.read(96)
                    at = 88 if d[:1] == b"\x01" else 76
                    if len(d) >= at + 8:
                        w, h = struct.unpack(">II", d[at:at + 8])
                        w, h = w >> 16, h >> 16
                        if w and h:
                            dims.append((w, h))
        elif typ == b"udta":
            for t2, s2, e2 in boxes(f, s, e):
                if t2 == b"\xa9xyz":
                    f.seek(s2)
                    set_iso6709(meta, f.read(min(e2 - s2, 64))[4:].decode("latin-1", "replace"))
                    meta["phone"] = True
                elif t2 == b"meta":
                    parse_qt_meta(f, s2, e2, meta, full=True)
        elif typ == b"meta":
            parse_qt_meta(f, s, e, meta, full=False)
    if dims:
        meta["w"], meta["h"] = max(dims, key=lambda x: x[0] * x[1])


def set_iso6709(meta, text):
    m = ISO6709_RE.search(text or "")
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == 0 and lon == 0):
            meta["lat"], meta["lon"] = round(lat, 5), round(lon, 5)


def parse_qt_meta(f, start, end, meta, full):
    """Apple QuickTime metadata (keys + ilst): creation date and location."""
    f.seek(start)
    peek = f.read(8)
    if peek[4:8] != b"hdlr" and peek[4:8] != b"keys":
        start += 4  # an ISO 'meta' full box has version/flags first
    keys = {}
    for typ, s, e in boxes(f, start, end):
        if typ == b"keys":
            f.seek(s)
            d = f.read(min(e - s, 1 << 16))
            count = struct.unpack(">I", d[4:8])[0]
            p = 8
            for i in range(1, count + 1):
                if p + 8 > len(d):
                    break
                size = struct.unpack(">I", d[p:p + 4])[0]
                keys[i] = d[p + 8:p + size].decode("utf-8", "replace")
                p += max(size, 8)
        elif typ == b"ilst":
            for t2, s2, e2 in boxes(f, s, e):
                name = keys.get(struct.unpack(">I", t2)[0], "")
                if name not in ("com.apple.quicktime.creationdate",
                                "com.apple.quicktime.location.ISO6709"):
                    continue
                for t3, s3, e3 in boxes(f, s2, e2):
                    if t3 == b"data":
                        f.seek(s3 + 8)
                        value = f.read(min(e3 - s3 - 8, 128)).decode("utf-8", "replace")
                        meta["phone"] = True
                        if name.endswith("creationdate"):
                            d = exif_datetime(value)
                            if d:
                                meta["vdate"] = d
                        else:
                            set_iso6709(meta, value)


def name_datetime(filename):
    """(datetime string, precise) from a file name like IMG_20110815_143022."""
    stem = os.path.splitext(filename)[0]
    m = NAME_DT_RE.search(stem)
    if m:
        try:
            d = dt.datetime(*[int(x) for x in m.groups()])
            if filename.upper().startswith("PXL_"):  # Pixel file names are in UTC
                d = dt.datetime.fromtimestamp(calendar.timegm(d.timetuple()))
            if 1900 <= d.year <= dt.date.today().year + 1:
                return d.strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, OverflowError, OSError):
            pass
    m = NAME_D_RE.search(stem)
    if m:
        try:
            d = dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, 0, 0)
            if 1900 <= d.year <= dt.date.today().year + 1:
                return d.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return None


def kind_of(ext):
    if ext in PHOTO_EXT:
        return "photo"
    if ext in VIDEO_EXT:
        return "video"
    return None


def read_file_meta(path, ext, size):
    meta = {}
    with open(path, "rb") as f:
        if ext in JPEG_EXT:
            parse_jpeg(f, meta)
        elif ext in TIFF_EXT:
            parse_tiff_file(f, meta)
        elif ext in HEIF_EXT or ext == "cr3":
            if ext != "cr3":
                parse_heif(f, size, meta)
        elif ext == "png":
            parse_png(f, meta)
        elif ext == "raf":
            parse_raf(f, meta)
        elif ext == "gif":
            d = f.read(10)
            if d[:4] == b"GIF8":
                meta["w"], meta["h"] = struct.unpack("<HH", d[6:10])
        elif ext == "bmp":
            d = f.read(26)
            if d[:2] == b"BM" and len(d) >= 26:
                w, h = struct.unpack("<ii", d[18:26])
                meta["w"], meta["h"] = abs(w), abs(h)
        elif ext in ("webp", "avi"):
            parse_riff(f, size, meta)
        elif ext in BMFF_VIDEO_EXT:
            parse_bmff_video(f, size, meta)
    return meta


def scan_file(path, st):
    """Record for one file: size, mtime, kind, date (+ where it came from),
    camera, pixels, GPS, EXIF thumbnail hash."""
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1][1:].lower()
    kind = kind_of(ext)
    rec = {"s": st.st_size, "m": int(st.st_mtime), "k": kind}
    if kind is None:
        return rec
    meta = {}
    try:
        meta = read_file_meta(path, ext, st.st_size)
    except Exception as e:  # a damaged file must not stop the scan
        rec["err"] = str(e)[:80] or e.__class__.__name__
    for key in ("model", "sw", "subsec", "uid", "th", "w", "h", "o", "lat", "lon", "du", "vt"):
        if meta.get(key) not in (None, ""):
            rec[key] = meta[key]
    if meta.get("dto"):
        rec["d"], rec["ds"] = meta["dto"], "exif"
    elif meta.get("vdate"):
        rec["d"], rec["ds"] = meta["vdate"], "meta"
    elif meta.get("dtmod"):
        rec["d"], rec["ds"] = meta["dtmod"], "exifmod"
    else:
        from_name = name_datetime(name)
        if from_name:
            rec["d"], rec["ds"] = from_name, "name"
        elif meta.get("vt"):
            ts = meta["vt"] - MAC_EPOCH
            # phones write UTC; cameras usually write their own clock time
            d = dt.datetime.fromtimestamp(ts) if meta.get("phone") else dt.datetime.utcfromtimestamp(ts)
            rec["d"], rec["ds"] = d.strftime("%Y-%m-%d %H:%M:%S"), "meta"
        else:
            rec["d"] = dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            rec["ds"] = "file"
    return rec


def file_sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# Scan cache (so a second scan only reads new or changed files)

class Cache(object):
    def __init__(self, path):
        self.path = path
        self.old = {}
        self.data = {}
        self.parsed = 0
        self.errors = 0
        try:
            with open(path, encoding="utf-8") as f:
                blob = json.load(f)
            if blob.get("version") == CACHE_VERSION:
                self.old = blob.get("files") or {}
        except (OSError, ValueError):
            pass

    def lookup(self, path, st):
        rec = self.old.get(path)
        if not (rec and rec.get("s") == st.st_size and rec.get("m") == int(st.st_mtime)):
            rec = scan_file(path, st)
            self.parsed += 1
            if rec.get("err"):
                self.errors += 1
            if self.parsed % 5000 == 0:
                log("  read %d files so far" % self.parsed)
        self.data[path] = rec
        return rec

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": CACHE_VERSION, "files": self.data}, f, separators=(",", ":"))
        os.replace(tmp, self.path)


# --------------------------------------------------------------------------
# Synology Photos (only to find out which photos are in albums)

def extract_json_objects(text):
    dec = json.JSONDecoder()
    out, i = [], 0
    while True:
        j = text.find("{", i)
        if j < 0:
            return out
        try:
            obj, end = dec.raw_decode(text, j)
        except ValueError:
            i = j + 1
            continue
        out.append(obj)
        i = end


class PhotosApi(object):
    def __init__(self, binary, user):
        self.binary = binary
        self.user = user
        self.calls = 0

    def call(self, api, method, version, **params):
        args = [self.binary, "--exec", "api=" + api, "method=" + method,
                "version=%d" % version, "runner=" + self.user]
        for key, value in params.items():
            args.append("%s=%s" % (key, json.dumps(value)))
        self.calls += 1
        try:
            proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        except FileNotFoundError:
            raise ApiError("synowebapi not found at %s" % self.binary)
        except PermissionError:
            raise ApiError("synowebapi can't be started (the script must run as root)")
        except subprocess.TimeoutExpired:
            raise ApiError("%s %s timed out" % (api, method))
        replies = [o for o in extract_json_objects(proc.stdout.decode("utf-8", "replace"))
                   if isinstance(o, dict) and "success" in o]
        for reply in replies:
            if reply.get("success") is True:
                return reply.get("data") or {}
        code = (replies[0].get("error") or {}).get("code") if replies else None
        detail = "error %s" % code if code is not None else "no JSON reply"
        if os.geteuid() != 0:
            detail += " (the script must run as root)"
        raise ApiError("%s %s failed: %s" % (api, method, detail))

    def pages(self, api, method, version, limit, **params):
        out, offset = [], 0
        for _ in range(2000):
            data = self.call(api, method, version, offset=offset, limit=limit, **params)
            batch = data.get("list") or []
            out.extend(batch)
            if len(batch) < limit:
                return out
            offset += limit
        raise ApiError("%s %s: too many pages" % (api, method))


def load_albums(cfg, user, photos_root):
    """{path: [album names]} for the user's photos in albums: the user's own
    albums, and albums other users shared with the user (e.g. her photos in
    an album he shared with her)."""
    api = PhotosApi(cfg.synowebapi, user)
    albums, err = None, None
    for version in (2, 1):
        try:
            albums = api.pages("SYNO.Foto.Browse.Album", "list", version, 100)
            break
        except ApiError as e:
            err = e
    if albums is None:
        raise err
    try:
        me = api.call("SYNO.Foto.UserInfo", "me", 1).get("id")
    except ApiError:
        me = None
    # someone else's album is read through its share code (its album id gives error 609)
    shared = [a for a in api.pages("SYNO.Foto.Sharing.Misc", "list_shared_with_me_album", 1, 100)
              if a.get("passphrase")]
    if shared and me is None:
        raise ApiError("SYNO.Foto.UserInfo me failed: your photos in shared albums can't be told apart")
    todo = []
    for album in albums:
        owner = album.get("owner_user_id")
        if me is not None and owner is not None and owner != me:
            continue  # another user's album: read below if it is shared with this user
        todo.append((album, {"album_id": album.get("id")}, ""))
    for album in shared:
        todo.append((album, {"passphrase": album["passphrase"]}, " (shared with you)"))
    folders, result, counted, seen = {}, {}, 0, set()
    for album, key, note in todo:
        if str(album.get("type") or "normal").lower() == "condition":
            continue  # smart albums follow rules; nothing is lost when a copy goes
        if album.get("id") in seen:
            continue
        seen.add(album.get("id"))
        counted += 1
        name = str(album.get("name") or "album %s" % album.get("id")) + note
        items = api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, **key)
        for it in items:
            owner = it.get("owner_user_id")
            if me is not None and owner is not None and owner != me:
                continue  # another user's or a Shared Space photo: never removed by this script
            fid, fn = it.get("folder_id"), it.get("filename")
            if fid is None or not fn:
                continue
            if fid not in folders:
                data = api.call("SYNO.Foto.Browse.Folder", "get", 1, id=fid)
                folders[fid] = (data.get("folder") or {}).get("name") or "/"
            path = os.path.normpath(os.path.join(photos_root, folders[fid].lstrip("/"), fn))
            names = result.setdefault(path, [])
            if name not in names:
                names.append(name)
    return result, counted, api.calls


# --------------------------------------------------------------------------
# Place names (OpenStreetMap Nominatim, max. 1 request per second, cached)

class Places(object):
    UA = "photocleanup/%s (personal photo sorter on a Synology NAS)" % VERSION

    def __init__(self, cfg, path):
        self.cfg = cfg
        self.path = path
        self.enabled = cfg.place_names
        self.failed = None
        self.lookups = 0
        self.last = 0.0
        self.data = {}
        try:
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            pass

    def name(self, lat, lon):
        key = "%.2f,%.2f,%s" % (lat, lon, self.cfg.place_language)
        if key in self.data:
            return self.data[key]
        if not self.enabled or self.failed:
            return ""
        wait = 1.1 - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        query = urllib.parse.urlencode({"format": "jsonv2", "lat": "%.4f" % lat, "lon": "%.4f" % lon,
                                        "zoom": 10, "addressdetails": 1,
                                        "accept-language": self.cfg.place_language})
        req = urllib.request.Request(self.cfg.nominatim_url + "?" + query, headers={"User-Agent": self.UA})
        self.last = time.time()
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            self.failed = str(e)[:120] or e.__class__.__name__
            log("place names unavailable (%s); new folders get the date only" % self.failed)
            return ""
        self.lookups += 1
        if self.lookups % 50 == 0:
            log("  looked up %d places" % self.lookups)
        addr = data.get("address") or {}
        name = ""
        for k in ("city", "town", "village", "municipality", "hamlet", "suburb"):
            if addr.get(k):
                name = addr[k]
                break
        if not name:
            name = data.get("name") or addr.get("county") or addr.get("state") or addr.get("country") or ""
        self.data[key] = name
        return name

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=0)
        os.replace(tmp, self.path)


# --------------------------------------------------------------------------
# The library of photos already in your folders

def ext_family(path):
    ext = os.path.splitext(path)[1][1:].lower()
    return FAMILY.get(ext, ext)


def day_of(rec):
    d = rec.get("d")
    try:
        return dt.date(int(d[0:4]), int(d[5:7]), int(d[8:10])) if d else None
    except ValueError:
        return None


def shot_key(rec):
    if rec.get("k") == "photo" and rec.get("ds") == "exif":
        return ("p", rec["d"])
    if rec.get("k") == "video" and rec.get("vt") and rec.get("du"):
        return ("v", rec["vt"], int(round(rec["du"] * 10)))
    return None


def orientation(entry):
    """EXIF orientation (1-8); read on demand for files scanned by v1.0."""
    rec = entry.rec
    if "o" not in rec:
        ext = os.path.splitext(entry.file)[1][1:].lower()
        try:
            rec["o"] = read_file_meta(entry.file, ext, rec["s"]).get("o", 1)
        except Exception:
            rec["o"] = 1
    return rec["o"]


def upright(entry):
    """'portrait', 'landscape' or 'square' as the photo is shown."""
    w, h = entry.rec.get("w") or 0, entry.rec.get("h") or 0
    if orientation(entry) in (5, 6, 7, 8):
        w, h = h, w
    if not w or not h or abs(w - h) <= 0.03 * max(w, h):
        return "square"
    return "landscape" if w > h else "portrait"


def distance_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + \
        math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(min(1.0, a)))


def side_of(rec, cfg):
    """'home' or 'away' from the photo's GPS, None without GPS or home."""
    if cfg.home is None or "lat" not in rec:
        return None
    d = distance_km(cfg.home[0], cfg.home[1], rec["lat"], rec["lon"])
    return "home" if d <= cfg.home_radius else "away"


NAME_SUFFIX_RE = re.compile(r"(\s*\(\d+\)|-[A-Za-z][A-Za-z0-9]*-\d+)+$")
SPACE_NUM_RE = re.compile(r" \d{1,2}$")  # "WP_20160305_17_53_14_Pro 1": a copy, if the rest has a full date
HIGHRES_RE = re.compile(r"_{1,2}highres$", re.I)
DONE_VIDEO_RE = re.compile(r"^(?:19|20)\d{6}_\d{6}(?:_.+)?$")
DAY_DIR_RE = re.compile(r"^(?:day\s*\d+\s*[-–_]\s*)?((?:19|20)\d{2})-(\d{2})-(\d{2})$", re.I)
EVENT_YEAR_RE = re.compile(r"^((?:19|20)\d{2})(?:-(\d{2}))?(?!\d)")


def base_name(path):
    """File name without extension and without copy suffixes such as ' (2)'
    or OneDrive's '-COMPUTERNAME-3' or ' 1' after a camera name. A Lumia's high-res twin
    ('WP_20131012_14_30_00_Pro__highres') gets the name of its 5 MP copy."""
    stem = os.path.splitext(os.path.basename(path))[0]
    while True:  # copies of copies: "WP_..._Pro (2) 1"
        new = HIGHRES_RE.sub("", NAME_SUFFIX_RE.sub("", stem))
        if SPACE_NUM_RE.search(new) and NAME_D_RE.search(SPACE_NUM_RE.sub("", new)):
            # a camera name with " 1" or " 2" added (a copy saved next to the photo);
            # "Lake Garda 1994 10" (a numbered scan) has no full date and stays as it is
            new = SPACE_NUM_RE.sub("", new)
        if new == stem:
            return stem.lower()
        stem = new


def norm_name(name):
    return " ".join(name.lower().split())


def top_dirs(root):
    """{normalized name: path} of the folders directly in root."""
    out = {}
    try:
        for n in sorted(os.listdir(root)):
            p = os.path.join(root, n)
            if not skip_dir(n) and os.path.isdir(p) and not os.path.islink(p):
                out.setdefault(norm_name(n), p)
    except OSError:
        pass
    return out


def name_time(filename):
    """Date and time in a file name (WP_20130807_12_48_18_Pro.mp4,
    VID_20150101_123456.mp4), as a datetime; None without a time of day."""
    stem = os.path.splitext(filename)[0]
    m = NAME_DT_RE.search(stem)
    if not m:
        return None
    try:
        d = dt.datetime(*[int(x) for x in m.groups()])
        if filename.upper().startswith("PXL_"):  # Pixel file names are in UTC
            d = dt.datetime.fromtimestamp(calendar.timegm(d.timetuple()))
    except (ValueError, OverflowError, OSError):
        return None
    return d if 1990 <= d.year <= dt.date.today().year + 1 else None


def video_time(entry):
    """Local recording time of a video, only from sources that give it: the
    file name, or Apple's creation date inside. None if the clip has only its
    header time (time zone unknown), as in videotidy."""
    t = name_time(os.path.basename(entry.file))
    if t:
        return t
    ext = os.path.splitext(entry.file)[1][1:].lower()
    if ext in BMFF_VIDEO_EXT:
        try:
            v = read_file_meta(entry.file, ext, entry.rec["s"]).get("vdate")
            if v:
                return dt.datetime.strptime(v[:19], "%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    return None


TITLE_YEAR_RE = re.compile(r"^(?P<title>.*?[^\W\d_].*?)[\s_-]+(?P<year>(?:18|19|20)\d{2})"
                           r"(?:[\s_-]+\(?\d{1,4}\)?)?$")
YEAR_TITLE_RE = re.compile(r"^(?P<year>(?:18|19|20)\d{2})[\s_-]+(?:-\s*)?(?P<title>.*?[^\W\d_].*?)"
                           r"(?:[\s_-]+\(?\d{1,4}\)?)?$")
CAMERA_PREFIX_RE = re.compile(r"^(img|dsc|dscn|dscf|_dsc|pict|pic|wp|mvi|mov|vid|pxl|sam|cimg|imag|"
                              r"p|photo|image|scan|scans|bild|foto|dcim|screenshot|clip|video)$", re.I)


PC_PREFIX_RE = re.compile(r"^(?:[A-Z0-9][A-Z0-9_-]{5,14} - )+")  # OneDrive: "LAPTOP3 - ..."


def name_title(path):
    """(title, year) from a name like 'Lake Garda 1994 10.jpg' or
    '1982 Wedding 3.jpg'; None for camera names like IMG_1994.JPG."""
    stem = PC_PREFIX_RE.sub("", os.path.splitext(os.path.basename(path))[0].strip())
    if NAME_D_RE.search(stem):
        return None  # a full date in the name, e.g. "2018_10_02 07_41 Office Lens"
    m = TITLE_YEAR_RE.match(stem) or YEAR_TITLE_RE.match(stem)
    if not m:
        return None
    title = " ".join(m.group("title").replace("_", " ").split()).strip(" -")
    year = int(m.group("year"))
    if not title or title[0].isdigit() or CAMERA_PREFIX_RE.match(title) or year > dt.date.today().year:
        return None
    return title, year


def title_key(title, year):
    return (" ".join(re.sub(r"[\W_]+", " ", title.lower()).split()), year)


def pixels(rec):
    return (rec.get("w") or 0) * (rec.get("h") or 0)


def aspect(rec):
    w, h = rec.get("w") or 0, rec.get("h") or 0
    return max(w, h) / float(min(w, h)) if w and h else 0


class Entry(object):
    """A file: where it is now (file), where it will be (where), its record."""
    __slots__ = ("file", "rec", "personal", "action")

    def __init__(self, file, rec, personal=True, action=None):
        self.file = file
        self.rec = rec
        self.personal = personal
        self.action = action

    def where(self):
        return self.action.final_path() if self.action is not None else self.file

    def sha1(self):
        if "sh" not in self.rec:
            try:
                self.rec["sh"] = file_sha1(self.file)
            except OSError:
                self.rec["sh"] = ""
        return self.rec["sh"]


class KeeperRef(Entry):
    """The copy kept among identical files in the same folder; points to
    wherever that copy ends up."""
    __slots__ = ("planner",)

    def __init__(self, keeper, planner):
        Entry.__init__(self, keeper.file, keeper.rec)
        self.planner = planner

    def where(self):
        a = self.planner.by_file.get(self.file)
        if a is None:
            return self.file
        if a.kind in ("add", "new", "undated", "video"):
            return a.final_path()
        if a.kind in ("remove", "upgrade", "version") and a.match is not None:
            return a.match.where()
        return self.file


def is_edit(entry):
    parts = [p.lower() for p in entry.where().split("/")]
    return "edits" in parts[:-1] or bool(EDITOR_RE.search(entry.rec.get("sw") or ""))


def same_shot(a, b):
    """Two records with the same shot key: really the same photo?"""
    ra, rb = a.rec, b.rec
    if ra.get("k") != "photo":
        return True
    ma, mb = ra.get("model", ""), rb.get("model", "")
    if ma and mb and ma != mb:
        return False
    if not (ma and mb):
        # without the camera model, the file name has to agree as well
        # (a Lumia's high-res twin is named like its 5 MP copy plus "__highres")
        if HIGHRES_RE.sub("", os.path.splitext(os.path.basename(a.file))[0].lower()) != \
                HIGHRES_RE.sub("", os.path.splitext(os.path.basename(b.file))[0].lower()):
            return False
    sa, sb = ra.get("subsec", ""), rb.get("subsec", "")
    return not (sa and sb and sa != sb)


def clearly_same(a, b):
    """Same camera and moment (same_shot), and clearly the same photo: the
    same name (apart from copy suffixes), a renamed copy with the same date
    and time in another naming scheme, or the same camera preview inside.
    The same test as mediacheck's same_photo (1.2.4)."""
    if not same_shot(a, b):
        return False
    if a.rec.get("k") != "photo":
        return True
    sa = os.path.splitext(os.path.basename(a.file))[0].lower()
    sb = os.path.splitext(os.path.basename(b.file))[0].lower()
    ba, bb = base_name(a.file), base_name(b.file)
    if sa == sb or (ba == bb and (sa == ba or sb == bb)):
        return True
    if ba == bb and NAME_D_RE.search(ba):
        return True
    na, nb = name_time(os.path.basename(a.file)), name_time(os.path.basename(b.file))
    if na and nb and abs((na - nb).total_seconds()) <= 2 and \
            re.match(r"^[^\d]*", sa).group(0).strip(" _-") != re.match(r"^[^\d]*", sb).group(0).strip(" _-"):
        return True
    ta, tb = a.rec.get("th"), b.rec.get("th")
    return bool(ta and tb and ta == tb)


class Library(object):
    def __init__(self, photos_root, cfg):
        self.photos_root = photos_root
        self.cfg = cfg
        self.max_event_days = cfg.max_event_days
        self.by_size = defaultdict(list)
        self.by_shot = defaultdict(list)
        self.event_days = defaultdict(list)
        self.event_sides = defaultdict(lambda: {"home": 0, "away": 0})
        self.titles = defaultdict(lambda: defaultdict(int))
        self.folders = set()
        self.ranges = {}
        self.count = 0
        # video events (Videos folder) that have no Photos folder yet
        self.videos_root = None
        self.photo_tops = set()
        self.video_days = defaultdict(list)
        self.video_ranges = {}

    def add(self, entry, events=False):
        self.by_size[entry.rec["s"]].append(entry)
        key = shot_key(entry.rec)
        if key:
            self.by_shot[key].append(entry)
        self.count += 1
        if events:
            folder = os.path.dirname(entry.file)
            self.folders.add(folder)
            nt = name_title(entry.file)
            if nt:
                self.titles[title_key(*nt)][folder] += 1
            folder = self.event_folder(entry.file)
            day = day_of(entry.rec)
            if folder and day and entry.rec.get("ds") in ("exif", "meta", "name", "exifmod"):
                self.event_days[folder].append(day)
                side = side_of(entry.rec, self.cfg)
                if side:
                    self.event_sides[folder][side] += 1

    def note_video(self, entry):
        """Recording days of the clips in each event of the Videos folder."""
        if not self.videos_root or entry.rec.get("k") != "video" or \
                entry.rec.get("ds") not in ("exif", "meta", "name"):
            return
        rel = os.path.relpath(entry.file, self.videos_root)
        parts = rel.split("/")
        if rel.startswith("..") or len(parts) < 2:
            return
        if any(p.lower() in ("edits", "trailers", "export", "exports") for p in parts[1:-1]):
            return  # finished edits carry the day they were exported
        day = day_of(entry.rec)
        if day:
            self.video_days[os.path.join(self.videos_root, parts[0])].append(day)

    def video_event_for(self, day):
        """The one video event without a Photos folder whose clips cover day."""
        hits = sorted((hi - lo, f) for f, (lo, hi) in self.video_ranges.items() if lo <= day <= hi)
        if not hits or (len(hits) > 1 and hits[0][0] == hits[1][0]):
            return None
        return hits[0][1]

    def event_folder(self, path):
        """Nearest folder above the file (inside Photos) named 'YYYY-MM ...'."""
        rel = os.path.relpath(os.path.dirname(path), self.photos_root)
        if rel.startswith(".."):
            return None
        parts = [] if rel == "." else rel.split("/")
        for i in range(len(parts), 0, -1):
            if DATE_PREFIX_RE.match(parts[i - 1]):
                return os.path.join(self.photos_root, *parts[:i])
        return None

    def build_ranges(self):
        for folder, days in self.event_days.items():
            m = DATE_PREFIX_RE.match(os.path.basename(folder))
            try:
                named = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))
            except ValueError:
                continue
            # only photos near the date in the folder name count (scans, wrong clocks)
            lo_ok = named - dt.timedelta(days=3)
            hi_ok = named + dt.timedelta(days=self.max_event_days + (0 if m.group(3) else 31))
            inside = [d for d in days if lo_ok <= d <= hi_ok]
            if inside:
                lo, hi = min(inside), max(inside)
                if (hi - lo).days <= self.max_event_days:
                    self.ranges[folder] = (lo, hi)
        for top, days in self.video_days.items():
            name = os.path.basename(top)
            if norm_name(name) in self.photo_tops:
                continue  # it has a Photos folder: its photos decide
            m = EVENT_YEAR_RE.match(name)
            if not m:
                continue  # not named like an event
            y, mo = int(m.group(1)), int(m.group(2)) if m.group(2) else None
            if mo:
                if not 1 <= mo <= 12:
                    continue
                named = dt.date(y, mo, 1)
                lo_ok = named - dt.timedelta(days=3)
                hi_ok = named + dt.timedelta(days=self.max_event_days + 31)
            else:
                lo_ok, hi_ok = dt.date(y, 1, 1), dt.date(y, 12, 31)
            inside = [d for d in days if lo_ok <= d <= hi_ok]  # a camcorder with a wrong clock stays out
            if inside:
                lo, hi = min(inside), max(inside)
                if (hi - lo).days <= self.max_event_days:
                    self.video_ranges[top] = (lo, hi)

    def title_folder(self, title, year):
        """Existing folder for scans titled like this: one that already holds
        photos with the same title and year in their names, else one named
        'YEAR ... title ...'."""
        key = title_key(title, year)
        holders = self.titles.get(key)
        if holders:
            best = sorted(holders.items(), key=lambda x: (-x[1], x[0]))
            if len(best) == 1 or best[0][1] > best[1][1]:
                return best[0][0]
            return None
        hits = []
        for folder in self.folders:
            name = os.path.basename(folder)
            if name.startswith(str(year)) and key[0] in title_key(name, year)[0]:
                if "edits" not in [p.lower() for p in folder.split("/")]:
                    hits.append(folder)
        return hits[0] if len(hits) == 1 else None

    def folder_side(self, folder):
        """'home' or 'away' when most of the folder's GPS photos agree."""
        c = self.event_sides.get(folder)
        if not c or c["home"] + c["away"] < 3:
            return None
        if c["away"] >= 0.7 * (c["home"] + c["away"]):
            return "away"
        if c["home"] >= 0.7 * (c["home"] + c["away"]):
            return "home"
        return None

    def folders_for(self, day, side=None):
        """Narrowest folder(s) whose dates cover day; a photo taken at home
        doesn't go into a trip folder and the other way round."""
        hits = [(hi - lo, f) for f, (lo, hi) in self.ranges.items() if lo <= day <= hi
                and (side is None or self.folder_side(f) in (None, side))]
        hits.sort(key=lambda x: (x[0], x[1]))
        if not hits:
            return []
        best = hits[0][0]
        return [f for width, f in hits if width == best]

    def exact(self, entry):
        out = []
        for other in self.by_size.get(entry.rec["s"], []):
            if other is entry or other.file == entry.file:
                continue
            h = entry.sha1()
            if h and other.sha1() == h:
                out.append(other)
        return out


def prefer(entries):
    """The copy to point at: a personal, non-edited, existing one first."""
    return sorted(entries, key=lambda e: (e.action is not None, not e.personal, is_edit(e), e.where()))[0]


def compare(s, c):
    ps, pc = pixels(s), pixels(c)
    if not ps or not pc:
        return "unknown"
    if ps >= pc * 1.05:
        return "better" if abs(aspect(s) - aspect(c)) <= 0.02 * aspect(c) else "cropped"
    if abs(ps - pc) <= 0.01 * pc and s["s"] > 1.5 * c["s"]:
        return "bigfile"
    if ps < pc and abs(aspect(s) - aspect(c)) > 0.03 * aspect(c):
        return "crop"  # a cropped version of the photo in the folder: an edit, not a copy
    return "notbetter"


# --------------------------------------------------------------------------
# Planning

class Group(object):
    def __init__(self):
        self.entries = []
        self.name = ""
        self.dest_dir = ""
        self.into = None  # the existing folder it goes into ([into] settings)


class Action(object):
    __slots__ = ("kind", "mode", "source", "entry", "reason", "match", "dest_dir", "dest_name",
                 "group", "albums", "vevent", "vdir")

    def __init__(self, kind, mode, source, entry, reason="", match=None, dest_dir=""):
        self.kind = kind
        self.mode = mode
        self.source = source
        self.entry = entry
        self.reason = reason
        self.match = match
        self.dest_dir = dest_dir
        self.dest_name = ""
        self.group = None
        self.albums = []
        self.vevent = None  # a video event without a Photos folder, for a video
        self.vdir = None    # a video's folder in the Videos folder (set by video_places)

    def final_path(self):
        if self.kind in ("add", "new", "undated", "video"):
            if self.vdir:
                return os.path.join(self.vdir, self.dest_name or os.path.basename(self.entry.file))
            d = self.group.dest_dir if self.group is not None else self.dest_dir
            return os.path.join(d, self.dest_name or os.path.basename(self.entry.file))
        if self.kind == "upgrade" and self.match is not None:
            return self.match.where()
        return self.entry.file


KIND_ORDER = {"upgrade": 0, "remove": 1, "version": 2, "junk": 3, "discard": 3, "notcamera": 3, "add": 4, "new": 5,
              "video": 6, "undated": 7, "review": 8}


class Planner(object):
    def __init__(self, cfg, lib, albums, cache, photos_root):
        self.cfg = cfg
        self.lib = lib
        self.albums = albums
        self.cache = cache
        self.photos_root = photos_root
        self.actions = []
        self.pending = []
        self.kept = defaultdict(int)
        self.groups = []
        self.by_file = {}
        self.scans = OrderedDict()
        self.videos_root = None          # videos_split: where videos from a sort folder go
        self.video_tops = {}             # events in the Videos folder: {normalized name: path}
        self.pending_by_size = defaultdict(list)
        self.vgroups = {}                # new Photos folders named after a video event
        self.into_used = set()
        self.new_day_dirs = {}
        self.keep_roots = []             # keep_as_is: nothing in these folders is changed
        self.album_moves = {}            # album_copies = move: {file: its albums}
        self.phone_roots = {}            # phone_folders: {root: the backup or keep_as_is folder around it}
        self.nested = []                 # phone folders inside a backup folder: left out of its run
        self.cur_outer = None            # while a phone folder is sorted: the folder around it
        self.cur_phone = False           # a phone folder is being sorted
        self.phone_twins = defaultdict(int)
        self.other_lib = None            # names_from: the other user's event folders
        self.other_user = ""
        self.ngroups = {}                # new folders named after one of the other user's events
        self.album_notes = {}            # phone_sort: album photos outside the camera folder
        self.phone_sources = set()       # source names of the phone folders
        self.twin_notes = {}             # phone_folders: a copy in the current phone's backup (stays)

    def kept_as_is(self, entry):
        return any(inside(entry.file, r) for r in self.keep_roots)

    def act(self, kind, mode, source, entry, reason="", match=None, dest_dir=""):
        a = Action(kind, mode, source, entry, reason, match, dest_dir)
        a.albums = self.albums.get(entry.file, [])
        self.actions.append(a)
        self.by_file[entry.file] = a
        if kind in ("add", "new", "undated", "upgrade"):
            self.lib.add(Entry(entry.file, entry.rec, True, a))
        return a

    def walk_source(self, root, mode, source):
        entries = []
        skip = [r for r in self.nested if r != root and inside(r, root)] if mode == "backup" else []
        phone = mode == "sort" and root in self.phone_roots
        for path, st in walk_files(root, skip, include_all=True):
            name = os.path.basename(path)
            ext = os.path.splitext(name)[1][1:].lower()
            if phone and self.not_camera(root, path, name, ext, st, source):
                continue
            if mode == "sort" and kind_of(ext) is not None and (name.startswith("._") or not st.st_size):
                # a Mac's resource file named like the photo ("._IMG_1234.jpg"), or an empty file
                self.act("junk", mode, source, Entry(path, {"s": st.st_size, "m": int(st.st_mtime), "k": None}),
                         "Mac resource file (._)" if name.startswith("._") else "empty file (0 bytes)")
                continue
            if mode == "sort" and kind_of(ext) is not None and \
                    any(fnmatch.fnmatch(name.lower(), h.lower()) for h in self.cfg.hold):
                self.act("review", mode, source, Entry(path, self.cache.lookup(path, st)),
                         "held back (hold in the settings)")
                continue
            if mode == "sort" and kind_of(ext) is not None and discard_match(name, self.cfg):
                e = Entry(path, {"s": st.st_size, "m": int(st.st_mtime), "k": None})
                if self.albums.get(path):
                    self.act("review", mode, source, e, "named like discard, but in an album: left where it is")
                else:
                    self.act("discard", mode, source, e, "named like discard in the settings")
                continue
            if kind_of(ext) is None:
                if mode == "sort":
                    rec = {"s": st.st_size, "m": int(st.st_mtime), "k": None}
                    e = Entry(path, rec)
                    if video_sidecar(name):
                        self.act("junk", mode, source, e, "video sidecar (Samsung HDR data)")
                    elif name.lower() in JUNK_NAMES or ext in JUNK_EXT or name.startswith("._"):
                        self.act("junk", mode, source, e, "leftover file (%s)" % (ext or name))
                    else:
                        self.act("review", mode, source, e, "not a photo or video")
                continue
            entries.append(Entry(path, self.cache.lookup(path, st)))
        return entries

    def not_camera(self, root, path, name, ext, st, source):
        """phone_sort: True if a file of an old phone's folder was dealt with
        here (not from the camera or a collage: to holding/<run>/notcamera/).
        Junk and discard names go their usual way; a photo in an album is
        sorted like a camera photo."""
        dirs = [d.lower() for d in os.path.relpath(os.path.dirname(path), root).split("/") if d != "."]
        trash = name.lower().startswith((".trashed-", ".pending-"))   # the phone's own bin
        shot = any(fnmatch.fnmatch(name.lower(), p) for p in self.cfg.phone_skip_names)  # screenshot, temp file
        if any(d in self.cfg.phone_sort for d in dirs) and not trash and not shot:
            return False
        if kind_of(ext) is not None and not trash and (discard_match(name, self.cfg) or name.startswith("._")
                                                     or not st.st_size):
            return False
        if kind_of(ext) is None and (name.lower() in JUNK_NAMES or ext in JUNK_EXT or name.startswith("._")
                                     or video_sidecar(name)):
            return False
        if kind_of(ext) is not None and self.albums.get(path) and not trash:
            self.album_notes[path] = "not from the camera folder, but in album %s: sorted like a camera photo" % \
                ", ".join('"%s"' % a for a in self.albums[path][:3])
            return False
        where = "/".join(os.path.relpath(os.path.dirname(path), root).split("/")[:2])
        self.act("notcamera", "sort", source, Entry(path, {"s": st.st_size, "m": int(st.st_mtime), "k": None}),
                 "the phone's bin" if trash else "a screenshot or temp file (phone_skip_names)" if shot else
                 "not from the camera or a collage (%s)" % (where if where != "." else "top of the phone folder"))
        return True

    def run(self, root, mode, source):
        self.cur_outer = self.phone_roots.get(root) if mode == "sort" else None
        self.cur_phone = mode == "sort" and root in self.phone_roots
        entries = self.walk_source(root, mode, source)
        log("%s: %d photos and videos" % (source, len(entries)))
        if mode == "sort":
            trust_file_dates(entries)
        # identical copies inside the folder itself: keep one
        keepers = []
        by_size = defaultdict(list)
        for e in entries:
            by_size[e.rec["s"]].append(e)
        for size, same_size in by_size.items():
            if len(same_size) == 1:
                keepers.extend(same_size)
                continue
            by_hash = defaultdict(list)
            for e in same_size:
                by_hash[e.sha1() or e.file].append(e)
            for group in by_hash.values():
                group.sort(key=lambda e: (not self.albums.get(e.file), len(os.path.basename(e.file)), e.file))
                keepers.append(group[0])
                for e in group[1:]:
                    self.remove(mode, source, e, "identical copy also in %s" % source,
                                KeeperRef(group[0], self))
        if mode == "sort":
            keepers = self.drop_smaller_copies(keepers, mode, source)
        peers = defaultdict(list)
        for e in keepers:
            key = shot_key(e.rec)
            if key:
                peers[key].append(e)
        for e in sorted(keepers, key=lambda x: x.file):
            self.decide(e, mode, source, peers)

    def drop_smaller_copies(self, entries, mode, source):
        """The same photo more than once in this folder, e.g. a Lumia's 5 MP
        copy next to its high-res twin, or a re-saved copy: same camera, same
        moment, same name (apart from copy suffixes and "__highres"), same
        format and shape. The one with the most pixels stays (the one without
        a copy suffix if they are the same size); the others are removed."""
        groups = defaultdict(list)
        for e in entries:
            key = shot_key(e.rec)
            if key and key[0] == "p" and pixels(e.rec):
                groups[(key, base_name(e.file), ext_family(e.file))].append(e)
        dropped = set()
        for xs in groups.values():
            if len(xs) < 2:
                continue
            best = max(xs, key=lambda e: (pixels(e.rec), base_name(e.file) == os.path.splitext(
                os.path.basename(e.file))[0].lower(), e.rec["s"], e.file))
            for e in xs:
                if e is best:
                    continue
                ma, mb = e.rec.get("model", ""), best.rec.get("model", "")
                sa, sb = e.rec.get("subsec", ""), best.rec.get("subsec", "")
                if (ma and mb and ma != mb) or (sa and sb and sa != sb):
                    continue
                if abs(aspect(e.rec) - aspect(best.rec)) > 0.02 * aspect(best.rec):
                    continue  # cut differently: an edit, decided on its own
                if pixels(best.rec) > pixels(e.rec):
                    why = "same photo as %s here, which is larger (%dx%d instead of %dx%d)" % (
                        os.path.basename(best.file), best.rec["w"], best.rec["h"], e.rec["w"], e.rec["h"])
                else:
                    why = "same photo as %s here, as large" % os.path.basename(best.file)
                self.remove(mode, source, e, why, KeeperRef(best, self))
                dropped.add(e.file)
        return [e for e in entries if e.file not in dropped]

    def pending_twin(self, s):
        """(source, entry) of an identical file from another sort folder that
        waits for a new folder, else None."""
        for src, p in self.pending_by_size.get(s.rec["s"], []):
            if p is s or p.file == s.file:
                continue
            h = s.sha1()
            if h and p.sha1() == h:
                return src, p
        return None

    def album_move(self, mode, source, entry):
        """album_copies = move: True if this album photo in a sort folder inside
        Photos is placed like a new photo instead (moves inside Photos keep
        its albums)."""
        if mode != "sort" or self.cfg.album_copies != "move" or not inside(entry.file, self.photos_root):
            return False
        self.album_moves[entry.file] = self.albums.get(entry.file) or []
        self.place(entry, mode, source)
        return True

    def remove(self, mode, source, entry, reason, match):
        albums = self.albums.get(entry.file)
        if albums:
            if self.album_move(mode, source, entry):
                return
            self.act("review", mode, source, entry,
                     "in album %s; removing it would take it out of the album" % ", ".join(
                         '"%s"' % a for a in albums[:3]), match)
        else:
            self.act("remove", mode, source, entry, reason, match)

    def counts(self, c, s):
        """Does c count as "already there" for s? Not while an old phone's folder
        is sorted and c is in the current phone's backup next to it (inside the
        same MobileBackup): the old phone's photo still goes into its event."""
        if self.cur_outer is None or c.action is not None or not inside(c.file, self.cur_outer):
            return True
        self.twin_notes[s.file] = os.path.relpath(c.file, os.path.dirname(self.cur_outer))
        return False

    def decide(self, s, mode, source, peers):
        same = [c for c in self.lib.exact(s) if self.counts(c, s)]
        if same:
            c = prefer(same)
            self.remove(mode, source, s, "identical copy already there", c)
            return
        if mode == "sort":
            twin = self.pending_twin(s)
            if twin is not None:
                self.remove(mode, source, s, "identical copy also in %s" % twin[0], KeeperRef(twin[1], self))
                return
        key = shot_key(s.rec)
        if key:
            cands = [c for c in self.lib.by_shot.get(key, []) if same_shot(s, c) and self.counts(c, s)]
            src_peers = [p for p in peers.get(key, []) if p is not s and same_shot(s, p)]
            c, why = pick_match(s, cands, src_peers)
            if why and mode == "sort" and self.cfg.same_moment == "holding" and c is not None \
                    and len({x.file for x in cands}) == 1 and s.rec.get("k") == "photo" \
                    and pixels(s.rec) > pixels(c.rec) * 1.05 \
                    and all(pixels(p.rec) < pixels(s.rec) and pixels(p.rec) <= pixels(c.rec) * 1.05 for p in src_peers):
                # several versions of a moment you have once: the largest, larger than
                # yours, is the better copy (the others go to versions/)
                self.matched(s, c, mode, source)
                return
            if why:
                self.unclear(mode, source, s, why, c)
                return
            if c is not None:
                self.matched(s, c, mode, source)
                return
        if mode == "backup":
            self.kept[source] += 1
            return
        self.place(s, mode, source)

    def unclear(self, mode, source, s, why, c):
        """A photo of a moment already in your folder that isn't the same file
        or a clearly better copy of it: listed (same_moment = review), or it
        goes to holding/<run>/versions/ and your folder's version stays
        (same_moment = holding). Never a photo larger than yours, a video,
        or one whose match is itself only being sorted in this run."""
        sib = self.phone_sibling(mode, s, why, c)
        if sib == "edit":                    # an edit stays next to its original
            self.album_notes[s.file] = "an edit the phone saved next to %s: goes with it" % os.path.basename(c.where())
            self.place(s, mode, source)
            return
        if sib == "small":
            if not (self.albums.get(s.file) and self.album_move(mode, source, s)):
                self.act("version", mode, source, s, "a smaller copy of %s (the phone's transfer copy), which "
                         "goes into %s" % (os.path.basename(c.where()), os.path.basename(os.path.dirname(c.where()))),
                         c)
            return
        if mode == "sort" and self.cfg.same_moment == "holding" and c is not None and c.action is None \
                and s.rec.get("k") == "photo" and pixels(s.rec) and pixels(c.rec) \
                and (pixels(s.rec) <= pixels(c.rec) * 1.05 or "cropped" in why or "edited" in why
                     or "different format" in why or "turned" in why or "stays as it is" in why):
            if self.albums.get(s.file):
                if self.album_move(mode, source, s):
                    return
                self.act("review", mode, source, s, "in album %s; removing it would take it out of the album"
                         % ", ".join('"%s"' % a for a in self.albums[s.file][:3]), c)
                return
            self.act("version", mode, source, s, "same moment as %s in your folder, which stays (%s)" % (
                os.path.basename(c.where()), why), c)
            return
        self.act("review", mode, source, s, why, c)

    def phone_sibling(self, mode, s, why, c):
        """1.8.1: in an old phone's folder, a photo whose original from the same
        folder is filed in this run: "small" for a clearly smaller copy (Imaging
        Edge's transfer copy of the camera photo), "edit" for one of about the
        same size (the phone's "..._1" edit or second copy), else None."""
        if not (mode == "sort" and self.cur_phone and c is not None and c.action is not None
                and c.action.kind in ("add", "new", "undated") and why.startswith("another photo from the same second")
                and s.rec.get("k") == "photo" and pixels(s.rec) and pixels(c.rec)):
            return None
        if pixels(s.rec) * 2 <= pixels(c.rec):
            return "small" if self.cfg.same_moment == "holding" else None
        return "edit" if pixels(s.rec) <= pixels(c.rec) * 1.05 else None

    def matched(self, s, c, mode, source):
        q = compare(s.rec, c.rec)
        if mode == "backup" and s.rec.get("k") == "photo" and not clearly_same(s, c):
            self.act("review", mode, source, s, "probably the same photo as %s in your folder, but not clearly "
                     "(another name and another camera preview): left alone" % os.path.basename(c.where()), c)
            return
        if s.rec.get("k") == "video" and q in ("better", "cropped", "bigfile"):
            self.act("review", mode, source, s, "same recording as the clip in your folder, but this copy is "
                     "larger: compare them (a video is never replaced automatically; Premiere may use it)", c)
            return
        if q in ("better", "cropped"):
            problem = None
            if c.action is not None:
                problem = "the copy it matches is also being sorted in this run"
            elif self.kept_as_is(c):
                problem = "your copy in %s stays as it is (keep_as_is); this one is larger" % (
                    os.path.basename(next(r for r in self.keep_roots if inside(c.file, r))))
            elif is_edit(c):
                problem = "your folder has an edited copy; this is the larger original"
            elif q == "cropped":
                problem = "your folder copy looks cropped; this is the larger original"
            elif ext_family(s.file) != ext_family(c.file):
                problem = "your folder copy is a different format (%s); this one is larger" % ext_family(c.file)
            elif "square" not in (upright(s), upright(c)) and upright(s) != upright(c):
                problem = "your folder copy is turned differently (%s, this one %s); this one is larger" % (
                    upright(c), upright(s))
            if problem is None:
                if self.albums.get(s.file):
                    self.act("review", mode, source, s, "better copy, but it is in album %s"
                             % ", ".join('"%s"' % a for a in self.albums[s.file][:3]), c)
                else:
                    self.act("upgrade", mode, source, s, "%dx%d instead of %dx%d" % (
                        s.rec["w"], s.rec["h"], c.rec["w"], c.rec["h"]), c)
                return
            if mode == "sort" and self.cfg.keep_originals == "add" and c.action is None \
                    and not self.kept_as_is(c):
                folder = os.path.dirname(c.where())
                if os.path.basename(folder).lower() == "edits":
                    folder = os.path.dirname(folder)
                if folder == self.photos_root or folder.startswith(self.photos_root + "/"):
                    self.act("add", mode, source, s, "original of the copy in this folder", c, folder)
                    return
            self.unclear(mode, source, s, problem, c)
            return
        if q == "crop":
            self.unclear(mode, source, s, "this is a cropped version of the photo in your folder", c)
            return
        if q == "bigfile" and ext_family(s.file) == ext_family(c.file):
            self.unclear(mode, source, s,
                     "same size in pixels, but this file is %s and your copy %s"
                     % (human(s.rec["s"]), human(c.rec["s"])), c)
            return
        if mode == "backup" and "lat" in s.rec and "lat" not in c.rec:
            # 1.7.7 (3 Oct 2026, the GPS decision): a phone copy (e.g. Imaging Edge) holds the place the
            # photo in the folder lacks: it stays
            self.act("review", mode, source, s, "the same photo as %s in your folder, but only this copy has the "
                     "place (GPS): stays" % os.path.basename(c.where()), c)
            return
        self.remove(mode, source, s, "same photo already there (as good or better)", c)

    def place(self, s, mode, source):
        rec = s.rec
        video = rec.get("k") == "video" and self.videos_root is not None
        nt = name_title(s.file) if self.cfg.scan_titles and not video else None
        if nt:
            day = day_of(rec)
            reliable = rec.get("ds") in ("exif", "meta") and day is not None
            if not reliable or day.year >= nt[1] + 2:
                # a scan of an older photo: the name knows better than the scan date
                folder = self.lib.title_folder(*nt)
                if folder:
                    self.act("add", mode, source, s, "scan from %d: same title as the photos in this folder"
                             % nt[1], None, folder)
                else:
                    self.scans.setdefault(title_key(*nt), []).append((source, s, nt))
                return
        if rec.get("ds") not in ("exif", "exifmod", "meta", "name", "file-ok"):
            month = self.phone_month(s.file) if self.cur_phone else None
            if month:
                self.act("undated", mode, source, s, "no date in the file; the phone filed it under %s" % month,
                         None, top_dirs(self.photos_root).get(norm_name(month)) or os.path.join(self.photos_root, month))
                return
            self.act("undated", mode, source, s, "no date in the file", None,
                     os.path.join(self.photos_root, "Undated from %s" % source))
            return
        day = day_of(rec)
        if day is None:
            self.act("undated", mode, source, s, "no usable date in the file", None,
                     os.path.join(self.photos_root, "Undated from %s" % source))
            return
        folders = self.lib.folders_for(day, side_of(rec, self.cfg))
        if len(folders) == 1:
            self.act("add", mode, source, s, "%s during this folder's dates" % ("recorded" if video else "taken"),
                     None, folders[0])
        elif len(folders) > 1:
            self.act("review", mode, source, s, "fits more than one folder: %s" % ", ".join(
                os.path.basename(f) for f in folders[:3]))
        else:
            event = self.lib.video_event_for(day) if self.videos_root else None
            if event:
                self.into_video_event(s, mode, source, event, video)
                return
            if self.other_lib is not None and self.into_other_event(s, mode, source, day):
                return
            self.pending.append((source, s))
            self.pending_by_size[rec["s"]].append((source, s))

    def phone_month(self, path):
        """'2017-03' from a phone backup path like .../DCIM/Camera/2017/03/P1010001.JPG."""
        parts = os.path.dirname(path).split("/")
        for y, m in zip(parts[-2:-1], parts[-1:]):
            if re.match(r"^(?:19|20)\d{2}$", y) and re.match(r"^(0[1-9]|1[0-2])$", m):
                return "%s-%s" % (y, m)
        return None

    def into_other_event(self, s, mode, source, day):
        """names_from: a day that one of the other user's event folders covers
        (and none of yours): into your folder of that name, or a new one, so
        both sides carry the same name (Album pairs pairs them)."""
        hits = self.other_lib.folders_for(day, side_of(s.rec, self.cfg))
        if len(hits) != 1:
            return False
        name = os.path.relpath(hits[0], self.other_lib.photos_root).split("/")[0]
        mine = top_dirs(self.photos_root).get(norm_name(name))
        why = "taken during the dates of %s's folder %s: same name" % (self.other_user, name)
        if mine:
            self.act("add", mode, source, s, why, None, mine)
            return True
        group = self.ngroups.get(norm_name(name))
        if group is None:
            group = Group()
            group.name = name
            group.dest_dir = os.path.join(self.photos_root, name)
            self.ngroups[norm_name(name)] = group
            self.groups.append(group)
        group.entries.append((source, s))
        a = self.act("new", mode, source, s, why)
        a.group = group
        return True

    def into_video_event(self, s, mode, source, event, video):
        """A day that only a video event covers (e.g. camcorder footage, no
        Photos folder yet): a video joins that event, a photo goes into a new
        Photos folder with the event's name."""
        name = os.path.basename(event)
        if video:
            a = self.act("add", mode, source, s, "recorded during the dates of the video event %s" % name)
            a.vevent = event
            return
        group = self.vgroups.get(norm_name(name))
        if group is None:
            group = Group()
            group.name = name
            group.dest_dir = os.path.join(self.photos_root, name)
            self.vgroups[norm_name(name)] = group
            self.groups.append(group)
        group.entries.append((source, s))
        a = self.act("new", mode, source, s, "taken during the dates of the video event %s "
                     "(no Photos folder yet): a Photos folder with the same name" % name)
        a.group = group

    def make_new_folders(self, places):
        """Photos that fit no existing folder. Away from home: one folder per
        trip (consecutive days), or into the trip folder right next to them.
        Around home: one folder per month (home_folders = month)."""
        cfg = self.cfg
        per_day = OrderedDict()
        for source, s in sorted(self.pending, key=lambda x: (x[1].rec["d"], x[1].file)):
            per_day.setdefault(day_of(s.rec), []).append((source, s))
        days = list(per_day)
        known = {}
        for d in days:
            sides = {side_of(s.rec, cfg) for _, s in per_day[d]} - {None}
            known[d] = "away" if "away" in sides else ("home" if sides else None)
        kind = {}
        for d in days:
            if cfg.home is None or cfg.home_folders == "day":
                kind[d] = "away"  # every day handled like a trip day
            elif known[d]:
                kind[d] = known[d]
            else:  # no GPS that day: part of a trip if a trip day is right next to it
                near = [x for x in days if known[x] == "away" and abs((x - d).days) <= max(1, cfg.gap_days)]
                kind[d] = "away" if near else "home"
        # while away, a few days without photos don't end the trip; a day at home does
        by_trip = cfg.home is not None and cfg.home_folders == "month"
        trip_gap = max(cfg.gap_days, 3) if by_trip else cfg.gap_days
        first_side, last_side = {}, {}
        for d in days:
            sides = [side_of(s.rec, cfg) for _, s in sorted(per_day[d], key=lambda x: x[1].rec["d"])]
            sides = [x for x in sides if x]
            if sides:
                first_side[d], last_side[d] = sides[0], sides[-1]
        trips, run, last = [], None, None
        for d in days:
            if kind[d] != "away":
                if by_trip:
                    run = None
                continue
            # a new trip after a gap, after a day that ended at home (the way
            # back), or on a day that started at home (the way out)
            back_home = by_trip and last is not None and (last_side.get(last) == "home"
                                                          or first_side.get(d) == "home")
            if run is None or (d - last).days > trip_gap or back_home:
                run = []
                trips.append(run)
            run.extend(per_day[d])
            last = d
        months = OrderedDict()
        for d in days:
            if kind[d] == "home":
                months.setdefault((d.year, d.month), []).extend(per_day[d])

        existing = {}
        try:
            for name in os.listdir(self.photos_root):
                existing[name.lower()] = name
        except OSError:
            pass
        taken = set()

        def new_group(entries, name):
            base, k = clean_name(name), 2
            name = base
            while name.lower() in taken:
                name = "%s (%d)" % (base, k)
                k += 1
            taken.add(name.lower())
            group = Group()
            group.entries = entries
            group.name = existing.get(name.lower(), name)
            group.dest_dir = os.path.join(self.photos_root, group.name)
            target = cfg.into.get(norm_name(group.name))
            if target:
                path = top_dirs(self.photos_root).get(norm_name(target))
                if path:
                    self.into_used.add(norm_name(group.name))
                    group.into = os.path.basename(path)
                    group.name, group.dest_dir = os.path.basename(path), path
                else:
                    log("warning: [into] %s = %s: no folder of that name in Photos" % (group.name, target))
            self.groups.append(group)
            return group

        for entries in trips:
            first, last_day = day_of(entries[0][1].rec), day_of(entries[-1][1].rec)
            folder = self.trip_folder_next_to(first, last_day)
            if folder:
                for source, s in entries:
                    self.act("add", "sort", source, s, "trip days right next to this folder's dates",
                             None, folder)
                continue
            group = new_group(entries, first.isoformat() + self.place_text(entries, places))
            for source, s in entries:
                a = self.act("new", "sort", source, s, "not in your folders")
                a.group = group
        for key, items in self.scans.items():
            title, year = items[0][2]
            group = new_group([(src, s) for src, s, _ in items], "%d %s" % (year, title))
            for source, s, _ in items:
                a = self.act("new", "sort", source, s, "scan from %d: year and title from the file name" % year)
                a.group = group
        for (y, m), entries in months.items():
            label = cfg.home_name if any("lat" in s.rec for _, s in entries) and cfg.home_name else ""
            group = new_group(entries, "%04d-%02d%s" % (y, m, (" " + label) if label else ""))
            for source, s in entries:
                a = self.act("new", "sort", source, s, "taken around home this month")
                a.group = group
        for a in self.actions:
            into = getattr(a.group, "into", None) if a.group is not None else None
            if into and "[into]" not in a.reason:
                a.reason += "; into %s ([into] in the settings)" % into
        for key in sorted(set(cfg.into) - self.into_used):
            log("note: [into] %s: no new folder of that name in this scan" % key)

    def place_text(self, entries, places):
        counts = OrderedDict()
        away = [x for x in entries if side_of(x[1].rec, self.cfg) == "away"]
        for _, s in (away or entries):  # a trip is named after where you went, not home
            if "lat" in s.rec:
                place = places.name(s.rec["lat"], s.rec["lon"])
                if place:
                    counts[place] = counts.get(place, 0) + 1
        top = sorted(counts, key=lambda p: -counts[p])[:self.cfg.max_places]
        names = [p for p in counts if p in top]
        return (" " + " - ".join(names)) if names else ""

    def trip_folder_next_to(self, first, last):
        """An existing trip folder whose dates end or start within
        join_trip_days of these days (e.g. the first days of a trip)."""
        j = self.cfg.join_days
        if not j or self.cfg.home is None:
            return None
        hits = []
        for folder, (lo, hi) in self.lib.ranges.items():
            if first <= hi + dt.timedelta(days=j) and last >= lo - dt.timedelta(days=j) \
                    and self.lib.folder_side(folder) != "home":
                gap = max((lo - last).days, (first - hi).days, 0)
                hits.append((gap, hi - lo, folder))
        hits.sort()
        if not hits or (len(hits) > 1 and hits[0][:2] == hits[1][:2]):
            return None
        return hits[0][2]

    def photos_top(self, folder):
        """The folder directly in Photos that holds folder (the event)."""
        rel = os.path.relpath(folder, self.photos_root)
        if rel.startswith("..") or rel == ".":
            return folder
        return os.path.join(self.photos_root, rel.split("/")[0])

    def day_dir(self, event, day):
        """event/RAW/<existing day folder for that date>, else event/RAW/YYYY-MM-DD."""
        raw = os.path.join(event, self.cfg.raw_folder)
        if day is None:
            return raw
        key = (event, day)
        if key not in self.new_day_dirs:
            found = None
            for base in (raw, event):
                try:
                    names = sorted(os.listdir(base))
                except OSError:
                    continue
                for n in names:
                    m = DAY_DIR_RE.match(n)
                    if m and os.path.isdir(os.path.join(base, n)):
                        try:
                            if dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))) == day:
                                found = os.path.join(base, n)
                                break
                        except ValueError:
                            continue
                if found:
                    break
            self.new_day_dirs[key] = found or os.path.join(raw, day.isoformat())
        return self.new_day_dirs[key]

    def video_places(self):
        """videos_split: a video goes into the Videos folder, under the same
        event name as the photos of its days (or the video event that covers
        them), into RAW/<recording day>."""
        if not self.videos_root:
            return
        for a in self.actions:
            if a.kind not in ("add", "new", "undated") or a.entry.rec.get("k") != "video":
                continue
            if a.kind == "undated":
                a.vdir = os.path.join(self.videos_root, "Undated from %s" % a.source)
            else:
                if a.vevent:
                    event = a.vevent
                else:
                    d = a.group.dest_dir if a.group is not None else a.dest_dir
                    name = os.path.basename(self.photos_top(d))
                    event = self.video_tops.get(norm_name(name)) or os.path.join(self.videos_root, name)
                a.vdir = self.day_dir(event, day_of(a.entry.rec))
            a.kind = "video"
            a.reason = a.reason.replace("taken ", "recorded ")

    def video_name(self, a, used):
        """Recording date and time, like the phone and videotidy name clips
        (20130807_124818.mp4); the old name stays if the time isn't sure."""
        e = a.entry
        name = os.path.basename(e.file)
        stem, ext = os.path.splitext(name)
        when = video_time(e)
        if when and not DONE_VIDEO_RE.match(stem):
            name = when.strftime("%Y%m%d_%H%M%S") + ext
            if name.lower() in used:
                name = "%s_%s%s" % (when.strftime("%Y%m%d_%H%M%S"), stem, ext)
        return unique_name(name, used)

    def assign_names(self):
        """Final file names in each destination folder (no clashes, also not
        by upper/lower case)."""
        self.video_places()
        used, on_disk = {}, {}
        for a in self.actions:
            if a.kind not in ("add", "new", "undated", "video"):
                continue
            d = a.vdir or (a.group.dest_dir if a.group is not None else a.dest_dir)
            if d not in used:
                names = set()
                try:
                    names = {n.lower() for n in os.listdir(d)}
                except OSError:
                    pass
                used[d] = names
                on_disk[d] = set(names)
            if self.phone_name_twin(a, d, on_disk[d]):
                continue
            if a.kind == "video":
                a.dest_name = self.video_name(a, used[d])
            else:
                a.dest_name = unique_name(os.path.basename(a.entry.file), used[d])
            used[d].add(a.dest_name.lower())
        for a in self.actions:
            albums = self.album_moves.get(a.entry.file)
            if albums and a.kind in ("add", "new", "undated", "video"):
                a.reason += "; in album %s, a copy is also elsewhere: moved, the album keeps it" % ", ".join(
                    '"%s"' % x for x in albums[:3])
            if a.kind in ("add", "new", "undated", "video"):
                if a.entry.file in self.album_notes:
                    a.reason += "; " + self.album_notes[a.entry.file]
                if a.entry.file in self.twin_notes:
                    self.phone_twins[a.source] += 1
                    a.reason += "; a copy is also in %s (stays as it is)" % self.twin_notes[a.entry.file]


    def phone_name_twin(self, a, d, names):
        """1.8.2: a photo from an old phone's folder whose destination already
        holds a file of the same name (your edit of it, most likely): yours
        stays, this one goes to versions/ (no "... (2).jpg")."""
        name = os.path.basename(a.entry.file)
        if a.kind not in ("add", "new") or a.entry.rec.get("k") != "photo" or self.cfg.same_moment != "holding" \
                or a.source not in self.phone_sources or name.lower() not in names or self.albums.get(a.entry.file):
            return False
        twin = next((os.path.join(d, n) for n in os.listdir(d) if n.lower() == name.lower()), None)
        try:
            st = os.lstat(twin)
        except (OSError, TypeError):
            return False
        a.kind, a.group, a.dest_dir = "version", None, ""
        a.match = Entry(twin, self.cache.lookup(twin, st))
        a.reason = "your folder %s already has a photo of this name (most likely your edit of it), which stays" \
            % os.path.basename(d)
        return True


def pick_match(s, cands, src_peers):
    """(match, None) or (None, reason to check by hand) or (None, None)."""
    if not cands:
        return None, None
    non_edit = [c for c in cands if not is_edit(c)]
    pool, seen = [], set()
    for c in sorted(non_edit or cands, key=lambda e: e.where()):
        key = (c.rec["s"], c.sha1() if len(cands) > 1 else "")
        if key not in seen:
            seen.add(key)
            pool.append(c)
    # Same camera, same second and the same file name (apart from copy
    # suffixes like " (2)"): the same photo, whatever else differs.
    name = base_name(s.file)
    same_name = [c for c in pool if base_name(c.file) == name]
    if same_name:
        return prefer(same_name), None
    th = s.rec.get("th")
    if th and (len(pool) > 1 or src_peers):
        same_th = [c for c in pool if c.rec.get("th") == th]
        if same_th and not [p for p in src_peers if p.rec.get("th") == th]:
            return prefer(same_th), None
    if len(pool) == 1 and not src_peers:
        c = pool[0]
        cth = c.rec.get("th")
        sub_s, sub_c = s.rec.get("subsec"), c.rec.get("subsec")
        if th and cth and th != cth and not (sub_s and sub_c) and pixels(s.rec) and \
                abs(pixels(s.rec) - pixels(c.rec)) <= 0.01 * pixels(c.rec):
            # same camera, same second, same size, but the camera's own small
            # preview inside the file differs: most likely another burst frame
            return c, "same camera and second, but a different picture (burst?)"
        return c, None
    claimed = {base_name(p.file) for p in src_peers}
    if all(base_name(c.file) in claimed for c in pool):
        return pool[0], ("another photo from the same second is in your folder (maybe the "
                         "original of an edited copy, or a burst frame)")
    return pool[0], "several photos taken in the same second; can't tell which is which"


def trust_file_dates(entries):
    """A file without a date inside keeps its file date only if photos with a
    real date in the same folder were taken within two days of it."""
    days = defaultdict(list)
    for e in entries:
        if e.rec.get("ds") in ("exif", "meta"):
            days[os.path.dirname(e.file)].append(day_of(e.rec))
    for e in entries:
        if e.rec.get("ds") == "file":
            d = day_of(e.rec)
            if any(abs((d - x).days) <= 2 for x in days.get(os.path.dirname(e.file), [])):
                e.rec = dict(e.rec, ds="file-ok")


def clean_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", name)
    return " ".join(name.split())[:120].strip(" .") or "Unnamed"


def unique_name(name, used_lower):
    if name.lower() not in used_lower:
        return name
    stem, ext = os.path.splitext(name)
    k = 2
    while True:
        cand = "%s (%d)%s" % (stem, k, ext)
        if cand.lower() not in used_lower:
            return cand
        k += 1


# --------------------------------------------------------------------------
# Walking folders

def skip_dir(name):
    return name.startswith("@") or name.startswith("#") or name.startswith(".")


def walk_files(root, skip=(), include_all=False):
    """(path, stat) of regular files below root; Synology's @eaDir, #recycle
    and hidden folders are skipped, symlinks are never followed."""
    skip = set(skip)

    def onerror(err):
        log("warning: can't read %s (%s)" % (getattr(err, "filename", "?"), err.strerror))

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        dirnames[:] = sorted(d for d in dirnames if not skip_dir(d)
                             and os.path.join(dirpath, d) not in skip
                             and not os.path.islink(os.path.join(dirpath, d)))
        for fn in sorted(filenames):
            if not include_all and (fn.startswith(".") or fn.lower() in JUNK_NAMES):
                continue
            path = os.path.join(dirpath, fn)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                yield path, st


def find_folders(name, roots, max_depth=4):
    found = []
    for root in roots:
        base_depth = root.rstrip("/").count("/")
        for dirpath, dirnames, _ in os.walk(root):
            dirnames[:] = [d for d in dirnames if not skip_dir(d)
                           and not os.path.islink(os.path.join(dirpath, d))]
            for d in dirnames:
                if d.lower() == name.lower():
                    found.append(os.path.join(dirpath, d))
            if dirpath.count("/") - base_depth >= max_depth - 1:
                dirnames[:] = []
        if found:
            return found
    return found


def inside(path, root):
    return path == root or path.startswith(root.rstrip("/") + "/")


# --------------------------------------------------------------------------
# Rights: work with the user's rights, not root's

class AsUser(object):
    def __init__(self, pw):
        self.pw = pw
        self.active = False

    def __enter__(self):
        if os.geteuid() != 0:
            return self
        self.saved_groups = os.getgroups()
        try:
            groups = os.getgrouplist(self.pw.pw_name, self.pw.pw_gid)
        except (KeyError, OSError):
            groups = [self.pw.pw_gid]
        os.setgroups(groups)
        os.setegid(self.pw.pw_gid)
        os.seteuid(self.pw.pw_uid)
        self.active = True
        return self

    def __exit__(self, *exc):
        if self.active:
            os.seteuid(0)
            os.setegid(0)
            os.setgroups(self.saved_groups)
        return False


class Lock(object):
    def __init__(self, path):
        self.path = path
        self.f = None

    def __enter__(self):
        self.f = open(self.path, "a")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ConfigError("another photocleanup run is still busy")
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()
        return False


# --------------------------------------------------------------------------
# Setup shared by scan / apply / undo

class Context(object):
    pass


def setup(args, cfg):
    if not USER_RE.match(args.user or ""):
        raise ConfigError("invalid or missing --user")
    try:
        pw = pwd.getpwnam(args.user)
    except KeyError:
        raise ConfigError("DSM user %r not found" % args.user)
    ctx = Context()
    ctx.pw = pw
    home = pw.pw_dir if os.path.isdir(pw.pw_dir) else "/var/services/homes/" + args.user
    if not os.path.isdir(home):
        raise ConfigError("home folder of %s not found" % args.user)
    ctx.home = os.path.realpath(home)
    photos = os.path.join(ctx.home, "Photos")
    if os.path.islink(photos) or not os.path.isdir(photos):
        raise ConfigError("%s is missing or is a symlink" % photos)
    ctx.photos = os.path.realpath(photos)
    ctx.work = os.path.join(ctx.home, cfg.work_folder)
    return ctx


def write_log(ctx):
    try:
        with open(os.path.join(ctx.work, "photocleanup.log"), "a", encoding="utf-8") as f:
            f.write("\n".join(LOG_LINES) + "\n")
    except OSError:
        pass


def phone_paths(ctx, cfg):
    """Where the phone_folders are, also once they are gone (sorted out)."""
    return [os.path.normpath(n if n.startswith("/") else os.path.join(ctx.photos, n)) for n in cfg.phone_folders]


def resolve_sources(ctx, cfg, phones=None):
    """(sort folders, backup folders). Phone folders count as sort folders and
    come first; one may sit inside a backup folder (MobileBackup), which then
    stays a backup folder for everything else. phones: a list that gets the
    phone folders found."""
    sort, backup, found = [], [], []
    for names, out, is_phone in ((cfg.phone_folders, sort, True), (cfg.sort_folders, sort, False),
                                 (cfg.backup_folders, backup, False)):
        for name in names:
            if name.startswith("/"):
                paths = [name] if os.path.isdir(name) else []
            elif "/" in name:
                p = os.path.join(ctx.photos, name)
                paths = [p] if os.path.isdir(p) else []
            else:
                paths = find_folders(name, [ctx.photos]) or find_folders(name, [ctx.home], 3)
            if not paths:
                log("note: folder %r not found, skipped" % name)
            for p in paths:
                real = os.path.realpath(p)
                if os.path.islink(p) or not inside(real, ctx.home) or real in (ctx.home, ctx.photos) \
                        or inside(ctx.photos, real) or inside(real, ctx.work):
                    log("note: %s is not a folder this script may change, skipped" % p)
                    continue
                overlap = [x for x in sort + backup if inside(real, x) or inside(x, real)]
                if overlap and not (out is backup and all(x in found and x != real and inside(x, real)
                                                          for x in overlap)):
                    continue
                out.append(real)
                if is_phone:
                    found.append(real)
    if phones is not None:
        phones.extend(found)
    return sort, backup


def resolve_compare(ctx, cfg, sources):
    out = []
    for name in cfg.compare_also:
        p = name if name.startswith("/") else os.path.join(ctx.home, name)
        if not os.path.isdir(p) or os.path.islink(p):
            log("note: %s not found, not compared" % p)
            continue
        real = os.path.realpath(p)
        if inside(real, ctx.photos) or inside(ctx.photos, real) or \
                any(inside(real, s) or inside(s, real) for s in sources) or inside(real, ctx.work):
            continue
        out.append(real)
    return out


def resolve_videos(ctx, cfg, sources):
    """The Videos folder that videos from sort folders go to (videos_split),
    or None: then they go next to the photos, as before 1.7."""
    if not cfg.videos_split:
        return None
    name = cfg.videos_folder
    p = name if name.startswith("/") else os.path.join(ctx.home, name)
    if not os.path.isdir(p) or os.path.islink(p):
        log("note: the Videos folder %s was not found: videos go next to the photos" % p)
        return None
    real = os.path.realpath(p)
    if inside(real, ctx.photos) or inside(ctx.photos, real) or inside(real, ctx.work) or \
            any(inside(real, s) or inside(s, real) for s in sources):
        log("note: %s can't take the videos (it overlaps Photos or a sort folder): "
            "videos go next to the photos" % p)
        return None
    return real


# --------------------------------------------------------------------------
# scan

def cmd_scan(args, cfg):
    ctx = setup(args, cfg)
    t0 = time.time()
    albums, albums_ok, album_note = {}, False, "album check switched off (check_albums = no)"
    if cfg.check_albums:
        try:
            albums, n_albums, calls = load_albums(cfg, args.user, ctx.photos)
            albums_ok = True
            album_note = "%d albums checked, %d photos in them" % (n_albums, len(albums))
        except ApiError as e:
            album_note = "albums could NOT be checked (%s); apply will refuse to run" % e
        log(album_note)
    other = load_other(cfg, cfg.names_from) if cfg.names_from and cfg.names_from != args.user else None
    with AsUser(ctx.pw):
        os.makedirs(ctx.work, exist_ok=True)
        try:
            with Lock(os.path.join(ctx.work, ".lock")):
                return scan_inner(args, cfg, ctx, albums, albums_ok, album_note, t0, other)
        finally:
            write_log(ctx)


def load_other(cfg, user):
    """names_from: (user, Library) with the dates of that user's event folders,
    read with that user's rights. Their scan cache is only read, never saved."""
    try:
        octx = setup(argparse.Namespace(user=user), cfg)
    except ConfigError as e:
        raise ConfigError("names_from = %s: %s" % (user, e))
    lib = Library(octx.photos, cfg)
    with AsUser(octx.pw):
        cache = Cache(os.path.join(octx.work, "cache.json"))
        for path, st in walk_files(octx.photos, [octx.work]):
            if kind_of(os.path.splitext(path)[1][1:].lower()) is not None:
                lib.add(Entry(path, cache.lookup(path, st)), events=True)
    lib.build_ranges()
    return user, lib


def resolve_keep(ctx, cfg):
    """keep_as_is: folders (inside the home folder) where nothing is changed."""
    out = []
    for name in cfg.keep_as_is:
        p = name if name.startswith("/") else os.path.join(ctx.home, name)
        if os.path.isdir(p) and not os.path.islink(p):
            out.append(os.path.realpath(p))
        else:
            log("note: keep_as_is folder %s not found" % p)
    return out


def scan_inner(args, cfg, ctx, albums, albums_ok, album_note, t0, other=None):
    phones = []
    sort_roots, backup_roots = resolve_sources(ctx, cfg, phones)
    keep_roots = resolve_keep(ctx, cfg)

    def clash(r):
        # a phone folder may sit inside a keep_as_is folder (her MobileBackup); nothing else may overlap one
        if r in phones:
            return any(inside(k, r) for k in keep_roots)
        return any(inside(r, k) or inside(k, r) for k in keep_roots)
    for r in sort_roots + backup_roots:
        if clash(r):
            log("note: %s overlaps a keep_as_is folder, skipped" % r)
    sort_roots = [r for r in sort_roots if not clash(r)]
    backup_roots = [r for r in backup_roots if not clash(r)]
    phones = [r for r in phones if r in sort_roots]
    compare_roots = resolve_compare(ctx, cfg, sort_roots + backup_roots)
    videos_root = resolve_videos(ctx, cfg, sort_roots + backup_roots) if sort_roots else None
    if videos_root and not any(inside(videos_root, r) for r in compare_roots):
        compare_roots.append(videos_root)  # a video already there counts as "already there"
    for r in sort_roots:
        log("%s %s" % ("phone folder: " if r in phones else "sort folder:  ", r))
    if phones:
        log("phone folders: only photos and videos in %s are sorted; the rest goes to the holding folder"
            % ", ".join(sorted(cfg.phone_sort)))
    for r in backup_roots:
        log("backup folder: %s" % r)
    for r in compare_roots:
        log("also compared: %s" % r)
    for r in keep_roots:
        log("kept as it is: %s" % r)
    if videos_root:
        log("videos go to:  %s (same event names as Photos, %s/<day>)" % (videos_root, cfg.raw_folder))
    if not sort_roots and not backup_roots:
        log("nothing to do: none of the folders was found")
    cache = Cache(os.path.join(ctx.work, "cache.json"))
    lib = Library(ctx.photos, cfg)
    lib.videos_root = videos_root
    lib.photo_tops = set(top_dirs(ctx.photos))
    for r in compare_roots:  # a Shared Space folder of that name counts as its photos too
        if r != videos_root:
            lib.photo_tops |= set(top_dirs(r))
    skip = sort_roots + backup_roots + [ctx.work]
    for root in [ctx.photos] + compare_roots:
        personal = root == ctx.photos
        for path, st in walk_files(root, skip):
            if kind_of(os.path.splitext(path)[1][1:].lower()) is None:
                continue
            entry = Entry(path, cache.lookup(path, st), personal)
            lib.add(entry, events=personal and not any(inside(path, k) for k in keep_roots))
            if videos_root and inside(path, videos_root):
                lib.note_video(entry)
    lib.build_ranges()
    log("your folders: %d photos and videos, %d folders with dates (%d files read, %d unreadable)"
        % (lib.count, len(lib.ranges), cache.parsed, cache.errors))

    places = Places(cfg, os.path.join(ctx.work, "places.json"))
    planner = Planner(cfg, lib, albums, cache, ctx.photos)
    planner.keep_roots = keep_roots
    for r in phones:
        planner.phone_sources.add(os.path.basename(r))
        around = [x for x in backup_roots + keep_roots if inside(r, x) and x != r]
        planner.phone_roots[r] = max(around, key=len) if around else None
        if any(inside(r, b) for b in backup_roots):
            planner.nested.append(r)
    if other is not None:
        planner.other_user, planner.other_lib = other
        log("names from %s: %d event folders with dates" % (other[0], len(other[1].ranges)))
    if videos_root:
        planner.videos_root = videos_root
        planner.video_tops = top_dirs(videos_root)
        if lib.video_ranges:
            log("video events without a Photos folder, by date: %d" % len(lib.video_ranges))
    names = {}
    for root in sort_roots:
        names[root] = os.path.basename(root)
        planner.run(root, "sort", names[root])
    planner.make_new_folders(places)
    for root in backup_roots:
        names[root] = os.path.basename(root)
        planner.run(root, "backup", names[root])
    planner.assign_names()
    cache.save()
    places.save()

    actions = sorted(planner.actions, key=lambda a: (a.mode != "sort", KIND_ORDER[a.kind], a.final_path()))
    plan = {
        "version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"),
        "user": args.user, "home": ctx.home, "photos": ctx.photos,
        "albums_checked": albums_ok, "album_note": album_note,
        "sort_roots": sort_roots, "backup_roots": backup_roots, "compare_roots": compare_roots,
        "videos_root": videos_root,
        "actions": [action_json(a) for a in actions if a.kind != "review"],
        "review": [action_json(a) for a in actions if a.kind == "review"],
    }
    tmp = os.path.join(ctx.work, PLAN_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(ctx.work, PLAN_NAME))
    write_csv(os.path.join(ctx.work, "plan.csv"), actions)
    stats = summarize(actions, planner, sort_roots, backup_roots, names)
    report = build_report(cfg, ctx, plan, actions, planner, stats, places, album_note,
                          time.time() - t0)
    with open(os.path.join(ctx.work, "report.html"), "w", encoding="utf-8") as f:
        f.write(report)
    for line in stats["lines"]:
        log(line)
    log("report: %s (scan took %d min)" % (os.path.join(ctx.work, "report.html"),
                                            round((time.time() - t0) / 60.0)))
    return 0


def action_json(a):
    e = a.entry
    out = {"kind": a.kind, "mode": a.mode, "source": a.source, "src": e.file,
           "size": e.rec["s"], "mtime": e.rec["m"], "reason": a.reason}
    if e.rec.get("d"):
        out["date"] = e.rec["d"]
    if a.kind in ("add", "new", "undated", "video"):
        out["dest"] = a.final_path()
    if a.match is not None:
        out["match"] = a.match.where()
    if a.kind == "upgrade":
        out["target"] = a.match.file
        out["target_size"] = a.match.rec["s"]
        out["target_mtime"] = a.match.rec["m"]
    if a.albums:
        out["albums"] = a.albums
    return out


def write_csv(path, actions):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["what", "folder", "file", "date", "size", "moves to / already in", "why"])
        for a in actions:
            other = a.final_path() if a.kind in ("add", "new", "undated", "video") else (
                a.match.where() if a.match is not None else "")
            w.writerow([a.kind, a.source, a.entry.file, a.entry.rec.get("d", ""), a.entry.rec["s"],
                        other, a.reason])


# --------------------------------------------------------------------------
# Report

KIND_TEXT = {
    "remove": "Already in your folders: removed here",
    "version": "Another version of a photo in your folder (edit, crop, second copy): yours stays",
    "upgrade": "Better copy: replaces the one in your folder",
    "add": "Not in your folders yet: moved into an existing folder",
    "new": "Not in your folders yet: moved into a new folder",
    "video": "Videos: into the Videos folder (same event name, RAW/day)",
    "undated": "No date: into an \"Undated\" folder",
    "junk": "Leftover files (Thumbs.db, sidecars): removed",
    "discard": "Named like discard in the settings (e.g. WhatsApp images): removed",
    "notcamera": "Old phone, not from the camera or a collage (screenshots, downloads, apps): to the holding folder",
    "held": "Held back for now (hold in the settings): left where it is",
    "review": "Please check: left where it is",
}


def summarize(actions, planner, sort_roots, backup_roots, names):
    per = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for a in actions:
        c = per[a.source]["held" if a.kind == "review" and a.reason.startswith("held back") else a.kind]
        c[0] += 1
        c[1] += a.entry.rec["s"]
    lines = []
    for root in sort_roots + backup_roots:
        src = names[root]
        k = per[src]
        bits = []
        for kind in ("remove", "upgrade", "version", "add", "new", "video", "undated", "junk", "discard", "notcamera",
                     "held", "review"):
            if k[kind][0]:
                bits.append("%d %s" % (k[kind][0], {"remove": "already there", "upgrade": "better copies",
                                                     "notcamera": "not camera or collage (to holding)",
                                                     "held": "held back (hold)",
                                                     "version": "other versions (yours stays)",
                                                     "add": "added to folders", "new": "into new folders",
                                                     "video": "videos into the Videos folder",
                                                     "undated": "undated", "junk": "leftover files",
                                                     "discard": "discarded (discard)",
                                                     "review": "to check"}[kind]))
        if planner.kept.get(src):
            bits.append("%d not in your folders (left alone)" % planner.kept[src])
        if planner.phone_twins.get(src):
            bits.append("%d of those filed also in the current phone's backup (stays)" % planner.phone_twins[src])
        if root in backup_roots:
            bits = [b.replace("to check", "unclear (left alone)") for b in bits]
        lines.append("%s: %s" % (src, ", ".join(bits) if bits else "nothing to do"))
    return {"per": per, "lines": lines}


def exif_preview(path):
    """The small preview a camera stores inside a JPEG (EXIF), marked with the
    photo's orientation so the browser shows it upright. For photos outside
    Photos, which Synology Photos has no thumbnails for."""
    try:
        with open(path, "rb") as f:
            if f.read(2) != b"\xff\xd8":
                return b""
            for _ in range(64):
                head = f.read(4)
                if len(head) < 4 or head[0] != 0xFF or head[1] in (0xD9, 0xDA):
                    return b""
                size = struct.unpack(">H", head[2:4])[0] - 2
                if size < 0:
                    return b""
                if head[1] != 0xE1:
                    f.seek(size, 1)
                    continue
                seg = f.read(size)
                if seg[:6] != b"Exif\0\0":
                    continue
                t = tiff_from_bytes(seg[6:])
                ifd0, nxt = t.ifd(t.ifd0)
                o = t.ints(ifd0[0x112]) if 0x112 in ifd0 else []
                ifd1 = t.ifd(nxt)[0] if nxt else {}
                if 0x201 in ifd1 and 0x202 in ifd1:
                    off, ln = t.ints(ifd1[0x201]), t.ints(ifd1[0x202])
                    if off and ln and 0 < ln[0] <= 256 * 1024:
                        data = t.get(off[0], ln[0])
                        if data[:2] == b"\xff\xd8" and len(data) == ln[0]:
                            return with_orientation(data, o[0] if o else 1)
                return b""
    except (OSError, ValueError, struct.error, IndexError):
        pass
    return b""


def with_orientation(jpeg, o):
    """The JPEG with an EXIF orientation tag (2-8) added after its start."""
    if not 2 <= o <= 8:
        return jpeg
    tiff = (b"MM\0*" + struct.pack(">I", 8) + struct.pack(">H", 1)
            + struct.pack(">HHIHH", 0x112, 3, 1, o, 0) + struct.pack(">I", 0))
    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(tiff) + 8) + b"Exif\0\0" + tiff + jpeg[2:]


class Thumbs(object):
    def __init__(self, budget):
        self.budget = budget
        self.used = 0
        self.cache = {}

    def src(self, path):
        if path in self.cache:
            return self.cache[path]
        uri = ""
        if self.used < self.budget:
            base = os.path.join(os.path.dirname(path), "@eaDir", os.path.basename(path))
            for name in THUMB_NAMES:
                p = os.path.join(base, name)
                try:
                    st = os.lstat(p)
                    if stat.S_ISREG(st.st_mode) and st.st_size <= MAX_THUMB_BYTES:
                        with open(p, "rb") as f:
                            data = f.read(MAX_THUMB_BYTES)
                        if data.startswith(b"\xff\xd8"):
                            uri = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
                            self.used += 1
                            break
                except OSError:
                    continue
            if not uri and os.path.splitext(path)[1][1:].lower() in JPEG_EXT:
                data = exif_preview(path)
                if data:
                    uri = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
                    self.used += 1
        self.cache[path] = uri
        return uri


CSS = """
body{margin:0;background:#f4f1ec;color:#222;font:15px/1.45 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 60px}
h1{font:600 26px Georgia,serif;margin:0 0 4px}
h2{font-size:19px;margin:34px 0 8px;padding-top:8px;border-top:1px solid #ddd6cc}
h3{font-size:15px;margin:18px 0 6px}
.muted{color:#6b665f}.warn{background:#fff3cd;border:1px solid #e8d48a;padding:10px 12px;border-radius:8px;margin:10px 0}
table.sum{border-collapse:collapse;margin:10px 0;background:#fff;border-radius:8px}
table.sum td,table.sum th{padding:6px 12px;border-bottom:1px solid #eee;text-align:left}
table.sum td.n{text-align:right;font-variant-numeric:tabular-nums}
.grid{display:flex;flex-wrap:wrap;gap:10px}
.card{background:#fff;border-radius:8px;padding:8px;width:220px;box-sizing:border-box;font-size:12px;word-break:break-all}
.pair{display:flex;gap:6px}.pair>div{flex:1;min-width:0}
.card img{width:100%;height:120px;object-fit:cover;border-radius:5px;background:#e9e4dc;display:block}
.noimg{width:100%;height:120px;border-radius:5px;background:#e9e4dc;display:flex;align-items:center;justify-content:center;color:#8a847a}
.lbl{font-weight:600;color:#555;margin-top:4px}
details{background:#fff;border-radius:8px;padding:8px 12px;margin:6px 0}
summary{cursor:pointer}
ul.files{margin:6px 0;padding-left:18px;font-size:12px;word-break:break-all}
code{font-size:12px;background:#ece7df;padding:1px 4px;border-radius:4px}
table.vids{border-collapse:collapse;width:100%;background:#fff;border-radius:8px;font-size:13px;margin:6px 0}
table.vids th,table.vids td{padding:5px 8px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
table.vids th{font-weight:600;color:#555}table.vids td.f{overflow-wrap:anywhere}
table.vids td.n{text-align:right;white-space:nowrap}
.wide{overflow-x:auto}.card{max-width:100%}
@media (max-width:600px){table.sum td,table.sum th{padding:5px 6px;font-size:13px}.card{width:calc(50% - 5px)}}
"""


REVIEW_HEADINGS = (
    ("held back", "Held back for now (hold in the settings)"),
    ("in album", "In one of your albums (removing would take it out of the album)"),
    ("better copy, but", "Better copy, but in one of your albums"),
    ("your folder has an edited", "Larger original of a copy you edited, cropped or converted"),
    ("your folder copy looks cropped", "Larger original of a copy you edited, cropped or converted"),
    ("your folder copy is a different format", "Larger original of a copy you edited, cropped or converted"),
    ("your folder copy is turned", "Larger copy, but turned differently from yours"),
    ("your copy in", "Larger copy, but yours is in a folder kept as it is (keep_as_is)"),
    ("same camera and second", "Same camera and same second: maybe another burst frame"),
    ("another photo from the same second", "Same camera and same second: maybe another burst frame"),
    ("several photos taken", "Same camera and same second: maybe another burst frame"),
    ("fits more than one folder", "Fits the dates of more than one folder"),
    ("same size in pixels", "Same size in pixels, but a much bigger file"),
    ("same recording as the clip", "Same video as a clip in your Videos folder, but this copy is larger"),
    ("the copy it matches", "Matches a photo that is being sorted in this run"),
    ("this is a cropped version", "A cropped version of a photo in your folder"),
    ("not a photo or video", "Not a photo or video"),
)


def review_heading(reason):
    for start, heading in REVIEW_HEADINGS:
        if reason.startswith(start):
            return heading
    return reason


def build_report(cfg, ctx, plan, actions, planner, stats, places, album_note, seconds):
    e = html.escape
    thumbs = Thumbs(cfg.report_thumbnails)

    def rel(path):
        if inside(path, ctx.photos):
            return "Photos/" + os.path.relpath(path, ctx.photos) if path != ctx.photos else "Photos"
        if inside(path, ctx.home):
            return os.path.relpath(path, ctx.home)
        return path

    def img(path):
        uri = thumbs.src(path) if path else ""
        if uri:
            return '<img src="%s" alt="">' % uri
        return '<div class="noimg">no preview</div>'

    def dims(rec):
        return "%dx%d" % (rec["w"], rec["h"]) if rec.get("w") and rec.get("h") else "size unknown"

    def pair_card(a, left="This copy", right="Your folder"):
        s = a.entry
        out = ['<div class="card" style="width:340px"><div class="pair"><div>%s<div class="lbl">%s</div>'
               '%s<br>%s · %s</div>' % (img(s.file), e(left), e(os.path.basename(s.file)), dims(s.rec),
                                        human(s.rec["s"]))]
        if a.match is not None:
            c = a.match
            out.append('<div>%s<div class="lbl">%s</div>%s<br>%s · %s</div>'
                       % (img(c.file), e(right), e(rel(c.where())), dims(c.rec), human(c.rec["s"])))
        out.append('</div><div style="margin-top:6px">%s<br><span class="muted">%s · %s</span></div></div>'
                   % (e(a.reason), e(rel(s.file)), e(s.rec.get("d", ""))))
        return "".join(out)

    def small_card(a):
        s = a.entry
        return ('<div class="card">%s<div style="margin-top:4px">%s</div><span class="muted">%s</span></div>'
                % (img(s.file), e(os.path.basename(s.file)), e((s.rec.get("d") or "")[:16])))

    parts = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             '<title>Photo cleanup report</title><style>%s</style></head><body><main>' % CSS]
    parts.append("<h1>Photo cleanup: what would change</h1>")
    parts.append('<p class="muted">Scan of %s for %s · %s · %d min. Nothing has been changed yet.</p>'
                 % (e(plan["created"].replace("T", " ")), e(plan["user"]), e(album_note),
                    round(seconds / 60.0)))
    if not plan["albums_checked"] and cfg.check_albums:
        parts.append('<div class="warn">Albums could not be checked, so <b>apply</b> will refuse to run. '
                     'Run the scan as root (Task Scheduler, user root).</div>')
    if places.failed:
        parts.append('<div class="warn">Place names were not available (%s). New folders are named by '
                     'date only; run the scan again later to get names.</div>' % e(places.failed))

    # summary table
    parts.append('<div class="wide"><table class="sum"><tr><th>Folder</th><th>What happens</th><th>Files</th><th>Size</th></tr>')
    for root in plan["sort_roots"] + plan["backup_roots"]:
        src = os.path.basename(root)
        k = stats["per"][src]
        first = True
        for kind in ("remove", "upgrade", "version", "add", "new", "video", "undated", "junk", "discard", "notcamera",
                     "held", "review"):
            if not k[kind][0]:
                continue
            text = KIND_TEXT[kind]
            if kind == "review" and root in plan["backup_roots"]:
                text = "Unclear: left alone (nothing to do)"
            parts.append('<tr><td>%s</td><td>%s</td><td class="n">%d</td><td class="n">%s</td></tr>'
                         % (e(rel(root)) if first else "", e(text), k[kind][0], human(k[kind][1])))
            first = False
        if planner.kept.get(src):
            parts.append('<tr><td>%s</td><td>Not in your folders: left alone</td><td class="n">%d</td>'
                         '<td></td></tr>' % (e(rel(root)) if first else "", planner.kept[src]))
    parts.append("</table></div>")
    freed = sum(a.entry.rec["s"] for a in actions if a.kind in ("remove", "junk", "discard", "upgrade", "version",
                                                                "notcamera"))
    parts.append('<p>Removed files go to <code>%s/holding/</code> (outside Photos), about %s. '
                 'Nothing is deleted; you delete that folder yourself later.</p>'
                 % (e(cfg.work_folder), human(freed)))

    by_kind = defaultdict(list)
    unclear = []
    for a in actions:
        if a.kind == "review" and a.mode == "backup":
            unclear.append(a)  # stays in the backup folder: nothing to decide
        else:
            by_kind[a.kind].append(a)

    if by_kind["review"]:
        parts.append("<h2>Please check (%d): left in %s</h2>" % (
            len(by_kind["review"]), e(", ".join(sorted({a.source for a in by_kind["review"]})))))
        parts.append('<p class="muted">Move or delete these yourself in File Station or Synology Photos, '
                     'or leave them. Run the scan again afterwards.</p>')
        reasons = defaultdict(list)
        for a in by_kind["review"]:
            reasons[review_heading(a.reason)].append(a)
        for reason, items in sorted(reasons.items(), key=lambda x: -len(x[1])):
            parts.append("<h3>%s (%d)</h3><div class=\"grid\">" % (e(reason), len(items)))
            parts.extend(pair_card(a) for a in items[:200])
            parts.append("</div>")
            if len(items) > 200:
                parts.append('<p class="muted">… and %d more (see plan.csv)</p>' % (len(items) - 200))

    if by_kind["version"]:
        parts.append("<h2>Other versions of photos in your folders (%d): yours stays</h2>" % len(by_kind["version"]))
        parts.append('<p class="muted">Same camera, same second as a photo in your folder, but not the same file '
                     'and not a clearly better copy: an edit or crop made on the phone, a re-saved copy, or a '
                     'second version from a camera app (e.g. a selfie app). Your folder\'s version stays; these go '
                     'to <code>%s/holding/&lt;run&gt;/versions/</code>, where you can still get them back '
                     '(same_moment = holding in the settings).</p><div class="grid">' % e(cfg.work_folder))
        parts.extend(pair_card(a, "Goes to holding", "Stays in your folder") for a in by_kind["version"][:300])
        parts.append("</div>")
        if len(by_kind["version"]) > 300:
            parts.append('<p class="muted">… and %d more (see plan.csv)</p>' % (len(by_kind["version"]) - 300))

    if by_kind["upgrade"]:
        parts.append("<h2>Better copies (%d): replace the copy in your folder</h2>" % len(by_kind["upgrade"]))
        parts.append('<p class="muted">Same name, same place, so albums keep the photo. '
                     'The old version goes to the holding folder.</p><div class="grid">')
        parts.extend(pair_card(a, "Better copy", "Replaced") for a in by_kind["upgrade"][:300])
        parts.append("</div>")

    def folder_section(title, items, note):
        folders = OrderedDict()
        for a in sorted(items, key=lambda x: (x.final_path(), x.entry.rec.get("d", ""))):
            folders.setdefault(os.path.dirname(a.final_path()), []).append(a)
        parts.append("<h2>%s (%d files, %d folders)</h2><p class=\"muted\">%s</p>"
                     % (e(title), len(items), len(folders), e(note)))
        for folder, group in folders.items():
            ds = sorted(a.entry.rec.get("d", "")[:10] for a in group)
            span = ds[0] if ds[0] == ds[-1] else "%s to %s" % (ds[0], ds[-1])
            own = planner.lib.ranges.get(folder)
            if own:
                span += " (your photos there: %s to %s)" % (own[0].isoformat(), own[1].isoformat())
            if group[0].reason.startswith("scan from"):
                span = "scans; the dates shown are when they were scanned or saved: " + span
            parts.append("<h3>%s <span class=\"muted\">· %d · %s</span></h3><div class=\"grid\">"
                         % (e(rel(folder)), len(group), e(span)))
            step = max(1, len(group) // 6)
            parts.extend(small_card(a) for a in group[::step][:6])
            parts.append("</div>")
            if len(group) > 6:
                parts.append("<details><summary>all %d files</summary><ul class=\"files\">%s</ul></details>"
                             % (len(group), "".join("<li>%s</li>" % e(rel(a.entry.file)) for a in group)))

    if by_kind["add"]:
        folder_section("Not in your folders yet: moved into existing folders", by_kind["add"],
                       "Different photos, not duplicates. Each heading is one of your folders; the photos "
                       "under it would move there because their dates (or, for scans, their names) match it.")
    if by_kind["new"]:
        folder_section("Not in your folders yet: moved into new folders", by_kind["new"],
                       "Different photos, not duplicates. Each heading is a folder that would be created; "
                       "the photos under it would move there. Named by date and place (GPS), scans by the "
                       "year and title in their file names. Rename them as you like afterwards "
                       "in File Station; albums are not affected.")
    if by_kind["undated"]:
        folder_section("No date", by_kind["undated"], "Neither the file nor its name says when it was taken.")
    if by_kind["video"]:
        vroot = plan.get("videos_root") or ""
        events = OrderedDict()
        for a in sorted(by_kind["video"], key=lambda x: x.final_path()):
            r = os.path.relpath(a.final_path(), vroot) if vroot and inside(a.final_path(), vroot) else a.final_path()
            events.setdefault(r.split("/")[0], []).append(a)
        parts.append("<h2>Videos: into the Videos folder (%d files, %d events)</h2>" % (
            len(by_kind["video"]), len(events)))
        parts.append('<p class="muted">Different videos, not duplicates. Photos in Photos, videos in Videos, '
                     'under the same event name: each goes into <code>Videos/&lt;event&gt;/%s/&lt;day&gt;/</code> '
                     'and gets its recording date and time as its name when its name or the clip says it '
                     '(like videotidy). Where no photos were taken that day, the event is found by date in '
                     'the Videos folder.</p>' % e(cfg.raw_folder))
        for ev, items in events.items():
            ev_path = os.path.join(vroot, ev)
            photos_twin = os.path.join(ctx.photos, ev)
            notes = ["new event in Videos" if not os.path.isdir(ev_path) else "event exists in Videos"]
            if os.path.isdir(photos_twin):
                notes.append("Photos folder of the same name exists")
            elif any(a2.kind == "new" and os.path.dirname(a2.final_path()) == photos_twin for a2 in by_kind["new"]):
                notes.append("its photos go into a new Photos folder of the same name")
            parts.append("<h3>Videos/%s <span class=\"muted\">· %d · %s</span></h3>" % (
                e(ev), len(items), e("; ".join(notes))))
            parts.append('<div class="wide"><table class="vids"><tr><th>Now</th><th>Recorded</th>'
                         '<th>New place in the event</th><th>Size</th></tr>')
            for a in items:
                parts.append('<tr><td class="f">%s</td><td>%s</td><td class="f">%s</td><td class="n">%s</td></tr>' % (
                    e(rel(a.entry.file)), e((a.entry.rec.get("d") or "")[:16]),
                    e(os.path.relpath(a.final_path(), ev_path)), human(a.entry.rec["s"])))
            parts.append("</table></div>")

    if by_kind["remove"]:
        parts.append("<h2>Already in your folders (%d): duplicates, removed here</h2>" % len(by_kind["remove"]))
        parts.append('<p class="muted">Grouped by the folder that keeps the photo. Identical = same file, '
                     'byte for byte. "Same photo" = same camera and same moment, and your copy has at '
                     'least as many pixels.</p>')
        where = OrderedDict()
        for a in sorted(by_kind["remove"], key=lambda x: (x.mode != "sort", x.match.where() if x.match else "")):
            key = (a.source, os.path.dirname(a.match.where()) if a.match is not None else "")
            where.setdefault(key, []).append(a)
        for (source, folder), group in where.items():
            same = [a for a in group if a.reason.startswith("same photo")]
            ident = [a for a in group if not a.reason.startswith("same photo")]
            cards = "".join(pair_card(a, "Removed here", "Kept") for a in same[:8])
            cards += "".join(small_card(a) for a in ident[:max(0, 4 - len(same))])
            parts.append("<details><summary><b>%s</b> → kept in %s · %d%s</summary><div class=\"grid\" "
                         "style=\"margin-top:8px\">%s</div><ul class=\"files\">%s</ul></details>"
                         % (e(source), e(rel(folder)), len(group),
                            (" (%d same photo, not identical: compare side by side)" % len(same)) if same else "",
                            cards, "".join("<li>%s</li>" % e(rel(a.entry.file)) for a in group)))

    if unclear:
        parts.append("<h2>Unclear in %s (%d): left alone</h2>" % (
            e(", ".join(sorted({a.source for a in unclear}))), len(unclear)))
        parts.append('<p class="muted">Nothing to do: these simply stay where they are, like the other '
                     'photos that are not in your folders.</p><details><summary>show them</summary>'
                     '<div class="grid" style="margin-top:8px">%s</div></details>'
                     % "".join(pair_card(a) for a in unclear[:100]))

    if by_kind["junk"]:
        parts.append("<h2>Leftover files (%d)</h2><ul class=\"files\">%s</ul>" % (
            len(by_kind["junk"]), "".join("<li>%s</li>" % e(rel(a.entry.file)) for a in by_kind["junk"])))
    if by_kind["notcamera"]:
        folders = OrderedDict()
        for a in sorted(by_kind["notcamera"], key=lambda x: x.entry.file):
            folders.setdefault(a.reason, []).append(a)
        parts.append("<h2>Old phone, not from the camera or a collage (%d): to the holding folder</h2>"
                     % len(by_kind["notcamera"]))
        parts.append('<p class="muted">Screenshots, downloads, app and messenger folders of the old phone. They go '
                     'to <code>%s/holding/&lt;run&gt;/notcamera/</code>, not into your folders. A photo of these '
                     'that is in an album is sorted like a camera photo instead (phone_sort in the '
                     'settings).</p>' % e(cfg.work_folder))
        for reason, items in folders.items():
            size = sum(a.entry.rec["s"] for a in items)
            parts.append("<details><summary><b>%s</b> · %d · %s</summary><div class=\"grid\" style=\"margin-top:8px\">"
                         "%s</div><ul class=\"files\">%s</ul></details>"
                         % (e(reason), len(items), human(size), "".join(small_card(a) for a in items[:6]),
                            "".join("<li>%s</li>" % e(rel(a.entry.file)) for a in items[:500])))
    if by_kind["discard"]:
        parts.append("<h2>Named like discard (%d)</h2><ul class=\"files\">%s</ul>" % (
            len(by_kind["discard"]), "".join("<li>%s</li>" % e(rel(a.entry.file)) for a in by_kind["discard"])))

    parts.append("<h2>Next step</h2><p>If this looks right: first <code>apply --test</code> (one change "
                 "of each kind), check in Synology Photos (and File Station for a video), then "
                 "<code>apply</code>. <code>undo</code> reverses the last apply. Full list: "
                 "<code>%s/plan.csv</code>.</p>" % e(cfg.work_folder))
    if thumbs.used >= thumbs.budget:
        parts.append('<p class="muted">Only the first %d previews are shown.</p>' % thumbs.budget)
    parts.append("</main></body></html>")
    return "".join(parts)


# --------------------------------------------------------------------------
# apply / undo

class Journal(object):
    def __init__(self, work):
        """A new journal with its own run id (never shared with another run)."""
        base = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        for k in range(1, 1000):
            self.run_id = base if k == 1 else "%s-%d" % (base, k)
            self.path = os.path.join(work, "journal-%s.jsonl" % self.run_id)
            if os.path.lexists(os.path.join(work, "holding", self.run_id)) or \
                    glob.glob(os.path.join(work, "journal-%s.*" % self.run_id)):
                continue
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
                break
            except FileExistsError:
                continue
        else:
            raise ConfigError("can't create an undo journal in %s" % work)
        self.f = os.fdopen(fd, "w", encoding="utf-8")
        self.count = 0

    def write(self, **op):
        self.f.write(json.dumps(op, ensure_ascii=False) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())
        self.count += 1

    def close(self):
        self.f.close()


def move(src, dst):
    try:
        os.rename(src, dst)
    except OSError as err:
        if err.errno != errno.EXDEV:
            raise
        shutil.move(src, dst)


def makedirs_logged(path, journal, limit_root):
    """Create path (and missing parents inside limit_root); journal each one."""
    missing = []
    p = path
    while not os.path.isdir(p) and inside(p, limit_root) and p != limit_root:
        missing.append(p)
        p = os.path.dirname(p)
    for d in reversed(missing):
        os.mkdir(d)
        if journal is not None:
            journal.write(op="mkdir", path=d)


def unchanged(path, size, mtime):
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_size == size and int(st.st_mtime) == mtime


def holding_path(holding, ctx, path, part="removed"):
    """holding/<run>/<part>/<path relative to the home folder>"""
    if inside(path, ctx.home):
        return os.path.join(holding, part, os.path.relpath(path, ctx.home))
    return os.path.join(holding, part, "other", path.lstrip("/"))


def cmd_apply(args, cfg):
    ctx = setup(args, cfg)
    with AsUser(ctx.pw):
        if not os.path.isdir(ctx.work):
            raise ConfigError("no scan yet: run 'scan' first")
        try:
            with Lock(os.path.join(ctx.work, ".lock")):
                return apply_inner(args, cfg, ctx)
        finally:
            write_log(ctx)


def apply_inner(args, cfg, ctx):
    try:
        with open(os.path.join(ctx.work, PLAN_NAME), encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        raise ConfigError("no usable plan: run 'scan' first")
    if plan.get("user") != args.user or plan.get("home") != ctx.home:
        raise ConfigError("the plan was made for another user: run 'scan' again")
    if cfg.check_albums and not plan.get("albums_checked"):
        raise ConfigError("the scan could not check albums; run the scan as root first")
    actions = plan["actions"]
    for a in actions:
        a["_roots"] = plan.get("compare_roots") or []
        a["_videos"] = plan.get("videos_root") or ""
    if args.test:
        seen, picked = set(), []
        for a in actions:
            key = (a["mode"], a["kind"], bool(a.get("albums")))
            if key not in seen:
                seen.add(key)
                picked.append(a)
        actions = picked
    journal = Journal(ctx.work)
    holding = os.path.join(ctx.work, "holding", journal.run_id)
    log("apply%s: %d changes from the scan of %s; removed files go to %s"
        % (" --test" if args.test else "", len(actions), plan["created"], holding))
    done, skipped = defaultdict(int), defaultdict(int)
    try:
        for a in actions:
            try:
                result = apply_one(a, ctx, holding, journal)
            except OSError as err:
                result = "error: %s" % err
            if result == "ok":
                done[a["kind"]] += 1
                if args.test:
                    log("  test %-8s %s%s" % (a["kind"], a["src"],
                                              " -> " + (a.get("dest") or a.get("target") or "")
                                              if a["kind"] in ("add", "new", "undated", "video", "upgrade")
                                              else ""))
            else:
                skipped[result] += 1
                if result.startswith("error") or len(LOG_LINES) < 2000:
                    log("  skipped %s: %s" % (a["src"], result))
        if not args.test:
            for root in plan.get("sort_roots", []):
                finish_source(root, ctx, holding, journal)
    finally:
        journal.close()
    if journal.count == 0:
        os.remove(journal.path)
    log("done: %s" % (", ".join("%d %s" % (n, k) for k, n in sorted(done.items())) or "nothing changed"))
    if skipped:
        log("skipped: %s" % ", ".join("%d %s" % (n, k) for k, n in sorted(skipped.items())))
    if args.test and journal.count:
        log("test run finished: check these in Synology Photos; 'undo' reverses them")
    return 0


def plan_roots(a):
    return a.get("_roots") or []


def apply_one(a, ctx, holding, journal):
    src = a["src"]
    if not unchanged(src, a["size"], a["mtime"]):
        return "already done" if not os.path.lexists(src) else "changed since the scan"
    if not inside(src, ctx.home):
        return "outside the home folder"
    kind = a["kind"]
    if kind in ("remove", "junk", "discard", "version", "notcamera"):
        dst = holding_path(holding, ctx, src, {"version": "versions", "notcamera": "notcamera"}.get(kind, "removed"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        move(src, dst)
        journal.write(op="move", src=src, dst=dst)
        return "ok"
    if kind in ("add", "new", "undated", "video"):
        dest = a["dest"]
        root = a.get("_videos") if kind == "video" else ctx.photos
        if not root or not inside(dest, root):
            return "destination outside %s" % ("the Videos folder" if kind == "video" else "Photos")
        folder = os.path.dirname(dest)
        makedirs_logged(folder, journal, root)
        names = {n.lower() for n in os.listdir(folder)}
        name = os.path.basename(dest)
        if name.lower() in names:
            name = unique_name(name, names)
        dst = os.path.join(folder, name)
        move(src, dst)
        journal.write(op="move", src=src, dst=dst)
        return "ok"
    if kind == "upgrade":
        target = a["target"]
        if not unchanged(target, a["target_size"], a["target_mtime"]):
            return "your folder copy changed since the scan"
        if not any(inside(target, r) for r in [ctx.photos] + plan_roots(a)):
            return "your folder copy is outside the compared folders"
        backup = holding_path(holding, ctx, target, "replaced")
        os.makedirs(os.path.dirname(backup), exist_ok=True)
        shutil.copy2(target, backup)
        # journal first: if writing fails halfway, undo still restores the old version
        journal.write(op="replace", target=target, backup=backup)
        write_into(src, target)
        dst = holding_path(holding, ctx, src)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        move(src, dst)
        journal.write(op="move", src=src, dst=dst)
        return "ok"
    return "unknown change %r" % kind


def write_into(source, target):
    """Replace target's content in place (same file, same name), so Synology
    Photos keeps it as the same photo."""
    with open(source, "rb") as fi, open(target, "r+b") as fo:
        shutil.copyfileobj(fi, fo, 1 << 20)
        fo.truncate()
        fo.flush()
        os.fsync(fo.fileno())


def finish_source(root, ctx, holding, journal):
    """Move a sort folder to the holding folder once no files are left in it."""
    if not os.path.isdir(root):
        return
    left = sum(1 for _ in walk_files(root, include_all=True))
    if left:
        log("%s: %d files left (see 'Please check' in the report); folder kept" % (root, left))
        return
    dst = holding_path(holding, ctx, root, "emptied")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    move(root, dst)
    journal.write(op="move", src=root, dst=dst)
    log("%s is empty now and was moved to the holding folder" % root)


def journal_order(path):
    """Oldest first: journal-20260928-101500.jsonl, then ...-101500-2.jsonl, ..."""
    m = re.match(r"journal-(\d{8}-\d{6})(?:-(\d+))?\.jsonl$", os.path.basename(path))
    return (m.group(1), int(m.group(2) or 1)) if m else (os.path.basename(path), 0)


def cmd_putback(args, cfg):
    ctx = setup(args, cfg)
    with AsUser(ctx.pw):
        if not os.path.isdir(ctx.work):
            raise ConfigError("nothing to put back: no %s folder" % cfg.work_folder)
        try:
            with Lock(os.path.join(ctx.work, ".lock")):
                return putback_inner(args, cfg, ctx)
        finally:
            write_log(ctx)


def putback_inner(args, cfg, ctx):
    """Files from a backup folder (MobileBackup) in holding/<run>/removed/
    that are not clearly in your folders go back to where they were: a second
    version of a phone photo, an enhanced copy, or a copy matched by camera
    and second alone. Identical copies (also one left in the backup folder)
    and clear copies of a photo in your folders stay in the holding folder."""
    sort_roots, backup_roots = resolve_sources(ctx, cfg)
    if not backup_roots:
        log("nothing to do: no backup folder found")
        return 0
    phones = [os.path.realpath(p) if os.path.isdir(p) else p for p in phone_paths(ctx, cfg)]
    compare_roots = resolve_compare(ctx, cfg, sort_roots + backup_roots)
    cache = Cache(os.path.join(ctx.work, "cache.json"))
    lib = Library(ctx.photos, cfg)
    backup_files = Library(ctx.photos, cfg)
    skip = sort_roots + backup_roots + [ctx.work]
    for root in [ctx.photos] + compare_roots:
        for path, st in walk_files(root, skip):
            if kind_of(os.path.splitext(path)[1][1:].lower()) is not None:
                lib.add(Entry(path, cache.lookup(path, st), root == ctx.photos))
    for root in backup_roots:
        for path, st in walk_files(root, [ctx.work]):
            if kind_of(os.path.splitext(path)[1][1:].lower()) is not None:
                backup_files.add(Entry(path, cache.lookup(path, st), False))
    holding = os.path.join(ctx.work, "holding")
    back, stay, blocked = [], 0, []
    for run in sorted(os.listdir(holding)) if os.path.isdir(holding) else []:
        removed = os.path.join(holding, run, "removed")
        if not os.path.isdir(removed) or os.path.islink(removed):
            continue
        for path, st in walk_files(removed, include_all=True):
            if kind_of(os.path.splitext(path)[1][1:].lower()) is None:
                continue
            rel = os.path.relpath(path, removed)
            orig = "/" + rel[len("other/"):] if rel.startswith("other/") else os.path.join(ctx.home, rel)
            if not any(inside(orig, r) for r in backup_roots):
                continue
            if any(inside(orig, r) for r in phones):
                continue                     # an old phone's folder, sorted out: nothing goes back (1.8.0)
            e = Entry(path, cache.lookup(path, st), False)
            if lib.exact(e) or backup_files.exact(e):
                stay += 1
                continue
            key = shot_key(e.rec)
            if key and any(clearly_same(e, c) for c in lib.by_shot.get(key, [])):
                stay += 1
                continue
            if os.path.lexists(orig):
                blocked.append(orig)
                continue
            back.append((path, orig, e))
    cache.save()
    if args.test:
        back = back[:1]
    log("putback%s: %d backup files to put back, %d stay in the holding folder (clearly in your folders or an "
        "identical copy)" % (" --test" if args.test else "", len(back), stay))
    for orig in blocked:
        log("  left in holding: a file named %s is back in its place" % rel_home(orig, ctx))
    if not back:
        return 0
    journal = Journal(ctx.work)
    done = 0
    try:
        for path, orig, e in back:
            try:
                root = next(r for r in backup_roots if inside(orig, r))
                makedirs_logged(os.path.dirname(orig), journal, root)
                move(path, orig)
                journal.write(op="move", src=path, dst=orig)
                done += 1
                log("  back: %s" % rel_home(orig, ctx))
            except OSError as err:
                log("  not put back %s: %s" % (rel_home(orig, ctx), err))
    finally:
        journal.close()
    if journal.count == 0:
        os.remove(journal.path)
    log("done: %d put back into %s; 'undo' reverses it" % (
        done, ", ".join(os.path.basename(r) for r in backup_roots)))
    return 0


def video_sidecar(name):
    """Samsung's HDR10+ data next to a clip (20241009_124657_mp4.HDP): no photo."""
    return name.lower().endswith("_mp4.hdp")


def discard_match(name, cfg):
    """Is the file named like one of the discard patterns (case ignored)?"""
    n = name.lower()
    return any(fnmatch.fnmatch(n, p.lower()) for p in cfg.discard)


def empty_tree(d):
    """True if no file is left in d or below (Synology's @eaDir thumbnails don't count)."""
    if not os.path.isdir(d) or os.path.islink(d):
        return False
    for _root, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if x != "@eaDir"]
        if files:
            return False
    return True


def cmd_discard(args, cfg):
    ctx = setup(args, cfg)
    if not cfg.discard:
        raise ConfigError("discard is empty in the settings: nothing to look for")
    albums = {}
    if cfg.check_albums:
        albums, n_albums, _ = load_albums(cfg, args.user, ctx.photos)    # can't check: stop (ApiError)
        log("%d albums checked, %d photos in them" % (n_albums, len(albums)))
    with AsUser(ctx.pw):
        os.makedirs(ctx.work, exist_ok=True)
        try:
            with Lock(os.path.join(ctx.work, ".lock")):
                return discard_inner(args, cfg, ctx, albums)
        finally:
            write_log(ctx)


def discard_inner(args, cfg, ctx, albums):
    """Photos and videos in Photos named like discard go to holding/<run>/removed/; a folder left
    without files goes to holding/<run>/emptied/. Not touched: keep_as_is and backup folders (only
    counted) and photos in an album (listed)."""
    keep_roots = resolve_keep(ctx, cfg)
    _sort, backup_roots = resolve_sources(ctx, cfg)
    hands_off = keep_roots + [r for r in backup_roots if inside(r, ctx.photos)]
    found, in_album, left_alone = [], [], 0
    for path, st in walk_files(ctx.photos, [ctx.work]):
        name = os.path.basename(path)
        if kind_of(os.path.splitext(name)[1][1:].lower()) is None or not discard_match(name, cfg):
            continue
        if any(inside(path, r) for r in hands_off):
            left_alone += 1
        elif albums.get(path):
            in_album.append((path, albums[path]))
        else:
            found.append((path, st))
    per_folder = defaultdict(int)
    for path, _st in found:
        per_folder[os.path.relpath(os.path.dirname(path), ctx.home)] += 1
    log("discard%s: %d files in Photos named like %s" % (" --test" if args.test else "", len(found),
                                                          ", ".join(cfg.discard)))
    for folder, n in sorted(per_folder.items()):
        log("  %5d  %s" % (n, folder))
    if left_alone:
        log("  %d more in %s: left as they are" % (left_alone, ", ".join(rel_home(r, ctx) for r in hands_off)))
    for path, names in in_album:
        log("  in an album, left where it is: %s (%s)" % (rel_home(path, ctx), ", ".join(names)))
    if args.test:
        found = found[:1]
    if not found:
        return 0
    journal = Journal(ctx.work)
    holding = os.path.join(ctx.work, "holding", journal.run_id)
    done, emptied = 0, 0
    try:
        for path, st in found:
            if not unchanged(path, st.st_size, int(st.st_mtime)):
                log("  skipped %s: changed or gone" % rel_home(path, ctx))
                continue
            dst = holding_path(holding, ctx, path)
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                move(path, dst)
                journal.write(op="move", src=path, dst=dst)
                done += 1
                if args.test:
                    log("  test discard  %s -> %s" % (rel_home(path, ctx), rel_home(dst, ctx)))
            except OSError as err:
                log("  not moved %s: %s" % (rel_home(path, ctx), err))
        # folders left without files: the topmost one to the holding folder as well
        tops = set()
        for d in {os.path.dirname(p) for p, _st in found if not os.path.lexists(p)}:
            if d == ctx.photos or not empty_tree(d):
                continue
            while os.path.dirname(d) != ctx.photos and empty_tree(os.path.dirname(d)):
                d = os.path.dirname(d)
            tops.add(d)
        for d in sorted(tops):
            if any(t != d and inside(d, t) for t in tops) or any(inside(r, d) for r in hands_off):
                continue
            dst = holding_path(holding, ctx, d, "emptied")
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                move(d, dst)
                journal.write(op="move", src=d, dst=dst)
                emptied += 1
                log("  empty now, to holding: %s" % rel_home(d, ctx))
            except OSError as err:
                log("  note: %s is empty, but could not be moved (%s)" % (rel_home(d, ctx), err))
    finally:
        journal.close()
    if journal.count == 0:
        os.remove(journal.path)
    log("done: %d moved to %s%s; 'undo' reverses it" % (
        done, rel_home(holding, ctx), (", %d empty folders" % emptied) if emptied else ""))
    if args.test and journal.count:
        log("test run finished: check it in Synology Photos; 'undo' reverses it")
    return 0


def cmd_undo(args, cfg):
    ctx = setup(args, cfg)
    with AsUser(ctx.pw):
        try:
            with Lock(os.path.join(ctx.work, ".lock")):
                return undo_inner(ctx)
        finally:
            write_log(ctx)


def undo_inner(ctx):
    journals = sorted(glob.glob(os.path.join(ctx.work, "journal-*.jsonl")), key=journal_order)
    if not journals:
        log("nothing to undo")
        return 0
    path = journals[-1]
    with open(path, encoding="utf-8") as f:
        ops = [json.loads(line) for line in f if line.strip()]
    log("undo %s: %d steps" % (os.path.basename(path), len(ops)))
    problems = 0
    for op in reversed(ops):
        try:
            if op["op"] == "move":
                if os.path.lexists(op["dst"]) and not os.path.lexists(op["src"]):
                    os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
                    move(op["dst"], op["src"])
                else:
                    problems += 1
                    log("  can't move back %s" % op["dst"])
            elif op["op"] in ("replace", "patch", "tiffappend"):
                reverse_op(op)
            elif op["op"] == "mkdir":
                d = op["path"]
                if os.path.isdir(d):
                    rest = os.listdir(d)
                    if rest == ["@eaDir"]:
                        try:
                            shutil.rmtree(os.path.join(d, "@eaDir"))
                            rest = []
                        except OSError:
                            log("  note: %s is empty apart from Synology's thumbnails; "
                                "delete it in File Station" % d)
                    elif rest:
                        log("  note: %s kept, it has other files now" % d)
                    if not rest:
                        os.rmdir(d)
        except OSError as err:
            problems += 1
            log("  problem with %s: %s" % (op, err))
    os.replace(path, path[:-len(".jsonl")] + ".undone")
    run_holding = os.path.join(ctx.work, "holding", os.path.basename(path)[len("journal-"):-len(".jsonl")])
    if not problems and os.path.isdir(run_holding):
        for dirpath, dirnames, filenames in os.walk(run_holding, topdown=False):
            if not filenames and not os.listdir(dirpath):
                os.rmdir(dirpath)
    log("undo finished%s" % ("" if not problems else " with %d problems (see above)" % problems))
    return 1 if problems else 0



# --------------------------------------------------------------------------
# dates / fixdates: photos (mostly scans) dated years after their folder's date

FOLDER_DATE_RE = re.compile(r"^((?:18|19|20)\d{2})(?:-(\d{2}))?(?:-(\d{2}))?"
                            r"(?:\s*[-–]\s*((?:18|19|20)\d{2}))?(?!\d)")
OPEN_END_RE = re.compile(r"^\s*[-–]\s*(today|heute|now|jetzt)\b", re.I)
DATE_SPEC_RE = re.compile(r"^((?:18|19|20)\d{2})(?:-(\d{2}))?(?:-(\d{2}))?$")


def folder_date(name):
    """('year'|'month'|'day'|'years', first year, last year, month, day) from a
    folder name like '1994 Lake Garda', '1994-08 Lake Garda', '2015-2023 Garden'
    or '2014-today Halloween'."""
    m = FOLDER_DATE_RE.match(name)
    if not m:
        return None
    y = int(m.group(1))
    if OPEN_END_RE.match(name[m.end():]) and not m.group(2):
        return ("years", y, dt.date.today().year, None, None)
    mo = int(m.group(2)) if m.group(2) else None
    d = int(m.group(3)) if m.group(3) else None
    if mo is not None and not 1 <= mo <= 12:
        return None
    if d is not None:
        try:
            dt.date(y, mo, d)
        except ValueError:
            return None
    if m.group(4):
        return ("years", y, int(m.group(4)), None, None)
    kind = "day" if d else ("month" if mo else "year")
    return (kind, y, y, mo, d)


def parse_date_spec(value):
    """'1969-04-06', '1975-08', '1982' or 'skip' from the [dates] settings."""
    value = value.strip()
    if value.lower() == "skip":
        return "skip"
    m = DATE_SPEC_RE.match(value)
    if not m:
        raise ConfigError("[dates]: %r is not YYYY, YYYY-MM, YYYY-MM-DD or skip" % value)
    y, mo, d = int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0)
    try:
        dt.date(y, mo or 1, d or 1)
    except ValueError:
        raise ConfigError("[dates]: %r is not a valid date" % value)
    kind = "day" if d else ("month" if mo else "year")
    return (kind, y, y, mo or None, d or None)


def folder_rule(path, root, cfg):
    """(folder, date info, from the settings?) for the nearest folder above
    path (inside root) that has a date in the settings or in its name."""
    rel = os.path.relpath(os.path.dirname(path), root)
    parts = [] if rel == "." else rel.split("/")
    for i in range(len(parts), 0, -1):
        rel_i = "/".join(parts[:i])
        for key in (rel_i.lower(), parts[i - 1].lower()):
            spec = cfg.date_overrides.get(key)
            if spec:
                cfg.used_overrides.add(key)
                return os.path.join(root, *parts[:i]), spec, True
        fd = folder_date(parts[i - 1])
        if fd:
            return os.path.join(root, *parts[:i]), fd, False
    return None, None, False


def new_date_for(rec, fd, cfg, known_day=None):
    """(new date string 'YYYY-MM-DD HH:MM:SS', None) or (None, why not).
    known_day: for a "YYYY" or "YYYY-MM" folder, the earliest date of its
    photos that already carry a date in that year (or month)."""
    if fd == "skip":
        return None, "skip in the settings"
    kind, y, _, mo, d = fd
    if kind == "years":
        return None, "covers several years"
    if kind == "month" and known_day is not None:
        d = known_day.day
    if kind == "year":
        if known_day is not None:
            mo, d = known_day.month, known_day.day
        elif cfg.year_only_date is None:
            return None, "only a year (year_only_date = skip)"
        else:
            mo, d = cfg.year_only_date
    time_of_day = (rec.get("d") or "")[11:19] or "12:00:00"
    return "%04d-%02d-%02d %s" % (y, mo, d or 1, time_of_day), None


def date_fixed_paths(work):
    """Photos an earlier fixdates run wrote a date into, from the undo
    journals that were not undone."""
    out = set()
    holding = os.path.join(work, "holding")
    for j in glob.glob(os.path.join(work, "journal-*.jsonl")):
        try:
            with open(j, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            continue
        for line in lines:
            try:
                op = json.loads(line)
            except ValueError:
                continue
            if op.get("op") in ("patch", "tiffappend") and op.get("path"):
                out.add(op["path"])
            elif op.get("op") == "replace" and op.get("target") and op.get("backup"):
                parts = os.path.relpath(op["backup"], holding).split(os.sep)
                if len(parts) > 2 and parts[1] == "datefix":
                    out.add(op["target"])
    return out


def known_key(folder, fd):
    """Key for the photos of a "YYYY" or "YYYY-MM" folder that already carry
    a date in that year or month (None for other folders)."""
    if not fd or fd == "skip" or fd[0] not in ("year", "month"):
        return None
    return (folder, fd[1], fd[3] if fd[0] == "month" else None)


class DateItem(object):
    __slots__ = ("path", "rec", "folder", "fd", "from_settings", "new", "why", "source", "known")

    def __init__(self, path, rec, folder, fd, from_settings, source):
        self.path, self.rec, self.folder, self.fd = path, rec, folder, fd
        self.from_settings, self.source = from_settings, source
        self.new, self.why, self.known = None, None, None


def date_plan(cfg, ctx, cache):
    """Photos dated more than a year after their folder's date, with the
    date each one would get (or why not)."""
    roots = []
    for name in cfg.date_roots:
        p = name if name.startswith("/") else os.path.join(ctx.home, name)
        if os.path.isdir(p) and not os.path.islink(p):
            roots.append(os.path.realpath(p))
        else:
            log("note: %s not found, skipped" % p)
    skip = phone_paths(ctx, cfg)
    for name in cfg.backup_folders + cfg.sort_folders:
        skip += find_folders(name, [ctx.photos]) if "/" not in name else [os.path.join(ctx.photos, name)]
    skip = [os.path.realpath(x) for x in skip] + [ctx.work]
    items, checked = [], 0
    # (folder, year, month or None) -> days of photos already dated in the
    # year (or month) of their "YYYY" (or "YYYY-MM") folder
    known = defaultdict(list)
    # photos an earlier fixdates run dated: they don't count as "already
    # dated", and those that got the 1st of their "YYYY-MM" folder's month
    # (before v1.6.3) are checked again
    fixed, again = date_fixed_paths(ctx.work), []
    for root in roots:
        for path, st in walk_files(root, skip):
            if kind_of(os.path.splitext(path)[1][1:].lower()) != "photo":
                continue
            if os.path.basename(os.path.dirname(path)).lower().startswith("undated from"):
                continue
            rec = cache.lookup(path, st)
            checked += 1
            day = day_of(rec)
            if day is None:
                continue
            folder, fd, from_settings = folder_rule(path, root, cfg)
            key = known_key(folder, fd)
            if path in fixed and key and day.year == key[1]:
                # (a file whose write was put back still has its old date and is handled as usual)
                if key[2] is not None and (day.month, day.day) == (key[2], 1):
                    again.append(DateItem(path, rec, folder, fd, from_settings, "earlier run"))
                continue
            if key and day.year == key[1] and key[2] in (None, day.month) \
                    and rec.get("ds") in ("exif", "exifmod", "meta"):
                known[key].append(day)
            if fd:
                # for a folder set to "skip", compare with the date in its name (if any)
                ref = folder_date(os.path.basename(folder)) if fd == "skip" else fd
                if ref and day.year > ref[2] + 1:
                    items.append(DateItem(path, rec, folder, fd, from_settings, "folder"))
                continue
            nt = name_title(path)
            if nt and day.year == nt[1] and rec.get("ds") in ("exif", "exifmod", "meta") and path not in fixed:
                known[(os.path.dirname(path), nt[1], None)].append(day)
            if nt and day.year > nt[1] + 1:
                items.append(DateItem(path, rec, os.path.dirname(path), ("year", nt[1], nt[1], None, None),
                                      False, "file name"))
    for it in again:
        it.known = min(known.get(known_key(it.folder, it.fd)) or [None])
        if it.known is not None and it.known.day != 1:
            items.append(it)
    for it in items:
        key = known_key(it.folder, it.fd)
        if key and known.get(key):
            it.known = min(known[key])
        it.new, it.why = new_date_for(it.rec, it.fd, cfg, it.known)
        if it.new and os.path.splitext(it.path)[1][1:].lower() not in JPEG_EXT | {"tif", "tiff"}:
            it.new, it.why = None, "file type can't hold a date taken"
    return items, checked


def has_date_inside(rec):
    return rec.get("ds") in ("exif", "exifmod")


def cmd_dates(args, cfg):
    ctx = setup(args, cfg)
    with AsUser(ctx.pw):
        os.makedirs(ctx.work, exist_ok=True)
        try:
            with Lock(os.path.join(ctx.work, ".lock")):
                cache = Cache(os.path.join(ctx.work, "cache.json"))
                items, checked = date_plan(cfg, ctx, cache)
                cache.save()
                write_dates_report(cfg, ctx, items, checked)
                return 0
        finally:
            write_log(ctx)


def write_dates_report(cfg, ctx, items, checked):
    e = html.escape
    thumbs = Thumbs(cfg.report_thumbnails)
    folders = OrderedDict()
    for it in sorted(items, key=lambda i: (i.folder.lower(), i.path)):
        folders.setdefault(it.folder, []).append(it)
    fix = [it for it in items if it.new]
    with open(os.path.join(ctx.work, "dates.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["folder", "file", "date now", "new date", "why not", "date inside the file"])
        for folder, its in folders.items():
            for it in its:
                w.writerow([folder, os.path.basename(it.path), it.rec.get("d", ""), it.new or "",
                            it.why or "", "yes" if has_date_inside(it.rec) else "no"])

    def rel(path):
        return ("Photos/" + os.path.relpath(path, ctx.photos)) if inside(path, ctx.photos) else path

    def previews(its):
        out = []
        for it in its[:4]:
            uri = thumbs.src(it.path)
            out.append('<div class="card">%s<div style="margin-top:4px">%s</div></div>' % (
                ('<img src="%s" alt="">' % uri) if uri else '<div class="noimg">no preview</div>',
                e(os.path.basename(it.path))))
        return '<div class="grid">%s</div>' % "".join(out)

    def span(values):
        values = sorted(v[:10] for v in values if v)
        return "" if not values else (values[0] if values[0] == values[-1] else "%s to %s" % (values[0], values[-1]))

    parts = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             '<title>Photo dates</title><style>%s</style></head><body><main>' % CSS]
    parts.append("<h1>Photos dated later than their folder</h1>")
    parts.append('<p class="muted">%s · %d photos checked · read-only, nothing was changed.</p>'
                 % (e(dt.datetime.now().strftime("%Y-%m-%d %H:%M")), checked))
    unused = sorted(set(cfg.date_overrides) - cfg.used_overrides)
    if unused:
        parts.append('<div class="warn">These folders from the <code>[dates]</code> settings were not found '
                     '(renamed?), so their lines have no effect: %s</div>' % e("; ".join(unused)))
    n_again = sum(1 for it in items if it.source == "earlier run")
    parts.append("<p><b>%d photos</b> in %d folders are dated more than a year after their folder's date. "
                 "<b>%d</b> would get a new date with <code>fixdates</code>; the rest stay as they are "
                 "(reason shown per folder). The time of day is kept, so the order stays.</p>"
                 % (len(items) - n_again, len(folders), len(fix) - n_again))
    if n_again:
        parts.append("<p>Also <b>%d photos</b> that an earlier <code>fixdates</code> run dated to the 1st of "
                     "their folder's month get the day of the photos already dated in that "
                     "folder.</p>" % n_again)
    groups = OrderedDict([("fix", []), ("partly", []), ("left", [])])
    for folder, its in folders.items():
        n_fix = sum(1 for it in its if it.new)
        groups["fix" if n_fix == len(its) else ("partly" if n_fix else "left")].append((folder, its))
    titles = {"fix": "Get a new date", "partly": "Partly: some files can't take a date",
              "left": "Left as they are"}
    for g, lst in groups.items():
        if not lst:
            continue
        parts.append("<h2>%s (%d folders, %d photos)</h2>" % (titles[g], len(lst), sum(len(x[1]) for x in lst)))
        for folder, its in lst:
            new = sorted({it.new[:10] for it in its if it.new})
            why = sorted({it.why for it in its if it.why})
            what = []
            if new:
                what.append("new date %s" % (new[0] if len(new) == 1 else "%s to %s" % (new[0], new[-1])))
                if its[0].from_settings:
                    what.append("from the settings")
                if its[0].known is not None:
                    what.append("day taken from the photos already dated in this folder")
                elif its[0].fd != "skip" and its[0].fd[0] == "year":
                    what.append("year only: %02d-%02d" % cfg.year_only_date)
            if why:
                what.append("left: " + "; ".join(why))
            n_again = sum(1 for it in its if it.source == "earlier run")
            if n_again:
                what.append("%d dated to the 1st by an earlier run" % n_again)
            noin = sum(1 for it in its if not has_date_inside(it.rec) and (it.new or not new))
            if noin:
                what.append("%d without a date inside (added)" % noin if new else "%d without a date inside" % noin)
            parts.append("<h3>%s <span class=\"muted\">· %d photos · dated now %s · %s</span></h3>%s"
                         % (e(rel(folder)), len(its), e(span([it.rec.get("d") for it in its])),
                            e(" · ".join(what)), previews(its)))
    parts.append("<h2>Next step</h2><p>Dates wrong for a folder? Rename the folder (YYYY-MM …) or set "
                 "its date in the <code>[dates]</code> section of the settings, then run <code>dates</code> "
                 "again. When it looks right: <code>fixdates --test</code>, then <code>fixdates</code>. "
                 "<code>undo</code> reverses the last run. Full list: <code>%s/dates.csv</code>.</p>"
                 % e(cfg.work_folder))
    parts.append("</main></body></html>")
    with open(os.path.join(ctx.work, "dates.html"), "w", encoding="utf-8") as f:
        f.write("".join(parts))
    for g, lst in groups.items():
        if lst:
            log("%s: %d folders, %d photos" % (titles[g], len(lst), sum(len(x[1]) for x in lst)))
    for key in sorted(set(cfg.date_overrides) - cfg.used_overrides):
        log("warning: [dates] folder not found (renamed?): %s" % key)
    n_again = sum(1 for it in items if it.source == "earlier run")
    if n_again:
        log("%d photos dated to the 1st of the month by an earlier run get the day of the photos already "
            "dated in their folder" % n_again)
    log("%d photos dated more than a year after their folder's date, %d would get a new date; list: %s"
        % (len(items) - n_again, len(fix) - n_again, os.path.join(ctx.work, "dates.html")))


# ---- writing the date into the file

def exif_text(date):
    """'1969-04-06 10:41:00' -> b'1969:04:06 10:41:00'"""
    return (date[:4] + ":" + date[5:7] + ":" + date[8:10] + " " + date[11:19]).encode("ascii")


def raw_ifd(get, e, off):
    raw = get(off, 2)
    if len(raw) < 2:
        raise ValueError("bad IFD")
    n = struct.unpack(e + "H", raw)[0]
    if n > 1000:
        raise ValueError("bad IFD")
    data = get(off + 2, 12 * n + 4)
    if len(data) < 12 * n:
        raise ValueError("bad IFD")
    entries = [(struct.unpack(e + "H", data[12 * i:12 * i + 2])[0], data[12 * i:12 * i + 12]) for i in range(n)]
    # some writers leave out the pointer to a next block at the very end
    nxt = struct.unpack(e + "I", data[12 * n:12 * n + 4])[0] if len(data) >= 12 * n + 4 else 0
    return entries, nxt


def date_fields(get):
    """{'dto'|'dtd'|'dt': (offset of the 19 characters, old bytes)} in a TIFF
    structure (offsets relative to its start)."""
    t = Tiff(get)
    out = {}
    ifd0, _ = t.ifd(t.ifd0)

    def value(entry):
        typ, cnt, raw4 = entry
        if typ != 2 or cnt < 20:
            return None
        off = struct.unpack(t.e + "I", raw4)[0]
        old = get(off, 19)
        return (off, old) if exif_datetime(old.decode("latin-1")) else None

    if 0x132 in ifd0:
        out["dt"] = value(ifd0[0x132])
    if 0x8769 in ifd0:
        offs = t.ints(ifd0[0x8769])
        exif = t.ifd(offs[0])[0] if offs else {}
        if 0x9003 in exif:
            out["dto"] = value(exif[0x9003])
        if 0x9004 in exif:
            out["dtd"] = value(exif[0x9004])
    return {k: v for k, v in out.items() if v}


def date_ifds(get, e, ifd0_off, base_len, text):
    """Bytes to append at base_len (relative to the TIFF start): the date,
    a new Exif IFD (old entries + DateTimeOriginal) and a new IFD0 (old
    entries, pointing to the new Exif IFD). Returns (bytes, new IFD0 offset).
    Everything already in the file stays where it is."""
    ifd0, nxt = raw_ifd(get, e, ifd0_off)
    exif = []
    for tag, raw in ifd0:
        if tag == 0x8769:
            exif, _ = raw_ifd(get, e, struct.unpack(e + "I", raw[8:12])[0])
    pad = base_len % 2
    p = base_len + pad
    date_off = p
    p += 20
    exif = [(t, r) for t, r in exif if t != 0x9003] + [(0x9003, struct.pack(e + "HHII", 0x9003, 2, 20, date_off))]
    if not any(t == 0x9000 for t, _ in exif):  # ExifVersion, required by the standard
        exif.append((0x9000, struct.pack(e + "HHI", 0x9000, 7, 4) + b"0232"))
    exif.sort(key=lambda x: x[0])
    exif_off = p
    exif_bytes = struct.pack(e + "H", len(exif)) + b"".join(r for _, r in exif) + struct.pack(e + "I", 0)
    p += len(exif_bytes)
    ifd0 = [(t, r) for t, r in ifd0 if t != 0x8769] + [(0x8769, struct.pack(e + "HHII", 0x8769, 4, 1, exif_off))]
    ifd0.sort(key=lambda x: x[0])
    new_ifd0 = p
    ifd0_bytes = struct.pack(e + "H", len(ifd0)) + b"".join(r for _, r in ifd0) + struct.pack(e + "I", nxt)
    return b"\0" * pad + text + b"\0" + exif_bytes + ifd0_bytes, new_ifd0


def minimal_exif(text):
    """A TIFF structure holding only DateTimeOriginal (big-endian)."""
    ifd0_off, exif_off = 8, 8 + 2 + 12 + 4
    date_off = exif_off + 2 + 2 * 12 + 4
    return (b"MM\0*" + struct.pack(">I", ifd0_off)
            + struct.pack(">H", 1) + struct.pack(">HHII", 0x8769, 4, 1, exif_off) + struct.pack(">I", 0)
            + struct.pack(">H", 2) + struct.pack(">HHI", 0x9000, 7, 4) + b"0232"
            + struct.pack(">HHII", 0x9003, 2, 20, date_off) + struct.pack(">I", 0)
            + text + b"\0")


def jpeg_segments(data):
    """[(marker, start, end)] of the segments before the image data."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    out, i = [], 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise ValueError("JPEG structure not understood")
        m = data[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0xD9, 0xDA):
            break
        ln = struct.unpack(">H", data[i + 2:i + 4])[0]
        out.append((m, i, i + 2 + ln))
        i += 2 + ln
    return out


def plan_file_change(path, new_date):
    """How to write new_date into the file: ('patch', [(offset, old, new)]),
    ('append', (blob, new_ifd0, e)) for TIFF, or ('rewrite', new bytes) for
    JPEG. Raises ValueError if it can't be done."""
    text = exif_text(new_date)
    ext = os.path.splitext(path)[1][1:].lower()
    size = os.path.getsize(path)
    if ext in ("tif", "tiff"):
        with open(path, "rb") as f:
            def get(o, n):
                f.seek(o)
                return f.read(n)
            head = get(0, 8)
            if head[:2] not in (b"II", b"MM") or struct.unpack(("<" if head[:2] == b"II" else ">") + "H",
                                                                head[2:4])[0] != 42:
                raise ValueError("not a plain TIFF")
            fields = date_fields(get)
            if "dto" in fields:
                return "patch", patches(fields, text, 0)
            e = "<" if head[:2] == b"II" else ">"
            blob, new_ifd0 = date_ifds(get, e, struct.unpack(e + "I", head[4:8])[0], size, text)
            if size + len(blob) >= 1 << 32:
                raise ValueError("file too large")
            return "append", (blob, new_ifd0, e)
    with open(path, "rb") as f:
        data = f.read()
    segs = jpeg_segments(data)
    app1 = [(s, en) for m, s, en in segs if m == 0xE1 and data[s + 4:s + 10] == b"Exif\0\0"]
    if app1:
        s, en = app1[0]
        base = s + 10
        tiff = data[base:en]
        fields = date_fields(lambda o, n: tiff[o:o + n])
        if "dto" in fields:
            return "patch", patches(fields, text, base)
        e = "<" if tiff[:2] == b"II" else ">"
        blob, new_ifd0 = date_ifds(lambda o, n: tiff[o:o + n], e, struct.unpack(e + "I", tiff[4:8])[0],
                                   len(tiff), text)
        new_tiff = tiff[:4] + struct.pack(e + "I", new_ifd0) + tiff[8:] + blob
        if len(new_tiff) + 8 > 65535:
            raise ValueError("EXIF block would get too large")
        seg = b"\xff\xe1" + struct.pack(">H", len(new_tiff) + 8) + b"Exif\0\0" + new_tiff
        return "rewrite", data[:s] + seg + data[en:]
    at = 2
    for m, s, en in segs:
        if m == 0xE0:  # after JFIF/APP0
            at = en
        else:
            break
    tiff = minimal_exif(text)
    seg = b"\xff\xe1" + struct.pack(">H", len(tiff) + 8) + b"Exif\0\0" + tiff
    return "rewrite", data[:at] + seg + data[at:]


def patches(fields, text, base):
    out = [(base + fields["dto"][0], fields["dto"][1], text)]
    # the "digitized" date usually equals the original one in scans: keep them together
    if "dto" in fields and "dtd" in fields and fields["dtd"][1] == fields["dto"][1]:
        out.append((base + fields["dtd"][0], fields["dtd"][1], text))
    return out


def written_date(path):
    ext = os.path.splitext(path)[1][1:].lower()
    meta = read_file_meta(path, ext, os.path.getsize(path))
    return meta.get("dto"), (meta.get("w"), meta.get("h"))


def cmd_fixdates(args, cfg):
    ctx = setup(args, cfg)
    with AsUser(ctx.pw):
        os.makedirs(ctx.work, exist_ok=True)
        try:
            with Lock(os.path.join(ctx.work, ".lock")):
                return fixdates_inner(args, cfg, ctx)
        finally:
            write_log(ctx)


def fixdates_inner(args, cfg, ctx):
    cache = Cache(os.path.join(ctx.work, "cache.json"))
    items, checked = date_plan(cfg, ctx, cache)
    cache.save()
    for key in sorted(set(cfg.date_overrides) - cfg.used_overrides):
        log("warning: [dates] folder not found (renamed?): %s" % key)
    todo = [it for it in items if it.new]
    if args.test:
        seen, picked = set(), []
        for it in todo:
            kind = (os.path.splitext(it.path)[1][1:].lower() in ("tif", "tiff"), has_date_inside(it.rec))
            if kind not in seen:
                seen.add(kind)
                picked.append(it)
        todo = picked
    journal = Journal(ctx.work)
    holding = os.path.join(ctx.work, "holding", journal.run_id)
    log("fixdates%s: %d photos get the date of their folder" % (" --test" if args.test else "", len(todo)))
    done, failed = defaultdict(int), 0
    try:
        for it in todo:
            try:
                how = fix_one(it, ctx, holding, journal)
                done[how] += 1
                if args.test or len(LOG_LINES) < 3000:
                    log("  %-7s %s: %s -> %s" % (how, rel_home(it.path, ctx), (it.rec.get("d") or "")[:10],
                                                 it.new[:10]))
            except (OSError, ValueError, struct.error) as err:
                failed += 1
                log("  not changed %s: %s" % (rel_home(it.path, ctx), err))
    finally:
        journal.close()
    if journal.count == 0:
        os.remove(journal.path)
    log("done: %d photos (%d corrected in place, %d added to TIFF, %d added to JPEG)%s"
        % (sum(done.values()), done["patch"], done["append"], done["rewrite"],
           ", %d not changed (see above)" % failed if failed else ""))
    if args.test and journal.count:
        log("test run finished: check these in Synology Photos; 'undo' reverses them")
    return 1 if failed else 0


def rel_home(path, ctx):
    return os.path.relpath(path, ctx.home) if inside(path, ctx.home) else path


def fix_one(it, ctx, holding, journal):
    st = os.lstat(it.path)
    if st.st_size != it.rec["s"] or int(st.st_mtime) != it.rec["m"]:
        raise ValueError("changed since it was read, run again")
    how, what = plan_file_change(it.path, it.new)
    before_dims = written_date(it.path)[1]
    ops = []

    def note(**op):
        journal.write(**op)
        ops.append(op)

    if how == "patch":
        with open(it.path, "r+b") as f:
            for off, old, new in what:
                note(op="patch", path=it.path, offset=off, old=old.decode("latin-1"),
                     atime_ns=st.st_atime_ns, mtime_ns=st.st_mtime_ns)
                f.seek(off)
                f.write(new)
            f.flush()
            os.fsync(f.fileno())
    elif how == "append":
        blob, new_ifd0, e = what
        with open(it.path, "r+b") as f:
            f.seek(4)
            old_head = f.read(4)
            note(op="tiffappend", path=it.path, size=st.st_size, head=old_head.hex(),
                 atime_ns=st.st_atime_ns, mtime_ns=st.st_mtime_ns)
            f.seek(st.st_size)
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
            f.seek(4)
            f.write(struct.pack(e + "I", new_ifd0))
            f.flush()
            os.fsync(f.fileno())
    else:
        backup = holding_path(holding, ctx, it.path, "datefix")
        os.makedirs(os.path.dirname(backup), exist_ok=True)
        shutil.copy2(it.path, backup)
        note(op="replace", target=it.path, backup=backup)
        with open(it.path, "r+b") as f:
            f.write(what)
            f.truncate()
            f.flush()
            os.fsync(f.fileno())
    try:
        got, dims = written_date(it.path)
    except Exception as err:
        got, dims = "unreadable (%s)" % err, None
    if got != it.new or dims != before_dims:
        for op in reversed(ops):
            reverse_op(op, keep_backup=True)
        raise ValueError("check after writing failed (read back %s), put back as it was" % got)
    return how


def reverse_op(op, keep_backup=False):
    """Undo one journal step of fixdates (patch, tiffappend) or a replace."""
    if op["op"] == "patch":
        with open(op["path"], "r+b") as f:
            f.seek(op["offset"])
            f.write(op["old"].encode("latin-1"))
            f.flush()
            os.fsync(f.fileno())
        if "mtime_ns" in op:  # the file's time as before, too
            os.utime(op["path"], ns=(op["atime_ns"], op["mtime_ns"]))
    elif op["op"] == "tiffappend":
        with open(op["path"], "r+b") as f:
            f.seek(4)
            f.write(bytes.fromhex(op["head"]))
            f.truncate(op["size"])
            f.flush()
            os.fsync(f.fileno())
        if "mtime_ns" in op:
            os.utime(op["path"], ns=(op["atime_ns"], op["mtime_ns"]))
    elif op["op"] == "replace":
        write_into(op["backup"], op["target"])
        st = os.stat(op["backup"])
        os.utime(op["target"], ns=(st.st_atime_ns, st.st_mtime_ns))
        if not keep_backup:
            os.remove(op["backup"])


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Tidy up camera imports and phone backups for Synology Photos")
    ap.add_argument("command", choices=("scan", "apply", "undo", "dates", "fixdates", "putback", "discard"))
    ap.add_argument("--user", required=True, help="DSM user name, e.g. alice")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="settings file (default: next to the script)")
    ap.add_argument("--test", action="store_true",
                    help="apply/fixdates/putback/discard: only one change of each kind")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    log("photocleanup %s %s --user %s%s" % (VERSION, args.command, args.user, " --test" if args.test else ""))
    try:
        cfg = Config(args.config)
        if args.command == "scan":
            return cmd_scan(args, cfg)
        if args.command == "apply":
            return cmd_apply(args, cfg)
        if args.command == "dates":
            return cmd_dates(args, cfg)
        if args.command == "fixdates":
            return cmd_fixdates(args, cfg)
        if args.command == "putback":
            return cmd_putback(args, cfg)
        if args.command == "discard":
            return cmd_discard(args, cfg)
        return cmd_undo(args, cfg)
    except (ConfigError, ApiError, OSError) as e:
        log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
