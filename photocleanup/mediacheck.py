#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mediacheck.py 1.2.8 - read-only check of where photos and videos live on a
Synology NAS: the Photos folder (Synology Photos), Shared Space, the
Videos folder (video projects) and the film library (finished films, e.g.
the shared folder "video").

It answers:
  * Photos in the Videos folder: is there a copy in Photos, or can Synology
    Photos not show them at all?
  * Videos in Photos: copies of files in the Videos folder, finished videos,
    clips a Premiere Pro project uses, other clips.
  * The same file (or the same photo or clip) in more than one place.
  * Finished films in the film library: which video event and Photos folder
    each belongs to, and copies of them elsewhere.
  * The Videos folder layout: event names, RAW/YYYY-MM-DD day folders, the
    Photos folder of the same event and its finished film in the library.
  * Premiere Pro projects: which files they use and which they can't find.
  * photocleanup's holding folder: removed files whose only other copy is in
    the Videos folder, or that have no other copy at all.
  * Empty files (0 bytes), and for empty camera clips the likely full copy
    under another name.

Premiere project folders are on their own: a project keeps its own copies of
clips, stills and stock. They are listed for information, never as copies
that could go. The same goes for a trailer's copy in its Photos event folder
(so it shows in the album and in On This Day): the trailers listed in the
[trailers] section (mediasort makes the copies), or a library film's copy.
Finished videos kept in the Videos folder (versions) are information too.

The optional [films] section pairs a library folder with its video event when
the names don't say it: "2012 - Summer Film = 2012-07 Lake Trip".

Nothing is changed. Results: PhotoCleanup/media.html and media.csv in the
home folder.

Needs photocleanup.py (1.6 or later) in the same folder and uses its settings
file (optional section [media]). Run it from DSM's Task Scheduler as root, like
photocleanup; root is only used to ask Synology Photos about albums, the files
are read with the user's own rights:

  mediacheck.py --user alice

Only the Python 3.8 standard library is used. MIT license, see LICENSE.
"""

import argparse
import base64
import configparser
import csv
import datetime as dt
import gzip
import hashlib
import html
import os
import re
import stat
import struct
import sys
import time
import urllib.parse
import zlib
from collections import Counter, OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import photocleanup as pc
except ImportError:
    sys.stderr.write("mediacheck.py needs photocleanup.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)

VERSION = "1.2.8"
NEEDS_PHOTOCLEANUP = (1, 6)

AREAS = ("photos", "shared", "mobile", "videos", "premiere", "films", "holding")
AREA_LABEL = {"photos": "Photos", "shared": "Shared Space", "mobile": "MobileBackup", "videos": "Videos",
              "premiere": "Premiere Projects", "films": "Film library", "holding": "holding folder"}
AREA_PRIO = {"videos": 0, "premiere": 1, "films": 2, "photos": 3, "shared": 4, "mobile": 5, "holding": 6}
LIB_AREAS = ("photos", "shared", "mobile")      # what Synology Photos shows
VID_AREAS = ("videos", "premiere")
FILM_STOP = {"the", "and", "und", "in", "im", "am", "of", "der", "die", "das", "an", "to", "at", "on", "with", "mit",
             "von", "vom", "zum", "zur", "film", "filme", "films", "movie", "final", "edit", "edits", "trailer",
             "unsere", "our", "teil", "part", "th", "st", "nd", "rd", "mp", "mpg", "mkv", "mov"}

AUDIO_EXT = {"mp3", "wav", "m4a", "aac", "aif", "aiff", "flac", "ogg", "wma", "opus"}
CACHE_EXT = {"cfa", "pek", "ims", "mcdb", "pkf", "lrv"}  # Premiere media cache, GoPro previews
GRAPHIC_EXT = {"png", "gif", "bmp", "webp"}
CACHE_DIR_RE = re.compile(r"^(adobe premiere pro (video |audio )?previews?( files)?|media cache( files)?|"
                          r"peak files)$", re.I)
AUTOSAVE_DIR_RE = re.compile(r"auto-?save", re.I)
DAY_RE = re.compile(r"^(?:day\s*(\d+)\s*[-–_]\s*)?((?:18|19|20)\d{2})-(\d{2})-(\d{2})(?!\d)", re.I)
YEAR_TITLE_DIR_RE = re.compile(r"^(?:18|19|20)\d{2}\b.*[^\W\d_]")
REF_RE = re.compile(rb"<(ActualMediaFilePath|FilePath|RelativePath)>([^<]{1,4096})</\1>")
MEDIA_REF_EXT = pc.PHOTO_EXT | pc.VIDEO_EXT | AUDIO_EXT
MAX_PROJECT_BYTES = 1 << 30
TOOL_RE = re.compile(rb"Adobe Premiere Pro|Adobe Premiere Elements|Adobe Media Encoder|Adobe After Effects|"
                     rb"iMovie|Final Cut|DaVinci Resolve|Clipchamp|CapCut|Movie Maker|PowerDirector|"
                     rb"Filmora|Shotcut|HandBrake")
CONVERTERS = {"HandBrake"}   # converted, not edited
TOOL_HEAD, TOOL_TAIL = 512 * 1024, 1024 * 1024
THUMB_NAMES = tuple(pc.THUMB_NAMES) + ("SYNOVIDEO_VIDEO_SCREENSHOT.jpg",)
MAX_THUMB_BYTES = 1024 * 1024
RELIABLE = ("exif", "meta", "name", "exifmod")
QUICK_MIN, QUICK_PART = 8 << 20, 1 << 20
AVCHD_EXT = {"mts", "m2ts", "m2t"}
MDPM_UUID = bytes.fromhex("17ee8c60f84d11d98cd60800200c9a66")
ROLE_ALIASES = {"edit": "edits", "trailer": "trailers", "trail": "trailers", "still": "stills"}

MEDIA_DEFAULTS = {
    "videos_folder": "Videos",
    "premiere_folders": "Premiere Projects\nAdobe Premiere Projects",
    "finals_folders": "/volume1/video",
    "raw_folder": "RAW",
    "edits_folder": "Edits",
    "stills_folder": "Stills",
    "trailers_folder": "Trailers",
    "max_list": "300",
}


class MediaConfig(object):
    """The [media] section of the settings file (all optional)."""

    def role_of(self, name):
        """Folder-layout role of an event subfolder: exact name, or its first word
        ("Edits final" -> edits, "Trailer Movie Edit" -> trailers)."""
        low = name.lower().strip()
        if low in self.roles:
            return self.roles[low]
        first = re.split(r"[\s_\-]+", low)[0] if low else ""
        return self.roles.get(first)

    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        cp.read_dict({"media": MEDIA_DEFAULTS})
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    cp.read_file(f)
            except configparser.Error as e:
                raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
        m = cp["media"]
        self.videos = m["videos_folder"].strip()
        self.premiere = pc.split_list(m["premiere_folders"])
        self.films = pc.split_list(m["finals_folders"])
        self.raw = m["raw_folder"].strip() or "RAW"
        self.edits = m["edits_folder"].strip() or "Edits"
        self.stills = m["stills_folder"].strip() or "Stills"
        self.trailers = m["trailers_folder"].strip() or "Trailers"
        self.roles = dict(ROLE_ALIASES)      # singular names like "Edit" or "Trailer" count too
        self.roles.update({self.raw.lower(): "raw", self.edits.lower(): "edits",
                           self.stills.lower(): "stills", self.trailers.lower(): "trailers"})
        try:
            self.max_list = max(20, int(m["max_list"]))
        except ValueError:
            raise pc.ConfigError("max_list must be a number")
        # [films]: library folder (or file) = video event, for films the names don't pair
        self.film_events = {}
        if cp.has_section("films"):
            for key, value in cp.items("films"):
                if key in cp.defaults() or key.strip().lower() == "keep" or not value.strip():
                    continue
                self.film_events[" ".join(key.lower().split()).strip("/")] = value.strip()
        # [trailers]: exactly these files are trailers (path = copy or move), as mediasort reads them
        self.trailer_list = OrderedDict()
        if cp.has_section("trailers"):
            for key, value in cp.items("trailers"):
                if key not in cp.defaults() and key.strip() and value.strip():
                    self.trailer_list[key.strip()] = value.strip().lower()


# --------------------------------------------------------------------------
# Small helpers

def reliable(rec):
    return rec.get("ds") in RELIABLE


def rday(rec):
    return pc.day_of(rec) if reliable(rec) else None


def fmt_len(sec):
    if not sec:
        return ""
    s = int(round(sec))
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%d:%02d" % (m, s)


def fmt_res(rec):
    return "%dx%d" % (rec["w"], rec["h"]) if rec.get("w") and rec.get("h") else ""


def fmt_date(rec):
    d = (rec.get("d") or "")[:10]
    return d if reliable(rec) or not d else d + " (file date)"


def ext_of(path):
    return os.path.splitext(path)[1][1:].lower()


def plural(n, one, many=None):
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def stem(path):
    return os.path.splitext(os.path.basename(path))[0].lower()


def same_photo(a, b):
    """Same camera and second (photocleanup's test) plus the same name or the
    same embedded camera preview: a copy of the same photo. A copy suffix
    counts only against the plain name: "Paris 5 (2)" matches "Paris 5", but
    numbered scans like "Weihnachten (080)" and "(081)" don't match."""
    if not pc.same_shot(a, b):
        return False
    sa, sb = stem(a.file), stem(b.file)
    ba, bb = pc.base_name(a.file), pc.base_name(b.file)
    if sa == sb or (ba == bb and (sa == ba or sb == bb)):
        return True
    if ba == bb and pc.NAME_D_RE.search(ba):
        # a camera name with a full date and copy suffixes on both sides
        # ("WP_..._Pro 1" = "WP_..._Pro (1)"); numbered scans have no full date
        return True
    na, nb = name_time(a.file), name_time(b.file)
    if na and nb and abs((na - nb).total_seconds()) <= 2 and name_prefix(sa) != name_prefix(sb):
        # a renamed copy: the same date and time in another naming scheme, a
        # second or so apart ("WP_20160811_18_41_51_Pro" = "IMG_20160811_184152")
        return True
    ta, tb = a.rec.get("th"), b.rec.get("th")
    return bool(ta and tb and ta == tb)


def name_time(path):
    f = getattr(pc, "name_time", None)  # photocleanup 1.7+
    return f(os.path.basename(path)) if f else None


def name_prefix(s):
    return re.match(r"^[^\d]*", s).group(0).strip(" _-")


def same_shape(ra, rb):
    """Same aspect ratio (either way round), or unknown."""
    if not (ra.get("w") and ra.get("h") and rb.get("w") and rb.get("h")):
        return True
    x = max(ra["w"], ra["h"]) / float(min(ra["w"], ra["h"]))
    y = max(rb["w"], rb["h"]) / float(min(rb["w"], rb["h"]))
    return abs(x - y) <= 0.03 * y


UMLAUTS = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e"}
YEAR_MONTH_RE = re.compile(r"^((?:19|20)\d{2})-(\d{2})(?!\d)")


CLIP_NUM_RE = re.compile(r"^(\D*?)(\d{3,6})$")
DT_NAME_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})_?(\d{2})(\d{2})(\d{2})(?!\d)")


def clip_time(rec, path):
    """Recording time from inside an AVCHD clip or a date-and-time name, else None."""
    if rec.get("ad"):
        try:
            return dt.datetime.strptime(rec["ad"], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    m = DT_NAME_RE.search(stem(path))
    if m and not os.path.basename(path).upper().startswith("PXL_"):
        try:
            return dt.datetime(*[int(x) for x in m.groups()])
        except ValueError:
            return None
    return None


def title_words(name):
    low = "".join(UMLAUTS.get(c, c) for c in name.lower())      # "Törn" = "Toern"
    return {w for w in re.findall(r"[^\W\d_]{2,}", low) if w not in FILM_STOP}


def title_years(name):
    return set(re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", name))


def title_score(a, b, years_a=None):
    """How well two titles match: share of the shorter title's words found in
    the other one; 0 if both name a year and the years differ (years_a: the
    years anywhere in a's path). The same year and month ("2005-04 ...") on
    both sides make one common word enough."""
    wa, wb = title_words(a), title_words(b)
    if not wa or not wb:
        return 0.0
    ya, yb = (years_a if years_a is not None else title_years(a)), title_years(b)
    if ya and yb and not ya & yb:
        return 0.0
    inter = len(wa & wb)
    if not inter:
        return 0.0
    ma, mb = YEAR_MONTH_RE.match(a.strip()), YEAR_MONTH_RE.match(b.strip())
    same_month = bool(ma and mb and ma.groups() == mb.groups())
    if not same_month and inter / float(max(len(wa), len(wb))) < 0.34:   # one common word in long titles: no
        return 0.0
    return inter / float(min(len(wa), len(wb))) + (0.1 if ya and yb else 0.0) + (0.1 if same_month else 0.0)


def made_with(entry):
    """Editing program named inside a video file ('' if none), cached."""
    rec = entry.rec
    if "tool" not in rec:
        tool = ""
        try:
            with open(entry.file, "rb") as f:
                blobs = [f.read(TOOL_HEAD)]
                if rec["s"] > TOOL_HEAD:
                    f.seek(max(TOOL_HEAD, rec["s"] - TOOL_TAIL))
                    blobs.append(f.read(TOOL_TAIL))
            for blob in blobs:
                m = TOOL_RE.search(blob)
                if m:
                    tool = m.group(0).decode("latin-1")
                    break
        except OSError:
            pass
        rec["tool"] = tool
    return rec["tool"]


# --------------------------------------------------------------------------
# Recording date inside AVCHD clips (.MTS/.m2ts): camcorders write it into the
# video stream of every clip (an "MDPM" block in the H.264 user data), in the
# camera's own clock time.

def _bcd(b):
    hi, lo = b >> 4, b & 0x0F
    if hi > 9 or lo > 9:
        raise ValueError("not BCD")
    return hi * 10 + lo


def ts_video_payload(data):
    """The video stream's bytes from an MPEG transport stream (188-byte
    packets, or 192 with the AVCHD time stamp in front)."""
    for size, off in ((192, 4), (188, 0)):
        if len(data) >= size * 4 and all(data[i * size + off] == 0x47 for i in range(4)):
            break
    else:
        return b""
    out, vpid = bytearray(), None
    for p in range(off, len(data) - 187, size):
        pkt = data[p:p + 188]
        if pkt[0] != 0x47:
            continue
        pid = ((pkt[1] & 0x1F) << 8) | pkt[2]
        afc = (pkt[3] >> 4) & 3
        i = 4
        if afc & 2:
            i += 1 + pkt[4]
        if not afc & 1 or i >= 188:
            continue
        payload = pkt[i:]
        if vpid is None:
            if pkt[1] & 0x40 and payload[:3] == b"\0\0\1" and 0xE0 <= payload[3] <= 0xEF:
                vpid = pid
            else:
                continue
        if pid == vpid:
            out += payload
    return bytes(out)


def mdpm_datetime(stream):
    """'YYYY-MM-DD HH:MM:SS' from the MDPM block, or None."""
    k = stream.find(MDPM_UUID + b"MDPM")
    if k < 0:
        return None
    raw = stream[k + 20:k + 20 + 512].replace(b"\0\0\3", b"\0\0")  # undo emulation prevention
    tags = {}
    for j in range(raw[0] if raw else 0):
        entry = raw[1 + 5 * j:6 + 5 * j]
        if len(entry) < 5:
            break
        tags.setdefault(entry[0], entry[1:])
    a, b = tags.get(0x18), tags.get(0x19)
    if not a or not b:
        return None
    try:
        d = dt.datetime(_bcd(a[1]) * 100 + _bcd(a[2]), _bcd(a[3]), _bcd(b[0]), _bcd(b[1]), _bcd(b[2]), _bcd(b[3]))
    except ValueError:
        return None
    if not 1990 <= d.year <= dt.date.today().year + 1:
        return None
    return d.strftime("%Y-%m-%d %H:%M:%S")


def avchd_date(path, size):
    with open(path, "rb") as f:
        data = f.read(1 << 20)
        d = mdpm_datetime(ts_video_payload(data))
        if d is None and size > len(data):
            data += f.read(5 << 20)
            d = mdpm_datetime(ts_video_payload(data))
    return d


def clip_date(rec, path):
    """Use the recording date inside an AVCHD clip (cached as 'ad')."""
    if "ad" not in rec:
        try:
            rec["ad"] = avchd_date(path, rec["s"]) or ""
        except OSError:
            rec["ad"] = ""
    if rec["ad"]:
        rec["d"], rec["ds"] = rec["ad"], "meta"


def quick_hash(entry):
    """Hash of the first and last MB (cached): tells most same-size files apart."""
    rec = entry.rec
    if "qh" not in rec:
        try:
            h = hashlib.sha1()
            with open(entry.file, "rb") as f:
                h.update(f.read(QUICK_PART))
                if rec["s"] > 2 * QUICK_PART:
                    f.seek(rec["s"] - QUICK_PART)
                    h.update(f.read(QUICK_PART))
            rec["qh"] = h.hexdigest()[:20]
        except OSError:
            rec["qh"] = ""
    return rec["qh"]


def finished(entry):
    t = made_with(entry)
    return bool(t) and t not in CONVERTERS


def is_trailer(path, root=""):
    """A trailer: "trailer" in its name or in a folder name below the library root."""
    rel = os.path.relpath(path, root) if root and pc.inside(path, root) else os.path.basename(path)
    return "trailer" in os.path.splitext(rel)[0].lower()


def leftover_label(name, ext):
    low = name.lower()
    if ext in ("cfa", "pek", "ims", "mcdb", "pkf"):
        return "Premiere Pro media cache files (rebuilt when needed)"
    if ext in ("lrv", "thm"):
        return "camera preview files (.lrv, .thm)"
    if ext in ("xmp", "aae"):
        return "sidecar files (.xmp, .aae)"
    if ext in ("mxc3", "tnl"):
        return "Windows preview files"
    if low.startswith(".") or low in pc.JUNK_NAMES or ext in ("ini", "db", "lnk", "url", "ctg", "tmp",
                                                              "log", "dat", "info"):
        return "system files (.DS_Store, ._ files, Thumbs.db, …)"
    return "other leftovers"


# --------------------------------------------------------------------------
# Previews: Synology's own thumbnails, else the small preview inside a JPEG

def eadir_thumb(path):
    base = os.path.join(os.path.dirname(path), "@eaDir", os.path.basename(path))
    for name in THUMB_NAMES:
        p = os.path.join(base, name)
        try:
            st = os.lstat(p)
            if stat.S_ISREG(st.st_mode) and st.st_size <= MAX_THUMB_BYTES:
                with open(p, "rb") as f:
                    data = f.read(MAX_THUMB_BYTES)
                if data.startswith(b"\xff\xd8"):
                    return data
        except OSError:
            continue
    return b""


def exif_thumb(path):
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
                t = pc.tiff_from_bytes(seg[6:])
                nxt = t.ifd(t.ifd0)[1]
                ifd1 = t.ifd(nxt)[0] if nxt else {}
                if 0x201 in ifd1 and 0x202 in ifd1:
                    off, ln = t.ints(ifd1[0x201]), t.ints(ifd1[0x202])
                    if off and ln and 0 < ln[0] <= 256 * 1024:
                        data = t.get(off[0], ln[0])
                        if data[:2] == b"\xff\xd8":
                            return data
                return b""
    except (OSError, ValueError, struct.error, IndexError):
        pass
    return b""


class Previews(object):
    def __init__(self, budget):
        self.budget = budget
        self.used = 0
        self.cache = {}

    def src(self, path, alt=None):
        if path in self.cache:
            return self.cache[path]
        uri = ""
        if self.used < self.budget:
            data = eadir_thumb(path) or (eadir_thumb(alt) if alt else b"")
            if not data and ext_of(path) in pc.JPEG_EXT:
                data = exif_thumb(path)
            if data:
                uri = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
                self.used += 1
        self.cache[path] = uri
        return uri


# --------------------------------------------------------------------------
# Collecting the files

class Collection(object):
    def __init__(self):
        self.items = []
        self.area = {}
        self.by_area = defaultdict(list)
        self.projects = []
        self.audio = []
        self.other = defaultdict(lambda: defaultdict(lambda: [0, 0]))
        self.leftovers = defaultdict(lambda: defaultdict(lambda: [0, 0]))
        self.specials = []
        self.unreadable = 0

    def add(self, entry, area):
        self.items.append(entry)
        self.area[entry.file] = area
        self.by_area[area].append(entry)

    def special(self, area, path, kind):
        files = size = projects = 0
        for dp, dn, fns in os.walk(path):
            dn[:] = [d for d in dn if not os.path.islink(os.path.join(dp, d))]
            for fn in fns:
                try:
                    st = os.lstat(os.path.join(dp, fn))
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    files += 1
                    size += st.st_size
                    if fn.lower().endswith(".prproj"):
                        projects += 1
        self.specials.append((area, path, kind, files, size, projects))


def collect(col, area, root, skip, cache):
    def onerror(err):
        pc.log("warning: can't read %s (%s)" % (getattr(err, "filename", "?"), err.strerror))

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        keep = []
        for d in sorted(dirnames):
            full = os.path.join(dirpath, d)
            if pc.skip_dir(d) or os.path.islink(full) or any(pc.inside(full, s) for s in skip):
                continue
            if CACHE_DIR_RE.match(d):
                col.special(area, full, "cache")
            elif AUTOSAVE_DIR_RE.search(d):
                col.special(area, full, "autosave")
            else:
                keep.append(d)
        dirnames[:] = keep
        for fn in sorted(filenames):
            path = os.path.join(dirpath, fn)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            ext = ext_of(fn)
            if fn.startswith(".") or fn.lower() in pc.JUNK_NAMES or ext in pc.JUNK_EXT or ext in CACHE_EXT:
                c = col.leftovers[area][leftover_label(fn, ext)]
                c[0] += 1
                c[1] += st.st_size
                continue
            if pc.kind_of(ext):
                rec = cache.lookup(path, st)
                if ext in AVCHD_EXT:
                    clip_date(rec, path)
                if rec.get("err"):
                    col.unreadable += 1
                col.add(pc.Entry(path, rec, area == "photos"), area)
            elif ext == "prproj":
                if area != "holding":
                    col.projects.append(path)
            else:
                if ext in AUDIO_EXT:
                    col.audio.append((path, area))
                c = col.other[area]["." + ext if ext else "(no extension)"]
                c[0] += 1
                c[1] += st.st_size


def count_files(root):
    n = 0
    for dp, dn, fns in os.walk(root):
        dn[:] = [d for d in dn if not pc.skip_dir(d)]
        n += len(fns)
    return n


def resolve_roots(ctx, cfg, mcfg):
    notes = []

    def in_photos(name):
        if name.startswith("/"):
            return [name] if os.path.isdir(name) else []
        if "/" in name:
            p = os.path.join(ctx.photos, name)
            return [p] if os.path.isdir(p) else []
        return pc.find_folders(name, [ctx.photos])

    sort = [os.path.realpath(p) for n in cfg.sort_folders for p in in_photos(n)]
    backup = [os.path.realpath(p) for n in cfg.backup_folders for p in in_photos(n)]
    roots = OrderedDict((a, []) for a in AREAS)
    roots["photos"] = [ctx.photos]
    roots["mobile"] = [p for p in backup if pc.inside(p, ctx.photos)]
    for name in cfg.compare_also:
        if not name.startswith("/"):
            continue
        if os.path.isdir(name) and not os.path.islink(name):
            real = os.path.realpath(name)
            if not pc.inside(real, ctx.home) and not pc.inside(ctx.home, real):
                roots["shared"].append(real)
        else:
            notes.append("%s was not found, so it was not checked." % name)
    v = mcfg.videos if mcfg.videos.startswith("/") else os.path.join(ctx.home, mcfg.videos)
    if os.path.isdir(v) and not os.path.islink(v):
        roots["videos"] = [os.path.realpath(v)]
    else:
        notes.append("The Videos folder (%s) was not found. Set videos_folder in the [media] section of "
                     "the settings." % v)
    for name in mcfg.premiere:
        p = name if name.startswith("/") else os.path.join(ctx.home, name)
        if not os.path.isdir(p) or os.path.islink(p):
            continue
        real = os.path.realpath(p)
        if real in roots["premiere"] or any(pc.inside(real, r) for r in roots["videos"] + [ctx.photos]):
            continue
        roots["premiere"].append(real)
    if not roots["premiere"]:
        notes.append("No Premiere projects folder found (looked for: %s). Projects inside the Videos folder "
                     "were still read." % ", ".join(mcfg.premiere))
    for name in mcfg.films:
        p = name if name.startswith("/") else os.path.join(ctx.home, name)
        if not os.path.isdir(p) or os.path.islink(p):
            notes.append("The film library %s was not found (finals_folders in the [media] section of the "
                         "settings)." % p)
            continue
        real = os.path.realpath(p)
        if real in roots["films"] or any(pc.inside(real, r) or pc.inside(r, real)
                                         for r in roots["videos"] + roots["shared"] + [ctx.photos]):
            continue
        try:
            os.listdir(real)
        except OSError:
            notes.append("The film library %s can't be read with the user's rights, so it was not checked. "
                         "Give the account read access to it." % real)
            continue
        roots["films"].append(real)
    hold = os.path.join(ctx.work, "holding")
    if os.path.isdir(hold):
        for run in sorted(os.listdir(hold)):
            r = os.path.join(hold, run, "removed")
            if os.path.isdir(r) and not os.path.islink(r):
                roots["holding"].append(r)
    for p in sort:
        n = count_files(p)
        notes.append("%s (%s) was not checked: photocleanup is still emptying it." % (
            os.path.relpath(p, ctx.home), plural(n, "file")))
    skip = {"photos": sort + backup + [ctx.work] + roots["videos"], "mobile": [ctx.work],
            "shared": [ctx.work], "videos": [ctx.work, ctx.photos], "premiere": [ctx.work, ctx.photos],
            "films": [ctx.work, ctx.photos] + roots["videos"], "holding": []}
    return roots, skip, notes


# --------------------------------------------------------------------------
# Analysis

class Event(object):
    def __init__(self, path):
        self.path = path
        self.name = os.path.basename(path)
        self.videos = 0
        self.photos = 0
        self.size = 0
        self.roles = Counter()
        self.first = None
        self.last = None
        self.day_folders = {}           # date -> folder name
        self.raw_no_day = 0
        self.raw_other_subs = set()
        self.day_wrong = []
        self.finals = []                # finished videos and trailers in Videos (versions: information)
        self.other_subs = set()
        self.day_outside = set()        # day folders not inside RAW
        self.has = set()                # role folders that exist

    def see_day(self, d):
        if d:
            self.first = d if self.first is None else min(self.first, d)
            self.last = d if self.last is None else max(self.last, d)


class Project(object):
    def __init__(self, path):
        self.path = path
        self.name = os.path.basename(path)
        self.refs = 0
        self.found = []       # (nas path, how)
        self.missing = []     # raw path from the project
        self.unclear = []     # (raw path, candidates)
        self.error = ""
        try:
            self.mtime = dt.datetime.fromtimestamp(os.path.getmtime(path))
        except OSError:
            self.mtime = None


class Analysis(object):
    def __init__(self, ctx, cfg, mcfg, col, roots, albums):
        self.ctx, self.cfg, self.mcfg, self.col, self.roots = ctx, cfg, mcfg, col, roots
        self.albums = albums
        self.area = col.area
        self.vroot = roots["videos"][0] if roots["videos"] else None
        self.groups, self.ident_of = [], {}
        self.sgroups, self.sim_of = [], {}
        self.by_shot = defaultdict(list)
        self.by_name = defaultdict(list)
        self.name_index = defaultdict(list)
        self.used_by = defaultdict(set)
        self.maybe_used = defaultdict(set)   # a project refers to a file of this name (several exist)
        self.projects = []
        self.events = OrderedDict()
        self.vinfo = {}
        self.photo_dirs = {}
        self.folder_days = defaultdict(list)
        self.vevent_names = {}

    # ---- identical files and copies of the same photo or clip

    def find_identical(self):
        by_size = defaultdict(list)
        for e in self.col.items:
            if e.rec["s"] > 0:
                by_size[e.rec["s"]].append(e)

        def useful(es):
            return len(es) > 1 and any(self.area[x.file] != "holding" for x in es)

        # large files of the same size (e.g. scans) are first told apart by
        # their beginning and end, so only real candidates are read in full
        todo_lists = []
        for size, es in sorted(by_size.items()):
            if not useful(es):
                continue
            if size < QUICK_MIN or all("sh" in x.rec for x in es):
                todo_lists.append(es)
                continue
            by_quick = defaultdict(list)
            for x in es:
                q = quick_hash(x)
                if q:
                    by_quick[q].append(x)
            todo_lists.extend(g for g in by_quick.values() if useful(g))
        todo = sum(x.rec["s"] for es in todo_lists for x in es if "sh" not in x.rec)
        if todo:
            pc.log("comparing files of the same size: %s to read" % pc.human(todo))
        done, step = 0, 20 << 30
        next_log = step
        for es in todo_lists:
            size = es[0].rec["s"]
            by_hash = defaultdict(list)
            for x in es:
                fresh = "sh" not in x.rec
                h = x.sha1()
                if fresh:
                    done += size
                    if done >= next_log:
                        pc.log("  %s of %s read" % (pc.human(done), pc.human(todo)))
                        next_log += step
                if h:
                    by_hash[h].append(x)
            for g in by_hash.values():
                if len(g) > 1 and any(self.area[x.file] != "holding" for x in g):
                    gid = len(self.groups)
                    self.groups.append(g)
                    for x in g:
                        self.ident_of[x.file] = gid

    def find_similar(self):
        for e in self.col.items:
            if self.area[e.file] == "holding":
                continue
            self.by_name[pc.base_name(e.file)].append(e)
            k = pc.shot_key(e.rec)
            if k:
                self.by_shot[k].append(e)
        for key, es in self.by_shot.items():
            if len(es) < 2 or len(es) > 60:
                continue
            parent = list(range(len(es)))

            def root(i):
                while parent[i] != i:
                    parent[i] = parent[parent[i]]
                    i = parent[i]
                return i

            for i in range(len(es)):
                for j in range(i + 1, len(es)):
                    a, b = es[i], es[j]
                    ga, gb = self.ident_of.get(a.file), self.ident_of.get(b.file)
                    if not (ga is not None and ga == gb):
                        if key[0] == "p" and (pc.is_edit(a) != pc.is_edit(b) or not same_photo(a, b)):
                            continue
                        if key[0] == "v" and not same_shape(a.rec, b.rec):
                            continue
                    parent[root(i)] = root(j)
            clusters = defaultdict(list)
            for i, e in enumerate(es):
                clusters[root(i)].append(e)
            for c in clusters.values():
                if len(c) < 2 or len({self.ident_of.get(x.file, "u:" + x.file) for x in c}) < 2:
                    continue
                gid = len(self.sgroups)
                self.sgroups.append(c)
                for x in c:
                    self.sim_of[x.file] = gid

    def copies(self, e, areas):
        """[(entry, how)] of copies of e in the given areas."""
        out, seen = [], {e.file}
        g = self.ident_of.get(e.file)
        if g is not None:
            for x in self.groups[g]:
                if x.file not in seen and self.area[x.file] in areas:
                    out.append((x, "same file"))
                    seen.add(x.file)
        s = self.sim_of.get(e.file)
        if s is not None:
            how = "same photo" if e.rec.get("k") == "photo" else "same clip"
            for x in self.sgroups[s]:
                if x.file not in seen and self.area[x.file] in areas:
                    out.append((x, how))
                    seen.add(x.file)
        return out

    def holding_copies(self, e):
        """Copies of a file in the holding folder, anywhere outside it."""
        out, seen = [], {e.file}
        g = self.ident_of.get(e.file)
        if g is not None:
            for x in self.groups[g]:
                if x.file not in seen and self.area[x.file] != "holding":
                    out.append((x, "same file"))
                    seen.add(x.file)
        k = pc.shot_key(e.rec)
        if k:
            for x in self.by_shot.get(k, []):
                if x.file not in seen and (e.rec.get("k") != "photo" or same_photo(e, x)):
                    out.append((x, "same photo" if e.rec.get("k") == "photo" else "same clip"))
                    seen.add(x.file)
        if not out and e.rec.get("k") == "photo" and e.rec.get("w"):
            dims = {(e.rec.get("w"), e.rec.get("h")), (e.rec.get("h"), e.rec.get("w"))}
            base, se = pc.base_name(e.file), stem(e.file)
            for x in self.by_name.get(base, []):
                sx = stem(x.file)
                if (sx == se or sx == base or se == base) and (x.rec.get("w"), x.rec.get("h")) in dims:
                    out.append((x, "same name and size (date since changed)"))
        return out

    # ---- Photos folders and Videos events

    def photos_folder_of(self, path):
        d = os.path.dirname(path)
        if os.path.basename(d).lower() == "edits":
            d = os.path.dirname(d)
        return d

    def index_photos(self):
        lib = pc.Library(self.ctx.photos, self.cfg)
        for e in self.col.by_area["photos"]:
            lib.add(e, events=True)
            d = os.path.dirname(e.file)
            while pc.inside(d, self.ctx.photos) and d != self.ctx.photos:
                name = os.path.basename(d)
                if name.lower() != "edits":
                    self.photo_dirs.setdefault(name.lower(), d)
                d = os.path.dirname(d)
            day = rday(e.rec)
            if day:
                self.folder_days[self.photos_folder_of(e.file)].append(day)
        lib.build_ranges()
        self.lib = lib

    def folder_range(self, folder):
        if folder in self.lib.ranges:
            return self.lib.ranges[folder]
        days = self.folder_days.get(folder)
        if days:
            lo, hi = min(days), max(days)
            if (hi - lo).days <= self.cfg.max_event_days:
                return lo, hi
        return None

    def event_of(self, path):
        """(event folder, parts below it) for a file in the Videos folder: the
        folder directly in Videos, also when its name has no date ("Class
        Reunion/RAW/2025-10-18/..."), as videotidy and mediasort see it."""
        rel = os.path.relpath(os.path.dirname(path), self.vroot)
        parts = [] if rel == "." else rel.split("/")
        if parts:
            return os.path.join(self.vroot, parts[0]), parts[1:]
        return None, []

    def index_videos(self):
        if not self.vroot:
            return
        try:
            for name in os.listdir(self.vroot):
                full = os.path.join(self.vroot, name)
                if os.path.isdir(full) and not pc.skip_dir(name):
                    self.vevent_names.setdefault(name.lower(), full)
        except OSError:
            pass
        for e in self.col.by_area["videos"]:
            ev_path, rest = self.event_of(e.file)
            info = {"event": ev_path, "role": "top", "sub": "", "day": None}
            if ev_path is None:
                self.vinfo[e.file] = info
                continue
            ev = self.events.get(ev_path)
            if ev is None:
                ev = self.events[ev_path] = Event(ev_path)
                self.vevent_names.setdefault(ev.name.lower(), ev_path)
            if rest:
                role = self.mcfg.role_of(rest[0])
                info["sub"] = rest[0]
                if role:
                    info["role"] = role
                    ev.has.add(role)
                elif DAY_RE.match(rest[0]):
                    info["role"] = "other"
                    ev.day_outside.add(rest[0])
                else:
                    info["role"] = "other"
                    ev.other_subs.add(rest[0])
            ev.roles[info["role"]] += 1
            kind = e.rec.get("k")
            if kind == "video":
                ev.videos += 1
            else:
                ev.photos += 1
            ev.size += e.rec["s"]
            day = rday(e.rec)
            is_finished = kind == "video" and finished(e)
            if info["role"] not in ("edits", "trailers") and not is_finished:
                ev.see_day(day)          # recording dates only, not export dates
            if info["role"] == "raw":
                if len(rest) < 2:
                    ev.raw_no_day += 1
                else:
                    m = DAY_RE.match(rest[1])
                    if m:
                        try:
                            fday = dt.date(int(m.group(2)), int(m.group(3)), int(m.group(4)))
                        except ValueError:
                            fday = None
                        if fday:
                            info["day"] = fday
                            ev.day_folders.setdefault(fday, rest[1])
                            # the date inside an AVCHD clip is the camera's own day; other
                            # times may be off by a time zone
                            if day and abs((day - fday).days) > (0 if e.rec.get("ad") else 1):
                                ev.day_wrong.append((e, rest[1]))
                    else:
                        ev.raw_other_subs.add(rest[1])
            if kind == "video" and (is_finished or info["role"] in ("edits", "trailers")):
                ev.finals.append(e)
            self.vinfo[e.file] = info

    def photos_match(self, ev):
        name = ev.name.lower()
        if name in self.photo_dirs:
            return "same", [self.photo_dirs[name]]
        cands = []
        m = pc.DATE_PREFIX_RE.match(ev.name)
        if m:
            prefix = "%s-%s" % (m.group(1), m.group(2))
            cands += sorted(p for n, p in self.photo_dirs.items() if n.startswith(prefix))
        if ev.first:
            for f, (lo, hi) in sorted(self.lib.ranges.items()):
                if lo <= ev.last and hi >= ev.first and f not in cands:
                    cands.append(f)
        return ("similar", cands[:3]) if cands else ("none", [])

    def video_event_for(self, folder):
        """('same'|'similar'|'none', event path) for a Photos folder."""
        name = os.path.basename(folder).lower()
        if name in self.vevent_names:
            return "same", self.vevent_names[name]
        rng = self.folder_range(folder)
        if rng:
            for ev in self.events.values():
                if ev.first and ev.first <= rng[1] and ev.last >= rng[0]:
                    return "similar", ev.path
        return "none", None

    def video_dest(self, e):
        """Where a video from Photos would go in the Videos folder."""
        if not self.vroot:
            return ""
        folder = self.photos_folder_of(e.file)
        day = rday(e.rec)
        target = None
        if pc.inside(folder, self.ctx.photos) and folder != self.ctx.photos:
            kind, target = self.video_event_for(folder)
            if target is None:
                target = os.path.join(self.vroot, os.path.basename(folder))
        elif day:
            target = os.path.join(self.vroot, day.strftime("%Y-%m"))
        else:
            return ""
        if finished(e):            # finished films live in the film library
            films = self.roots.get("films") or []
            return os.path.join(films[0], os.path.basename(target)) if films else target
        raw = os.path.join(target, self.mcfg.raw)
        if not day:
            return raw
        ev = self.events.get(target)
        if ev and day in ev.day_folders:
            return os.path.join(raw, ev.day_folders[day])
        return os.path.join(raw, day.isoformat())

    def photo_dest(self, e):
        """(Photos folder, why) where a photo from the Videos folder would go."""
        info = self.vinfo.get(e.file) or {}
        ev = info.get("event")
        if ev and os.path.basename(ev).lower() in self.photo_dirs:
            return self.photo_dirs[os.path.basename(ev).lower()], "same name"
        day = rday(e.rec)
        if day:
            fs = self.lib.folders_for(day, pc.side_of(e.rec, self.cfg))
            if len(fs) == 1:
                return fs[0], "its date"
        if ev:
            return os.path.join(self.ctx.photos, os.path.basename(ev)), "new folder"
        if day:
            return os.path.join(self.ctx.photos, day.strftime("%Y-%m")), "new folder"
        return "", ""

    # ---- Premiere Pro projects

    def index_films(self):
        """Match each finished film to a video event and a Photos folder by
        year and title words (library folder names and the file name)."""
        self.film_match, self.event_films = {}, defaultdict(list)
        events = [(os.path.basename(p), p) for p in sorted(set(self.vevent_names.values()))]
        photo_dirs = sorted(set(self.photo_dirs.values()))
        for e in self.col.by_area["films"]:
            if e.rec.get("k") != "video":
                continue
            root = next((r for r in self.roots["films"] if pc.inside(e.file, r)), "")
            parts = os.path.relpath(e.file, root).split("/") if root else [os.path.basename(e.file)]
            levels = parts[:-1] + [os.path.splitext(parts[-1])[0]]
            years = set()
            for t in [os.path.basename(root)] + levels:
                years |= title_years(t)

            def best(cands):
                # the library's folder names first (top down), the file name last:
                # "Road Trip/Trailer/Denver.mp4" belongs to Road Trip
                cands = list(cands)
                for t in levels:
                    scored = [(sc, -len(name), path) for name, path in cands
                              for sc in [title_score(t, name, years)] if sc >= 0.6]
                    if scored:
                        return max(scored)[2]
                return None

            ev = ph = None
            for k in range(len(parts), 0, -1):          # [films] settings: the file, or a folder above it
                name = self.mcfg.film_events.get(" ".join("/".join(parts[:k]).lower().split()))
                if name:
                    ev = self.vevent_names.get(name.lower())
                    p = os.path.join(self.ctx.photos, name)
                    ph = p if os.path.isdir(p) else self.photo_dirs.get(name.lower())
                    break
            else:
                ev = best(events)
                ph = best((os.path.basename(p), p) for p in photo_dirs)
            self.film_match[e.file] = (ev, ph)
            if ev:
                self.event_films[ev].append(e)

    def trailer_copy_of(self, x):
        """The trailer listed in [trailers] that a video in Photos is the copy of: the same name
        (any extension; the copy is an .mp4) and the same length as a file of that name in the
        Videos folder or the library (where the trailer is now), else None."""
        if not hasattr(self, "_trailer_files"):
            stems = {stem(t) for t in self.mcfg.trailer_list}
            tails = [" ".join(t.lower().split()).split("/", 1)[-1] for t in self.mcfg.trailer_list]
            self._trailer_files = defaultdict(list)
            for f in self.col.by_area["videos"] + self.col.by_area["films"]:
                if f.rec.get("k") == "video" and stem(f.file) in stems:
                    self._trailer_files[stem(f.file)].append(f)
            for fs in self._trailer_files.values():      # the listed file first (the copy was made from it)
                fs.sort(key=lambda f: not any(" ".join(f.file.lower().split()).endswith("/" + t) for t in tails))
        for f in self._trailer_files.get(stem(x.file), ()):
            a, b = x.rec.get("du"), f.rec.get("du")
            if not (a and b) or abs(a - b) <= 2:
                return f
        return None

    def library_twin(self, x):
        """The library film a video in Photos is a copy of: the same name (any extension, a converted
        trailer is an .mp4) and the same length when both are known, else None."""
        if not hasattr(self, "_lib_stems"):
            self._lib_stems = defaultdict(list)
            for f in self.col.by_area["films"]:
                if f.rec.get("k") == "video":
                    self._lib_stems[stem(f.file).lower()].append(f)
        for f in self._lib_stems.get(stem(x.file).lower(), ()):
            a, b = x.rec.get("du"), f.rec.get("du")
            if not (a and b) or abs(a - b) <= 2:
                return f
        return None

    def empty_clip_candidates(self, e):
        """For an empty numbered clip (00028.MTS): (time before, time after,
        [likely full copies]). Candidates were recorded between the nearest
        neighbouring clips and aren't a copy of another numbered clip."""
        m = CLIP_NUM_RE.match(stem(e.file))
        if not m:
            return None, None, []
        if not hasattr(self, "_timed"):
            self._by_dir = defaultdict(list)
            self._timed = []
            for x in self.col.by_area["videos"]:
                if x.rec.get("k") != "video" or not x.rec["s"]:
                    continue
                self._by_dir[os.path.dirname(x.file)].append(x)
                t = clip_time(x.rec, x.file)
                if t:
                    self._timed.append((t, x))
            self._timed.sort(key=lambda p: (p[0], p[1].file))
        prefix, num = m.group(1).lower(), int(m.group(2))
        sib = {}
        for x in self._by_dir.get(os.path.dirname(e.file), []):
            mm = CLIP_NUM_RE.match(stem(x.file))
            if mm and mm.group(1).lower() == prefix and clip_time(x.rec, x.file):
                sib[int(mm.group(2))] = x
        before = [n for n in sib if n < num]
        after = [n for n in sib if n > num]
        tp = clip_time(sib[max(before)].rec, sib[max(before)].file) if before else None
        tn = clip_time(sib[min(after)].rec, sib[min(after)].file) if after else None
        if not tp and not tn:
            return None, None, []
        lo = tp or tn - dt.timedelta(hours=3)
        hi = tn or tp + dt.timedelta(hours=3)

        def numbered(x):
            mm = CLIP_NUM_RE.match(stem(x.file))
            return bool(mm and mm.group(1).lower() == prefix)

        out = []
        for t, x in self._timed:
            if t <= lo or t >= hi or numbered(x):
                continue
            g = self.ident_of.get(x.file)
            if g is not None and any(numbered(y) for y in self.groups[g] if y.rec["s"]):
                continue          # a copy of another numbered clip
            out.append(x)
        return tp, tn, out

    def index_names(self):
        for e in self.col.items:
            self.name_index[os.path.basename(e.file).lower()].append((e.file, self.area[e.file]))
        for path, area in self.col.audio:
            self.name_index[os.path.basename(path).lower()].append((path, area))

    def resolve(self, parts):
        cands = self.name_index.get(parts[-1].lower())
        if not cands:
            return None, "missing"

        def match_len(path):
            ep = path.split("/")
            n = 0
            while n < len(parts) and n < len(ep) and parts[-1 - n].lower() == ep[-1 - n].lower():
                n += 1
            return n

        scored = sorted(((match_len(p), -AREA_PRIO.get(a, 9), p) for p, a in cands), reverse=True)
        if scored[0][0] >= 2:
            return scored[0][2], "path"
        if len(cands) == 1:
            return cands[0][0], "name"
        return None, "unclear"

    def read_projects(self):
        for path in sorted(set(self.col.projects)):
            pr = Project(path)
            self.projects.append(pr)
            try:
                refs = project_refs(path)
            except (OSError, EOFError, zlib.error, ValueError) as err:
                pr.error = str(err)[:120] or err.__class__.__name__
                continue
            pr.refs = len(refs)
            label = self.rel(path)
            for key, forms in refs.items():
                hit, how = None, "missing"
                for raw, parts in forms:
                    p, h = self.resolve(parts)
                    if p:
                        hit, how = p, h
                        break
                    if h == "unclear":
                        how = "unclear"
                if hit:
                    pr.found.append((hit, how))
                    self.used_by[hit].add(label)
                elif how == "unclear":
                    cands = self.name_index.get(forms[0][1][-1].lower(), [])
                    pr.unclear.append((forms[0][0], len(cands)))
                    for p, _ in cands:
                        self.maybe_used[p].add(label)
                else:
                    pr.missing.append(forms[0][0])

    # ---- display

    def rel(self, path):
        if not path:
            return ""
        if pc.inside(path, self.ctx.photos):
            return "Photos" if path == self.ctx.photos else "Photos/" + os.path.relpath(path, self.ctx.photos)
        for r in self.roots["shared"]:
            if pc.inside(path, r):
                label = "Shared Space" if r == "/volume1/photo" else os.path.basename(r)
                return label if path == r else label + "/" + os.path.relpath(path, r)
        for r in self.roots["films"]:
            if pc.inside(path, r):
                label = os.path.basename(r)
                return label if path == r else label + "/" + os.path.relpath(path, r)
        if pc.inside(path, self.ctx.home):
            return os.path.relpath(path, self.ctx.home)
        return path

    def original_of(self, path):
        """Where a file in holding/<run>/removed/ came from."""
        for r in self.roots["holding"]:
            if pc.inside(path, r):
                rel = os.path.relpath(path, r)
                if rel.startswith("other/"):
                    return "/" + rel[len("other/"):]
                return os.path.join(self.ctx.home, rel)
        return ""


def project_refs(path):
    """{key: [(path as written, parts)]} for the media files a Premiere Pro
    project refers to (key: folder + file name, lower case)."""
    with open(path, "rb") as f:
        magic = f.read(2)
    opener = gzip.open if magic == b"\x1f\x8b" else open
    with opener(path, "rb") as f:
        data = f.read(MAX_PROJECT_BYTES)
    refs = OrderedDict()
    for m in REF_RE.finditer(data):
        raw = html.unescape(m.group(2).decode("utf-8", "replace")).strip()
        norm = raw.replace("\\", "/")
        if norm.lower().startswith("file:"):
            norm = urllib.parse.unquote(norm[5:])
        parts = [p for p in norm.split("/") if p and p not in (".", "..")]
        if not parts or ext_of(parts[-1]) not in MEDIA_REF_EXT:
            continue
        refs.setdefault("/".join(parts[-2:]).lower(), []).append((raw, parts))
    return refs


# --------------------------------------------------------------------------
# Report

EXTRA_CSS = """
table.list{border-collapse:collapse;background:#fff;border-radius:8px;width:100%;font-size:13px;margin:6px 0}
table.list th,table.list td{padding:5px 8px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
table.list th{font-weight:600;color:#555}
table.list td.n,table.sum td.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
table.list td.f{overflow-wrap:anywhere;min-width:180px}
table.list img{width:72px;height:54px;object-fit:cover;border-radius:4px;display:block}
.tag{display:inline-block;padding:0 6px;border-radius:9px;background:#ece7df;font-size:11px;margin:1px 2px;white-space:nowrap}
.keep{background:#dcefdc}.bad{background:#f6d9d3}
.note{background:#fff;border-left:3px solid #b9ae9c;padding:8px 12px;margin:8px 0;border-radius:0 8px 8px 0}
h3 .muted{font-weight:400}
"""


class Report(object):
    def __init__(self, an, previews, max_list):
        self.an = an
        self.p = []
        self.rows = []
        self.previews = previews
        self.max = max_list

    def add(self, s):
        self.p.append(s)

    def csv(self, section, finding, path, rec=None, other="", projects=None, albums=None):
        rec = rec or {}
        self.rows.append([section, finding, self.an.rel(path), rec.get("s", ""), (rec.get("d") or "")[:19],
                          other, "; ".join(sorted(projects or [])), "; ".join(albums or [])])

    def img(self, path, alt=None):
        uri = self.previews.src(path, alt)
        return '<img src="%s" alt="">' % uri if uri else ""

    def tags(self, e):
        out = []
        for pr in sorted(self.an.used_by.get(e.file, ())):
            out.append('<span class="tag">Premiere: %s</span>' % html.escape(os.path.basename(pr)))
        for a in self.an.albums.get(e.file, [])[:3]:
            out.append('<span class="tag">album: %s</span>' % html.escape(a))
        return "".join(out)

    def table(self, head, rows, total=None):
        if not rows:
            return
        self.add('<div class="wide"><table class="list"><tr>%s</tr>' % "".join("<th>%s</th>" % h for h in head))
        for r in rows[:self.max]:
            self.add("<tr>%s</tr>" % "".join(r))
        self.add("</table></div>")
        n = total if total is not None else len(rows)
        if n > self.max:
            self.add('<p class="muted">… and %d more in media.csv</p>' % (n - self.max))


def td(text, cls=""):
    return '<td%s>%s</td>' % (' class="%s"' % cls if cls else "", text)


def build(an, col, cfg, mcfg, notes, album_note, seconds):
    e = html.escape
    rel = an.rel
    rep = Report(an, Previews(cfg.report_thumbnails), mcfg.max_list)
    summary = []   # (label, count, bytes, anchor)

    # ------------------------------------------------------------ findings
    # Premiere project folders are on their own: a project keeps its own copies of clips, stills and stock
    # (by design); they are listed for information, never as copies that could go
    photos_in_videos = [x for x in col.by_area["videos"] if x.rec.get("k") == "photo"]
    s1_project = [(x, an.copies(x, LIB_AREAS)) for x in col.by_area["premiere"] if x.rec.get("k") == "photo"]
    s1_only, s1_copy, s1_mobile, s1_graphic = [], [], [], []
    for x in photos_in_videos:
        cs = an.copies(x, LIB_AREAS)
        if any(an.area[c.file] in ("photos", "shared") for c, _ in cs):
            s1_copy.append((x, cs))
        elif cs:
            s1_mobile.append((x, cs))
        elif ext_of(x.file) in GRAPHIC_EXT and not x.rec.get("model") and x.rec.get("ds") != "exif":
            s1_graphic.append(x)
        else:
            s1_only.append(x)

    s2 = OrderedDict([("copy", []), ("finished", []), ("premiere", []), ("other", [])])
    s2_trailer = []          # a library film's copy in its Photos event folder (album, On This Day): by design
    for x in col.by_area["photos"] + col.by_area["shared"]:
        if x.rec.get("k") != "video":
            continue
        twin = an.trailer_copy_of(x) or an.library_twin(x)
        if twin is not None:
            s2_trailer.append((x, twin))
            continue
        cs = an.copies(x, ("videos", "films"))      # a Premiere project's own copy doesn't count
        if cs:
            s2["copy"].append((x, cs))
        elif finished(x):
            s2["finished"].append((x, None))
        elif an.used_by.get(x.file):
            s2["premiere"].append((x, None))
        else:
            s2["other"].append((x, None))
    mobile_videos = [x for x in col.by_area["mobile"] if x.rec.get("k") == "video"]
    mobile_in_videos = [x for x in mobile_videos if an.copies(x, ("videos", "films"))]

    # copies between Photos and Videos are sections 1 and 2; here: several
    # copies on the same side
    dup_v, dup_p, dup_mobile, dup_f, dup_proj = [], [], 0, [], []
    for g in an.groups:
        members = [x for x in g if an.area[x.file] != "holding"]
        if any(an.area[x.file] == "films" for x in members) and len(members) > 1:
            dup_f.append(members)          # a film with copies: film section
            continue
        v = [x for x in g if an.area[x.file] == "videos"]
        pr = [x for x in g if an.area[x.file] == "premiere"]
        p = [x for x in g if an.area[x.file] in ("photos", "shared")]
        if len(v) > 1:
            dup_v.append(v)                # copies in the Videos folder itself
        if pr and len(v) + len(pr) > 1:
            dup_proj.append(pr + v)        # a project's own copies: information
        if len(p) > 1:
            dup_p.append(p)
        if p and any(an.area[x.file] == "mobile" for x in g):
            dup_mobile += 1
    sim_v, sim_p, sim_f = [], [], []
    for g in an.sgroups:
        if any(an.area[x.file] == "films" for x in g):
            sim_f.append(g)
            continue
        v = [x for x in g if an.area[x.file] == "videos"]
        p = [x for x in g if an.area[x.file] in ("photos", "shared")]
        if len(v) > 1 and len({an.ident_of.get(x.file, "u:" + x.file) for x in v}) > 1:
            sim_v.append(v)
        if len(p) > 1 and len({an.ident_of.get(x.file, "u:" + x.file) for x in p}) > 1:
            sim_p.append(p)

    hold_ok, hold_videos, hold_none = [], [], []
    for x in col.by_area["holding"]:
        cs = an.holding_copies(x)
        if any(an.area[c.file] in LIB_AREAS for c, _ in cs):
            hold_ok.append(x)
        elif cs:
            hold_videos.append((x, cs))
        else:
            hold_none.append(x)

    def size_of(items):
        return sum((i[0] if isinstance(i, tuple) else i).rec["s"] for i in items)

    def keepers(g):
        """The copy to keep; in Photos one per space (a copy in Shared Space is
        usually there on purpose)."""
        def score(x):
            info = an.vinfo.get(x.file) or {}
            day, fday = rday(x.rec), info.get("day")
            return (not an.used_by.get(x.file), not an.albums.get(x.file),
                    AREA_PRIO.get(an.area[x.file], 9),
                    0 if info.get("role") in ("raw", "edits", "stills", "trailers") else 1,
                    bool(day and fday and abs((day - fday).days) > 1),     # wrong day folder
                    not pc.NAME_DT_RE.search(stem(x.file)),                 # no date and time in the name
                    pc.is_edit(x), len(x.file), x.file)
        spaces = defaultdict(list)
        for x in g:
            spaces["shared" if an.area[x.file] == "shared" else "one"].append(x)
        return sorted((min(xs, key=score) for xs in spaces.values()), key=score)

    def free_of(groups):
        return sum(g[0].rec["s"] * (len(g) - len(keepers(g))) for g in groups)

    # ------------------------------------------------------------ header
    rep.add('<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Photos and videos</title><style>%s%s</style></head><body><main>' % (pc.CSS, EXTRA_CSS))
    rep.add("<h1>Photos and videos: where they are</h1>")
    checked = ", ".join("%s (%d)" % (AREA_LABEL[a], len(col.by_area[a])) for a in AREAS if col.by_area[a])
    rep.add('<p class="muted">%s · %s · mediacheck %s · %s · %d min. Read-only: nothing was changed.</p>'
            % (e(dt.datetime.now().strftime("%Y-%m-%d %H:%M")), e(checked), VERSION, e(album_note),
               round(seconds / 60.0)))
    for n in notes:
        rep.add('<div class="warn">%s</div>' % e(n))
    summary_at = len(rep.p)
    rep.add("")  # summary goes here

    # ------------------------------------------------------------ 1. photos in Videos
    rep.add('<h2 id="s1">1. Photos in the Videos folder (%d)</h2>' % len(photos_in_videos))
    rep.add('<p class="muted">Synology Photos only shows what is in Photos and Shared Space. A photo that is '
            'only in the Videos folder is invisible there (and in On This Day). Stills a video uses live in its '
            'Premiere project folder: those are listed at the end of this section, for information.</p>')
    if an.vroot is None:
        rep.add('<p>The Videos folder was not found, so this part was skipped.</p>')

    def place_of(x):
        info = an.vinfo.get(x.file)
        if info and info.get("event"):
            return os.path.join(info["event"], info["sub"]) if info.get("sub") else info["event"]
        return os.path.dirname(x.file)

    summary.append(("Photos only in the Videos folder (not in Synology Photos)", len(s1_only),
                    size_of(s1_only), "s1a"))
    summary.append(("Photos in the Videos folder that are also in Photos", len(s1_copy), size_of(s1_copy), "s1b"))
    if s1_only:
        rep.add('<h3 id="s1a">Only in the Videos folder (%d, %s)</h3>' % (len(s1_only), pc.human(size_of(s1_only))))
        rep.add('<p class="muted">Grouped by folder. "Would go to" is the Photos folder with the same name as the '
                'video event, else the one whose dates cover the photo.</p>')
        groups = OrderedDict()
        for x in sorted(s1_only, key=lambda i: i.file):
            groups.setdefault(place_of(x), []).append(x)
        for place, xs in groups.items():
            dests = Counter()
            for x in xs:
                d, why = an.photo_dest(x)
                dests[(d, why)] += 1
                rep.csv("photo in Videos", "only in Videos", x.file, x.rec,
                        "would go to %s (%s)" % (rel(d), why) if d else "", an.used_by.get(x.file))
            (d, why), _ = dests.most_common(1)[0]
            used = sum(1 for x in xs if an.used_by.get(x.file))
            rep.add('<details><summary><b>%s</b> · %s · %s%s%s</summary>' % (
                e(rel(place)), plural(len(xs), "photo"), pc.human(size_of(xs)),
                (" · would go to <b>%s</b> (%s)" % (e(rel(d)), e(why))) if d else "",
                (' · <span class="tag">%d used by Premiere</span>' % used) if used else ""))
            rep.add('<div class="grid" style="margin-top:8px">')
            for x in xs[:8]:
                rep.add('<div class="card">%s<div style="margin-top:4px">%s</div><span class="muted">%s</span>%s'
                        '</div>' % (rep.img(x.file) or '<div class="noimg">no preview</div>',
                                    e(os.path.basename(x.file)), e(fmt_date(x.rec)), rep.tags(x)))
            rep.add('</div><ul class="files">%s</ul></details>' % "".join(
                "<li>%s</li>" % e(rel(x.file)) for x in xs[:rep.max]))
    if s1_copy:
        rep.add('<h3 id="s1b">Also in Photos (%d, %s)</h3>' % (len(s1_copy), pc.human(size_of(s1_copy))))
        rep.add('<p class="muted">These are copies: the photo is already visible in Synology Photos, so the copy '
                'in the Videos folder can go (Media sort does that).</p>')
        groups = OrderedDict()
        for x, cs in sorted(s1_copy, key=lambda i: i[0].file):
            groups.setdefault(place_of(x), []).append((x, cs))
        rows = []
        for place, xs in groups.items():
            where = Counter(rel(os.path.dirname(cs[0][0].file)) for x, cs in xs)
            used = sum(1 for x, cs in xs if an.used_by.get(x.file))
            rows.append([td(e(rel(place)), "f"), td(str(len(xs)), "n"), td(pc.human(size_of(xs)), "n"),
                         td("<br>".join("%s (%d)" % (e(w), n) for w, n in where.most_common(4))),
                         td(str(used) if used else "", "n")])
            for x, cs in xs:
                rep.csv("photo in Videos", "also in Photos (%s)" % cs[0][1], x.file, x.rec,
                        "; ".join(rel(c.file) for c, _ in cs[:3]), an.used_by.get(x.file))
        rep.table(["Folder in Videos", "Photos", "Size", "Copies are in", "Used by Premiere"], rows)
    if s1_mobile:
        rep.add('<h3>Copy only in MobileBackup (%d)</h3>' % len(s1_mobile))
        rep.add('<p class="muted">Visible in Synology Photos, but only as a phone backup, not in one of your '
                'folders.</p>')
        rows = []
        for x, cs in s1_mobile:
            rows.append([td(e(rel(x.file)), "f"), td(e(rel(cs[0][0].file)), "f"), td(e(fmt_date(x.rec)))])
            rep.csv("photo in Videos", "copy only in MobileBackup", x.file, x.rec, rel(cs[0][0].file),
                    an.used_by.get(x.file))
        rep.table(["In Videos", "In MobileBackup", "Date"], rows)
    if s1_graphic:
        rep.add('<h3>Graphics and screenshots (%d)</h3>' % len(s1_graphic))
        rep.add('<p class="muted">PNG/GIF files without camera data: usually titles, logos or maps for a video. '
                'Fine where they are.</p>')
        per = Counter()
        size = Counter()
        for x in s1_graphic:
            per[place_of(x)] += 1
            size[place_of(x)] += x.rec["s"]
            rep.csv("photo in Videos", "graphic or screenshot", x.file, x.rec, "", an.used_by.get(x.file))
        rep.table(["Folder", "Files", "Size"], [[td(e(rel(k)), "f"), td(str(n), "n"), td(pc.human(size[k]), "n")]
                                                for k, n in per.most_common()])
    if photos_in_videos and not (s1_only or s1_copy or s1_mobile or s1_graphic):
        rep.add("<p>None.</p>")
    if not photos_in_videos and an.vroot:
        rep.add("<p>No photos in the Videos folder.</p>")
    if s1_project:
        n_copy = sum(1 for x, cs in s1_project if cs)
        rep.add('<h3 id="s1p">In your Premiere project folders (%d, %s): information</h3>' % (
            len(s1_project), pc.human(size_of(s1_project))))
        rep.add('<p class="muted">Stills, stock and exports a project keeps in its own folder. A project is on '
                'its own: its copies of photos that are also in Photos (%d here) stay with it. Nothing to do.</p>'
                % n_copy)
        per, size, used, copied = Counter(), Counter(), Counter(), Counter()
        for x, cs in s1_project:
            k = os.path.dirname(x.file)
            per[k] += 1
            size[k] += x.rec["s"]
            used[k] += 1 if an.used_by.get(x.file) else 0
            copied[k] += 1 if cs else 0
            rep.csv("Premiere project", "photo in a project folder" + (" (also in %s)" % AREA_LABEL[an.area[
                cs[0][0].file]] if cs else ""), x.file, x.rec, "; ".join(rel(c.file) for c, _ in cs[:2]),
                an.used_by.get(x.file))
        rep.table(["Folder", "Photos", "Size", "Also in Photos or MobileBackup", "Used by Premiere"],
                  [[td(e(rel(k)), "f"), td(str(n), "n"), td(pc.human(size[k]), "n"),
                    td(str(copied[k]) if copied[k] else "", "n"), td(str(used[k]), "n")]
                   for k, n in sorted(per.items())])

    # ------------------------------------------------------------ 2. videos in Photos
    n2 = sum(len(v) for v in s2.values())
    rep.add('<h2 id="s2">2. Videos in Photos (%d)</h2>' % n2)
    rep.add('<p class="muted">Videos in your Photos folders and Shared Space. MobileBackup is left out (it is the '
            'phone backup): it holds %d videos, %d of them also in the Videos folder. Moving a file that a '
            'Premiere project uses makes it "offline" in that project until you relink it in Premiere.</p>'
            % (len(mobile_videos), len(mobile_in_videos)))
    summary.append(("Videos in Photos that are also in the Videos folder or film library", len(s2["copy"]),
                    size_of(s2["copy"]), "s2a"))
    summary.append(("Finished videos in Photos (made with an editing program)", len(s2["finished"]),
                    size_of(s2["finished"]), "s2b"))
    summary.append(("Videos in Photos used by a Premiere project", len(s2["premiere"]),
                    size_of(s2["premiere"]), "s2c"))
    summary.append(("Other videos in Photos", len(s2["other"]), size_of(s2["other"]), "s2d"))
    if s2_trailer:
        summary.append(("Trailers in their Photos event folder (copies: information)",
                        len(s2_trailer), size_of(s2_trailer), "s2t"))

    def vrow(x, extra):
        return [td(rep.img(x.file)), td(e(rel(x.file)) + rep.tags(x), "f")] + extra + [
            td(e(fmt_date(x.rec))), td(fmt_len(x.rec.get("du")), "n"), td(pc.human(x.rec["s"]), "n")]

    if s2["copy"]:
        rep.add('<h3 id="s2a">Also in the Videos folder or film library (%d, %s)</h3>' % (len(s2["copy"]),
                                                                           pc.human(size_of(s2["copy"]))))
        rep.add('<p class="muted">The same file (or the same recording) exists in both. Keep the Photos copy '
                'only if you want to see the clip in Synology Photos.</p>')
        rows = []
        for x, cs in sorted(s2["copy"], key=lambda i: i[0].file):
            rows.append(vrow(x, [td("<br>".join("%s <span class=\"muted\">(%s)</span>" % (e(rel(c.file)), e(h))
                                               for c, h in cs[:3]), "f")]))
            rep.csv("video in Photos", "also in %s (%s)" % (AREA_LABEL[an.area[cs[0][0].file]], cs[0][1]),
                    x.file, x.rec,
                    "; ".join(rel(c.file) for c, _ in cs[:3]), an.used_by.get(x.file), an.albums.get(x.file))
        rep.table(["", "In Photos", "Copy in", "Date", "Length", "Size"], rows)
    if s2["finished"]:
        rep.add('<h3 id="s2b">Finished videos (%d, %s)</h3>' % (len(s2["finished"]),
                                                                 pc.human(size_of(s2["finished"]))))
        rep.add('<p class="muted">Made with an editing program. Finished films live in the film library '
                '(<code>%s</code>), where Plex finds them; Media sort moves them there.</p>'
                % e(", ".join(rel(r) for r in an.roots["films"]) or "finals_folders"))
        rows = []
        for x, _ in sorted(s2["finished"], key=lambda i: i[0].file):
            d = an.video_dest(x)
            rows.append(vrow(x, [td(e(made_with(x))), td(e(rel(d)), "f")]))
            rep.csv("video in Photos", "finished video (%s)" % made_with(x), x.file, x.rec,
                    "would go to %s" % rel(d) if d else "", an.used_by.get(x.file), an.albums.get(x.file))
        rep.table(["", "In Photos", "Made with", "Would go to", "Date", "Length", "Size"], rows)
    if s2["premiere"]:
        rep.add('<h3 id="s2c">Used by a Premiere project (%d, %s)</h3>' % (len(s2["premiere"]),
                                                                            pc.human(size_of(s2["premiere"]))))
        rep.add('<p class="muted">Raw material by definition. After moving them, relink in Premiere.</p>')
        rows = []
        for x, _ in sorted(s2["premiere"], key=lambda i: i[0].file):
            d = an.video_dest(x)
            rows.append(vrow(x, [td(e(rel(d)), "f")]))
            rep.csv("video in Photos", "used by Premiere", x.file, x.rec, "would go to %s" % rel(d) if d else "",
                    an.used_by.get(x.file), an.albums.get(x.file))
        rep.table(["", "In Photos", "Would go to", "Date", "Length", "Size"], rows)
    if s2["other"]:
        rep.add('<h3 id="s2d">Other videos (%d, %s)</h3>' % (len(s2["other"]), pc.human(size_of(s2["other"]))))
        rep.add('<p class="muted">Not in the Videos folder, not used by a project. Grouped by Photos folder, with '
                'the video event of the same trip if there is one: clips next to an existing video event are '
                'likely raw material; the rest are clips you may simply want to watch in Synology Photos.</p>')
        groups = OrderedDict()
        for x, _ in sorted(s2["other"], key=lambda i: i[0].file):
            groups.setdefault(an.photos_folder_of(x.file), []).append(x)
        for folder, xs in groups.items():
            kind, ev = an.video_event_for(folder) if folder != an.ctx.photos else ("none", None)
            evtext = {"same": "video event with the same name: <b>%s</b>",
                      "similar": "video event on the same dates: <b>%s</b>",
                      "none": "no video event"}[kind]
            if ev:
                evtext = evtext % e(rel(ev))
            rep.add('<details><summary><b>%s</b> · %s · %s · %s</summary>' % (
                e(rel(folder)), plural(len(xs), "video"), pc.human(size_of(xs)), evtext))
            rows = []
            for x in xs:
                d = an.video_dest(x)
                rows.append(vrow(x, [td(e(fmt_res(x.rec)))]))
                rep.csv("video in Photos", "other video (%s)" % ("next to video event " + rel(ev) if ev
                                                                 else "no video event"),
                        x.file, x.rec, "would go to %s" % rel(d) if d else "", an.used_by.get(x.file),
                        an.albums.get(x.file))
            rep.table(["", "File", "Resolution", "Date", "Length", "Size"], rows)
            rep.add("</details>")
    if not n2:
        rep.add("<p>No videos in your Photos folders or Shared Space%s.</p>" % (
            " apart from the trailer copies below" if s2_trailer else ""))
    if s2_trailer:
        rep.add('<h3 id="s2t">Trailers in their Photos event folder (%d, %s): information</h3>' % (
            len(s2_trailer), pc.human(size_of(s2_trailer))))
        rep.add('<p class="muted">Copies of the trailers listed in [trailers] (or of library films), so they show '
                'in the event\'s album and in On This Day (dated the event\'s last day). The original stays where '
                'it is. Nothing to do.</p>')
        rows = []
        for x, twin in sorted(s2_trailer, key=lambda i: i[0].file):
            rows.append([td(e(rel(x.file)), "f"), td(e(rel(twin.file)), "f"), td(e(fmt_date(x.rec))),
                         td(fmt_len(x.rec.get("du")), "n"), td(pc.human(x.rec["s"]), "n")])
            rep.csv("video in Photos", "copy of a trailer (by design)", x.file, x.rec, rel(twin.file))
        rep.table(["In Photos", "Copy of", "Date", "Length", "Size"], rows)

    # ------------------------------------------------------------ 3. film library
    films = sorted((x for x in col.by_area["films"] if x.rec.get("k") == "video"), key=lambda x: x.file)
    n_ev_films = len(an.event_films)

    def film_keep(g):
        lib = sorted((x for x in g if an.area[x.file] == "films"), key=lambda x: (len(x.file), x.file))
        used = [x for x in g if an.area[x.file] != "films" and an.used_by.get(x.file)]
        return lib[:1] + used

    free_f = sum(g[0].rec["s"] * (len(g) - len(film_keep(g))) for g in dup_f)
    summary.append(("Finished films in the film library", len(films), size_of(films), "sf"))
    summary.append(("Video events with a finished film in the library", n_ev_films, None, "sf"))
    summary.append(("Copies of library films elsewhere: groups (could free)", len(dup_f), free_f, "sf2"))
    rep.add('<h2 id="sf">3. Finished films (film library, %d)</h2>' % len(films))
    if not an.roots["films"]:
        rep.add('<p>No film library checked (setting <code>finals_folders</code> in the <code>[media]</code> '
                'section).</p>')
    else:
        rep.add('<p class="muted">Your finished films in %s. Each is matched to its video event and Photos folder by '
                'year and title words (from the library folders and the file name). "Copies" are the same file, or '
                'the same recording, somewhere else.</p>' % e(", ".join(rel(r) for r in an.roots["films"])))
        blocks = OrderedDict()
        for x in films:
            root = next((r for r in an.roots["films"] if pc.inside(x.file, r)), os.path.dirname(x.file))
            sub = os.path.relpath(x.file, root).split("/")
            blocks.setdefault(os.path.join(root, sub[0]) if len(sub) > 1 else root, []).append(x)
        for top, xs in blocks.items():
            n_ev = sum(1 for x in xs if an.film_match.get(x.file, (None, None))[0])
            rep.add('<details><summary><b>%s</b> · %s · %s · %d with a video event</summary>' % (
                e(rel(top)), plural(len(xs), "file"), pc.human(size_of(xs)), n_ev))
            rows = []
            for x in xs:
                ev, ph = an.film_match.get(x.file, (None, None))
                cs = an.copies(x, tuple(a for a in AREAS if a not in ("films", "holding")))
                rows.append([td(e(os.path.relpath(x.file, top)), "f"),
                             td(e(rel(ev)) if ev else '<span class="muted">none</span>', "f"),
                             td(e(rel(ph)) if ph else '<span class="muted">none</span>', "f"),
                             td(fmt_len(x.rec.get("du")), "n"), td(pc.human(x.rec["s"]), "n"),
                             td("<br>".join("%s <span class=\"muted\">(%s)</span>" % (e(rel(c.file)), e(h))
                                            for c, h in cs[:3]), "f")])
                rep.csv("film library", "finished film", x.file, x.rec,
                        "video event: %s | Photos: %s" % (rel(ev) if ev else "none", rel(ph) if ph else "none"),
                        an.used_by.get(x.file))
            rep.table(["Film", "Video event", "Photos folder", "Length", "Size", "Copies elsewhere"], rows)
            rep.add("</details>")
        if dup_f:
            rep.add('<h3 id="sf2">Copies of library films elsewhere (%s, could free %s)</h3>'
                    % (plural(len(dup_f), "group"), pc.human(free_f)))
            rep.add('<p class="muted">Identical files. Suggested: keep the library copy (and any copy a Premiere '
                    'project uses).</p>')
            rows = []
            for g in sorted(dup_f, key=lambda g: -g[0].rec["s"]):
                ks = film_keep(g)
                cells = []
                for x in sorted(g, key=lambda i: (i not in ks, i.file)):
                    cells.append("%s%s%s" % (e(rel(x.file)), ' <span class="tag keep">keep</span>' if x in ks else "",
                                             rep.tags(x)))
                    rep.csv("film library", "copy of a library film" + (" (keep)" if x in ks else ""), x.file, x.rec,
                            "" if x in ks else "keep: " + "; ".join(rel(k.file) for k in ks), an.used_by.get(x.file))
                rows.append([td("<br>".join(cells), "f"), td(pc.human(g[0].rec["s"]), "n"),
                             td(pc.human(g[0].rec["s"] * (len(g) - len(ks))), "n")])
            rep.table(["Files", "Size each", "Could free"], rows)
        if sim_f:
            rep.add('<h3>Probably the same film elsewhere (%s, please check)</h3>' % plural(len(sim_f), "group"))
            rows = []
            for g in sim_f:
                rows.append([td("<br>".join("%s <span class=\"muted\">%s · %s</span>" % (
                    e(rel(x.file)), pc.human(x.rec["s"]), e(fmt_res(x.rec))) for x in g), "f"),
                    td(fmt_len(g[0].rec.get("du")), "n")])
                for x in g:
                    rep.csv("film library", "probably the same film", x.file, x.rec,
                            "; ".join(rel(y.file) for y in g if y is not x))
            rep.table(["Files", "Length"], rows)

    # ------------------------------------------------------------ 4. duplicates
    rep.add('<h2 id="s3">4. Duplicates</h2>')
    rep.add('<p class="muted">"Identical" = the same file, byte for byte. "Probably the same" = the same '
            'recording time and length (videos), or the same camera, second and name (photos), but not the same '
            'file: a converted or re-saved copy. Suggested copy to keep: <span class="tag keep">keep</span> '
            '(used by Premiere or in an album first, then inside an event\'s layout folders, then the shorter '
            'path).</p>')
    summary.append(("Identical files in the Videos folder: groups (could free)", len(dup_v), free_of(dup_v), "s3a"))
    proj_bytes = sum(x.rec["s"] for g in dup_proj for x in g if an.area[x.file] == "premiere") + \
        sum(x.rec["s"] for x, cs in s1_project if cs)
    summary.append(("Premiere projects: their own copies of clips and photos (information)",
                    sum(1 for g in dup_proj for x in g if an.area[x.file] == "premiere") +
                    sum(1 for x, cs in s1_project if cs), proj_bytes, "s3p"))
    summary.append(("Identical files in Photos: groups (could free)", len(dup_p), free_of(dup_p), "s3c"))
    summary.append(("Probably the same clip or photo, not identical: groups", len(sim_v) + len(sim_p), None, "s3b"))

    def group_rows(groups, section, finding):
        rows = []
        for g in sorted(groups, key=lambda g: -free_of([g])):
            ks = keepers(g)
            cells = []
            for x in sorted(g, key=lambda i: i not in ks):
                cells.append("%s%s%s" % (e(rel(x.file)), ' <span class="tag keep">keep</span>' if x in ks else "",
                                         rep.tags(x)))
                rep.csv(section, finding + (" (keep)" if x in ks else ""), x.file, x.rec,
                        "" if x in ks else "keep: " + "; ".join(rel(k.file) for k in ks),
                        an.used_by.get(x.file), an.albums.get(x.file))
            rows.append([td(rep.img(ks[0].file)), td("<br>".join(cells), "f"), td(pc.human(g[0].rec["s"]), "n"),
                         td(pc.human(free_of([g])), "n")])
        return rows

    if dup_v:
        rep.add('<h3 id="s3a">Identical files in the Videos folder (%s, could free %s)</h3>'
                % (plural(len(dup_v), "group"), pc.human(free_of(dup_v))))
        rep.table(["", "Files", "Size each", "Could free"], group_rows(dup_v, "duplicate in Videos", "identical"))
    if sim_v:
        rep.add('<h3 id="s3b">Probably the same clip or photo in the Videos folder (%s, please check)</h3>'
                % plural(len(sim_v), "group"))
        rows = []
        for g in sim_v:
            rows.append([td("<br>".join("%s <span class=\"muted\">%s · %s</span>%s" % (
                e(rel(x.file)), pc.human(x.rec["s"]), e(fmt_res(x.rec)), rep.tags(x)) for x in g), "f"),
                td(fmt_len(g[0].rec.get("du")), "n"), td(e(fmt_date(g[0].rec)))])
            for x in g:
                rep.csv("duplicate in Videos", "probably the same clip", x.file, x.rec,
                        "; ".join(rel(y.file) for y in g if y is not x), an.used_by.get(x.file))
        rep.table(["Files", "Length", "Recorded"], rows)
    if dup_p:
        rep.add('<h3 id="s3c">Identical files in Photos (%s, could free %s)</h3>'
                % (plural(len(dup_p), "group"), pc.human(free_of(dup_p))))
        both = [g for g in dup_p if {an.area[x.file] for x in g} == {"photos", "shared"}]
        mine = [g for g in dup_p if g not in both]
        if both:
            rep.add('<p class="muted">%s in both your Photos and Shared Space. One copy in each is kept: a copy '
                    'in Shared Space is usually there on purpose (shared with the family).</p>'
                    % plural(len(both), "group is", "groups are"))
        pairs = defaultdict(lambda: [0, 0])
        for g in mine + both:
            key = " ↔ ".join(sorted({rel(os.path.dirname(x.file)) for x in g}))
            pairs[key][0] += 1
            pairs[key][1] += free_of([g])
        rep.table(["Folders", "Groups", "Could free"],
                  [[td(e(k), "f"), td(str(v[0]), "n"), td(pc.human(v[1]), "n")]
                   for k, v in sorted(pairs.items(), key=lambda kv: -kv[1][1])])
        rep.add("<details><summary>all groups</summary>")
        rep.table(["", "Files", "Size each", "Could free"], group_rows(mine + both, "duplicate in Photos",
                                                                       "identical"))
        rep.add("</details>")
    if sim_p:
        rep.add('<h3>Probably the same photo in Photos (%s, please check)</h3>' % plural(len(sim_p), "group"))
        rows = []
        for g in sim_p:
            rows.append([td(rep.img(g[0].file)), td("<br>".join("%s <span class=\"muted\">%s · %s</span>%s" % (
                e(rel(x.file)), e(fmt_res(x.rec)), pc.human(x.rec["s"]), rep.tags(x)) for x in g), "f"),
                td(e(fmt_date(g[0].rec)))])
            for x in g:
                rep.csv("duplicate in Photos", "probably the same photo", x.file, x.rec,
                        "; ".join(rel(y.file) for y in g if y is not x), an.used_by.get(x.file),
                        an.albums.get(x.file))
        rep.table(["", "Files", "Taken"], rows)
    if dup_mobile:
        rep.add('<p class="muted">Also %s where MobileBackup holds a copy of a photo in your folders: '
                'photocleanup\'s <code>scan</code> + <code>apply</code> clears those.</p>' % plural(dup_mobile, "group"))
    if not (dup_v or sim_v or dup_p or sim_p):
        rep.add("<p>No duplicates found.</p>")
    if dup_proj:
        rep.add('<h3 id="s3p">Copies your Premiere projects keep (%s, %s): information</h3>' % (
            plural(len(dup_proj), "group"),
            pc.human(sum(x.rec["s"] for g in dup_proj for x in g if an.area[x.file] == "premiere"))))
        rep.add('<p class="muted">A project is on its own: footage copied into it, stock used by two projects, a '
                'still in two of its folders. These copies stay with their project; nothing to free.</p>')
        rows = []
        for g in sorted(dup_proj, key=lambda g: -g[0].rec["s"]):
            rows.append([td("<br>".join("%s%s" % (e(rel(x.file)), rep.tags(x)) for x in
                                        sorted(g, key=lambda i: (an.area[i.file] != "videos", i.file))), "f"),
                         td(pc.human(g[0].rec["s"]), "n")])
            for x in g:
                rep.csv("Premiere project", "copy a project keeps", x.file, x.rec,
                        "; ".join(rel(y.file) for y in g if y is not x), an.used_by.get(x.file))
        rep.add("<details><summary>%s</summary>" % plural(len(dup_proj), "group"))
        rep.table(["Files", "Size each"], rows)
        rep.add("</details>")

    # ------------------------------------------------------------ 4. Videos layout
    rep.add('<h2 id="s4">5. Videos folder layout (%s)</h2>' % plural(len(an.events), "event"))
    rep.add('<p class="muted">The rule: <code>Videos/&lt;event&gt;/%s/YYYY-MM-DD/</code>, the '
            'raw clips of each recording day; the event has the name of its Photos folder. Finished films and '
            'trailers live in the film library ("Film (library)"); older versions and source clips may stay in '
            'the event\'s Edit or Trailer folders. Video tidy and Media sort keep this layout; files a Premiere '
            'project uses follow too and are relinked in Premiere.</p>' % e(mcfg.raw))
    loose = [x for x in col.by_area["videos"] if (an.vinfo.get(x.file) or {}).get("event") is None]
    if loose:
        rep.add('<p>%s directly in the Videos folder, outside any event folder.</p>' % plural(
            len(loose), "file sits", "files sit"))
        for x in loose:
            rep.csv("Videos layout", "directly in the Videos folder", x.file, x.rec)
    rows = []
    n_same = n_similar = n_none = 0
    for ev in sorted(an.events.values(), key=lambda v: v.name.lower()):
        kind, cands = an.photos_match(ev)
        if kind == "same":
            ptext = '<span class="tag keep">same name</span>'
            n_same += 1
        elif kind == "similar":
            ptext = "similar: " + "<br>".join(e(rel(c)) for c in cands)
            n_similar += 1
        else:
            ptext = '<span class="muted">none</span>'
            n_none += 1
        issues = []
        if not pc.DATE_PREFIX_RE.match(ev.name):
            issues.append("name has no YYYY-MM date")
        if ev.videos and "raw" not in ev.has:
            issues.append("no %s folder" % mcfg.raw)
        if ev.roles.get("top"):
            issues.append("%s directly in the event folder" % plural(ev.roles["top"], "file"))
        if ev.day_outside:
            issues.append("%s not inside %s" % (plural(len(ev.day_outside), "day folder"), mcfg.raw))
        if ev.other_subs:
            issues.append("other subfolders: %s" % ", ".join(sorted(ev.other_subs)[:5]))
        if ev.raw_no_day:
            issues.append("%s: %s without a day folder" % (mcfg.raw, plural(ev.raw_no_day, "file")))
        if ev.raw_other_subs:
            issues.append("%s subfolders without a date: %s" % (mcfg.raw, ", ".join(sorted(ev.raw_other_subs)[:4])))
        if ev.day_wrong:
            issues.append("%s in a day folder that doesn't match the recording date" % plural(len(ev.day_wrong),
                                                                                             "file"))
            for x, sub in ev.day_wrong:
                rep.csv("Videos layout", "recorded on another day than its day folder", x.file, x.rec, sub)
        if ev.finals:
            issues.append("%s here (versions kept in Videos: information)" % plural(
                len(ev.finals), "finished video or trailer", "finished videos or trailers"))
            for x in ev.finals:
                rep.csv("Videos layout", "finished video or trailer in the Videos folder (%s)" % (
                    made_with(x) or (an.vinfo.get(x.file) or {}).get("sub", "")), x.file, x.rec,
                    "kept in Videos (information)")
        dates = ""
        if ev.first:
            dates = ev.first.isoformat() if ev.first == ev.last else "%s to %s" % (ev.first, ev.last)
        fl = an.event_films.get(ev.path)
        ftext = "<br>".join('<span class="tag keep">film</span> %s' % e(os.path.basename(x.file)) for x in fl) \
            if fl else '<span class="muted">none</span>'
        rows.append([td(e(ev.name), "f"), td(ptext, "f"), td(ftext, "f"), td(str(ev.videos), "n"),
                     td(str(ev.photos), "n"),
                     td(pc.human(ev.size), "n"), td(e(dates)), td(e("; ".join(issues)) if issues else "✓")])
        rep.csv("Videos layout", "; ".join(issues) or "ok", ev.path, {"s": ev.size},
                "Photos folder: %s" % (kind if kind != "similar" else "similar: " + "; ".join(rel(c) for c in cands)))
    summary.append(("Video events with a Photos folder of the same name", n_same, None, "s4"))
    summary.append(("Video events without one (similar / none)", n_similar + n_none, None, "s4"))
    rep.table(["Event", "Photos folder", "Film (library)", "Videos", "Photos", "Size", "Dates", "Notes"], rows)
    if not an.events and an.vroot:
        rep.add("<p>No event folders with photos or videos found.</p>")

    # ------------------------------------------------------------ 5. Premiere projects
    rep.add('<h2 id="s5">6. Premiere Pro projects (%d)</h2>' % len(an.projects))
    missing_total = sum(len(p.missing) for p in an.projects)
    summary.append(("Premiere projects (%s they use not found)" % plural(missing_total, "file"), len(an.projects),
                    None, "s5"))
    if an.projects:
        rep.add('<p class="muted">What each project refers to, matched to the files on the NAS by folder and file '
                'name (a project made on Windows or the Mac points to other paths, so the tail of the path '
                'decides). "Missing" = no file of that name anywhere; "unclear" = several files of that name, '
                'none in a matching folder. Auto-save copies are left out.</p>')
        rows = []
        for pr in an.projects:
            where = Counter(an.area.get(p, "other") for p, _ in pr.found)
            inphotos = where["photos"] + where["shared"] + where["mobile"]
            rows.append([td(e(pr.name), "f"), td(e(rel(os.path.dirname(pr.path))), "f"),
                         td(pr.mtime.strftime("%Y-%m-%d") if pr.mtime else ""),
                         td(str(pr.refs), "n"), td(str(where["videos"] + where["premiere"]), "n"),
                         td(str(inphotos) if inphotos else "", "n"),
                         td(str(where["holding"]) if where["holding"] else "", "n"),
                         td(str(len(pr.missing)) if pr.missing else "", "n"),
                         td(str(len(pr.unclear)) if pr.unclear else "", "n"),
                         td(e(pr.error))])
            for p, how in pr.found:
                if an.area.get(p) in LIB_AREAS or an.area.get(p) == "holding":
                    rep.csv("Premiere", "uses a file in %s" % AREA_LABEL[an.area[p]], p, None, rel(pr.path))
            for raw in pr.missing:
                rep.csv("Premiere", "missing", raw, None, rel(pr.path))
        rep.table(["Project", "Folder", "Changed", "Files used", "In Videos", "In Photos", "Only in holding",
                   "Missing", "Unclear", "Problem"], rows)
        for pr in an.projects:
            fragile = [(p, how) for p, how in pr.found if an.area.get(p) in LIB_AREAS + ("holding",)]
            if not (pr.missing or pr.unclear or fragile):
                continue
            rep.add('<details><summary><b>%s</b>: %s</summary>' % (e(pr.name), e(", ".join(filter(None, [
                "%d missing" % len(pr.missing) if pr.missing else "",
                "%d unclear" % len(pr.unclear) if pr.unclear else "",
                "%d in Photos or the holding folder" % len(fragile) if fragile else ""])))))
            if fragile:
                rep.add('<p class="muted">Files it uses outside the Videos folder:</p><ul class="files">%s</ul>'
                        % "".join("<li>%s</li>" % e(rel(p)) for p, _ in fragile[:rep.max]))
            if pr.missing:
                rep.add('<p class="muted">Missing:</p><ul class="files">%s</ul>'
                        % "".join("<li>%s</li>" % e(r) for r in pr.missing[:rep.max]))
            if pr.unclear:
                rep.add('<p class="muted">Unclear:</p><ul class="files">%s</ul>'
                        % "".join("<li>%s (%d files of that name)</li>" % (e(r), n) for r, n in pr.unclear[:100]))
            rep.add("</details>")
    else:
        rep.add("<p>No Premiere Pro projects found.</p>")

    # ------------------------------------------------------------ 6. holding folder
    rep.add('<h2 id="s6">7. photocleanup\'s holding folder</h2>')
    summary.append(("Holding folder: removed files whose only copy is in the Videos folder", len(hold_videos),
                    size_of(hold_videos), "s6"))
    summary.append(("Holding folder: removed files with no other copy", len(hold_none), size_of(hold_none), "s6"))
    if not an.roots["holding"]:
        rep.add("<p>No holding folder (or nothing removed in it).</p>")
    else:
        rep.add('<p>%d photos and videos in <code>%s/holding/*/removed/</code>. With a copy that Synology Photos '
                'shows: <b>%d</b>. Only a copy in the Videos folder: <b>%d</b>. No other copy: <b>%d</b>.</p>'
                % (len(col.by_area["holding"]), e(an.cfg.work_folder), len(hold_ok), len(hold_videos),
                   len(hold_none)))
        if not hold_videos and not hold_none:
            rep.add('<p>So the holding folder can be deleted as far as these files are concerned.</p>')
        elif not hold_none and all(x.rec.get("k") == "video" for x, _ in hold_videos):
            rep.add('<p>So the holding folder can be deleted as far as these files are concerned: the ones below '
                    'are videos, and their copy is in the Videos folder, where videos belong.</p>')
        else:
            rep.add('<p class="muted">Before deleting the holding folder: move the photos below back into Photos '
                    'if you want to see them in Synology Photos (File Station: the holding folder mirrors the '
                    'original place, e.g. <code>removed/Photos/Camera imports/…</code>).</p>')
        if hold_videos:
            rep.add("<h3>Only copy is in the Videos folder (%d, %s)</h3>" % (len(hold_videos),
                                                                            pc.human(size_of(hold_videos))))
            rows = []
            for x, cs in sorted(hold_videos, key=lambda i: i[0].file):
                orig = an.original_of(x.file)
                d, why = an.photo_dest(cs[0][0]) if x.rec.get("k") == "photo" else ("", "")
                rows.append([td(rep.img(x.file, orig)), td(e(rel(orig) or rel(x.file)), "f"),
                             td("<br>".join("%s <span class=\"muted\">(%s)</span>" % (e(rel(c.file)), e(h))
                                            for c, h in cs[:2]), "f"),
                             td(e(rel(d)) + (' <span class="muted">(%s)</span>' % e(why) if why else ""), "f"),
                             td(e(fmt_date(x.rec)))])
                rep.csv("holding folder", "only copy in Videos", x.file, x.rec,
                        "; ".join(rel(c.file) for c, _ in cs[:2]) + (" | would go to %s" % rel(d) if d else ""))
            rep.table(["", "Removed from", "Copy in", "Would go to", "Date"], rows)
        if hold_none:
            rep.add("<h3>No other copy (%d, %s): keep these</h3>" % (len(hold_none), pc.human(size_of(hold_none))))
            rep.add('<p class="muted">Usually a copy that was changed afterwards in a way this check can\'t '
                    'follow. Check them before deleting the holding folder.</p>')
            rows = []
            for x in sorted(hold_none, key=lambda i: i.file):
                orig = an.original_of(x.file)
                rows.append([td(rep.img(x.file, orig)), td(e(rel(x.file)), "f"), td(e(fmt_date(x.rec))),
                             td(pc.human(x.rec["s"]), "n")])
                rep.csv("holding folder", "no other copy", x.file, x.rec, rel(orig))
            rep.table(["", "In the holding folder", "Date", "Size"], rows)

    # ------------------------------------------------------------ 8. empty files
    empties = sorted((x for a in AREAS if a != "holding" for x in col.by_area[a] if not x.rec["s"]),
                     key=lambda x: x.file)
    summary.append(("Empty files (0 bytes): the content is missing", len(empties), None, "s8"))
    rep.add('<h2 id="s8">8. Empty files (%d)</h2>' % len(empties))
    if not empties:
        rep.add("<p>No empty photos or videos.</p>")
    else:
        rep.add('<p class="muted">These files exist but hold nothing, 0 bytes: usually a copy that failed, often long '
                'ago. The file itself can\'t be repaired. For empty camera clips (<code>00028.MTS</code>), "possible '
                'full copy" lists clips recorded between the neighbouring clips that are not a copy of another '
                'numbered clip: most likely the same recording under another name, e.g. Sony PlayMemories\' date and '
                'time. Play it to be sure. Otherwise look in older backups or on OneDrive.</p>')
        groups = OrderedDict()
        for x in empties:
            groups.setdefault(os.path.dirname(x.file), []).append(x)
        n_found = 0
        rows = []
        for folder, xs in groups.items():
            for x in xs:
                tp, tn, cands = an.empty_clip_candidates(x) if x.rec.get("k") == "video" and \
                    an.area[x.file] == "videos" else (None, None, [])
                n_found += 1 if cands else 0
                when = ""
                if tp or tn:
                    when = "%s – %s" % (tp.strftime("%Y-%m-%d %H:%M") if tp else "?",
                                        tn.strftime("%H:%M" if tp and tn and tp.date() == tn.date() else "%Y-%m-%d %H:%M")
                                        if tn else "?")
                rows.append([td(e(rel(x.file)), "f"), td(e(when)),
                             td("<br>".join(e(rel(c.file)) for c in cands[:3]) or '<span class="muted">none found</span>'
                                if (tp or tn) else "", "f")])
                rep.csv("empty file", "0 bytes", x.file, x.rec,
                        ("possible full copy: " + "; ".join(rel(c.file) for c in cands[:3])) if cands else
                        ("recorded between %s" % when if when else ""))
        if n_found:
            rep.add('<p>For <b>%d</b> of them a possible full copy was found.</p>' % n_found)
        rep.table(["Empty file", "Recorded between (neighbouring clips)", "Possible full copy"], rows)

    # ------------------------------------------------------------ 9. leftovers and other files
    rep.add('<h2 id="s7">9. Caches, leftovers and other files</h2>')
    cache_bytes = sum(s[4] for s in col.specials if s[2] == "cache") + sum(
        v[1] for a in AREAS if a != "holding" for k, v in col.leftovers[a].items() if "cache" in k)
    summary.append(("Premiere caches and previews (rebuilt when needed)", None, cache_bytes, "s7"))
    rows = []
    for area, path, kind, files, size, projects in sorted(col.specials, key=lambda s: -s[4]):
        what = "Premiere previews/cache (rebuilt when needed)" if kind == "cache" else \
            "auto-save copies of projects (%d)" % projects
        rows.append([td(e(rel(path)), "f"), td(e(what)), td(str(files), "n"), td(pc.human(size), "n")])
        rep.csv("leftovers", what, path, {"s": size})
    for area in AREAS:
        if area == "holding":
            continue
        for label, (n, size) in sorted(col.leftovers[area].items(), key=lambda kv: -kv[1][1]):
            rows.append([td(e(AREA_LABEL[area])), td(e(label)), td(str(n), "n"), td(pc.human(size), "n")])
    if rows:
        rep.table(["Where", "What", "Files", "Size"], rows)
    else:
        rep.add("<p>No caches or leftovers.</p>")
    rows = []
    for area in AREAS:
        if area == "holding":
            continue
        for ext, (n, size) in sorted(col.other[area].items(), key=lambda kv: -kv[1][1])[:12]:
            what = ext + (" (audio)" if ext[1:] in AUDIO_EXT else "")
            rows.append([td(e(AREA_LABEL[area])), td(e(what)), td(str(n), "n"), td(pc.human(size), "n")])
    if rows:
        rep.add('<h3>Other files (not photos or videos)</h3>')
        rep.add('<p class="muted">For information: music for your videos belongs with the project; documents '
                'in Photos are usually leftovers.</p>')
        rep.table(["Where", "Type", "Files", "Size"], rows)
    if col.unreadable:
        rep.add('<p class="muted">%d photos or videos could not be read completely (damaged or unusual files); '
                'they were compared by size and content only.</p>' % col.unreadable)

    rep.add('<h2>Next step</h2><p>Nothing was changed. Decide per section what you want, then move or delete in '
            'File Station (albums in Synology Photos follow moves inside Photos). The full list is in '
            '<code>%s/media.csv</code>. Run the check again afterwards to see what is left.</p>'
            % e(an.cfg.work_folder))
    if rep.previews.used >= rep.previews.budget:
        rep.add('<p class="muted">Only the first %d previews are shown.</p>' % rep.previews.budget)
    rep.add("</main></body></html>")

    # summary table at the top
    srows = ['<div class="wide"><table class="sum"><tr><th>Finding</th><th>Files</th><th>Size</th></tr>']
    for label, n, size, anchor in summary:
        srows.append('<tr><td><a href="#%s">%s</a></td><td class="n">%s</td><td class="n">%s</td></tr>' % (
            anchor, e(label), "" if n is None else n, "" if size is None else pc.human(size)))
    srows.append("</table></div>")
    rep.p[summary_at] = "".join(srows)
    lines = ["%s: %s%s" % (label, "" if n is None else n, "" if size is None else " (%s)" % pc.human(size))
             for label, n, size, _ in summary]
    return "".join(rep.p), rep.rows, lines


# --------------------------------------------------------------------------

def run(args, cfg, mcfg):
    ctx = pc.setup(args, cfg)
    t0 = time.time()
    albums, album_note = {}, "album check switched off (check_albums = no)"
    if cfg.check_albums:
        try:
            albums, n_albums, _ = pc.load_albums(cfg, args.user, ctx.photos)
            album_note = "%d albums checked" % n_albums
        except pc.ApiError as e:
            album_note = "albums not checked (%s)" % e
        pc.log(album_note)
    with pc.AsUser(ctx.pw):
        os.makedirs(ctx.work, exist_ok=True)
        try:
            with pc.Lock(os.path.join(ctx.work, ".lock")):
                return check(ctx, cfg, mcfg, albums, album_note, t0)
        finally:
            pc.write_log(ctx)


def check(ctx, cfg, mcfg, albums, album_note, t0):
    roots, skip, notes = resolve_roots(ctx, cfg, mcfg)
    for area in AREAS:
        for r in roots[area]:
            pc.log("%-9s %s" % (area + ":", r))
    cache = pc.Cache(os.path.join(ctx.work, "cache.json"))
    col = Collection()
    for area in AREAS:
        for r in roots[area]:
            collect(col, area, r, skip.get(area, [ctx.work]), cache)
    pc.log("found %s (%d files read, %d unreadable)" % (
        ", ".join("%s %d" % (a, len(col.by_area[a])) for a in AREAS), cache.parsed, cache.errors))

    an = Analysis(ctx, cfg, mcfg, col, roots, albums)
    an.find_identical()
    an.find_similar()
    an.index_photos()
    an.index_videos()
    an.index_films()
    an.index_names()
    an.read_projects()
    pc.log("%d identical groups, %d probable copies, %d video events, %d Premiere projects" % (
        len(an.groups), len(an.sgroups), len(an.events), len(an.projects)))
    page, rows, lines = build(an, col, cfg, mcfg, notes, album_note, time.time() - t0)
    cache.save()
    with open(os.path.join(ctx.work, "media.html"), "w", encoding="utf-8") as f:
        f.write(page)
    with open(os.path.join(ctx.work, "media.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["section", "finding", "file", "size", "date", "other copy / would go to", "Premiere projects",
                    "albums"])
        w.writerows(rows)
    for line in lines:
        pc.log(line)
    pc.log("report: %s (took %d min)" % (os.path.join(ctx.work, "media.html"), round((time.time() - t0) / 60.0)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only check of photos and videos in Photos and the Videos folder")
    ap.add_argument("--user", required=True, help="DSM user name, e.g. alice")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (default: photocleanup.conf)")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("mediacheck %s --user %s (photocleanup %s)" % (VERSION, args.user, pc.VERSION))
    try:
        have = tuple(int(x) for x in re.findall(r"\d+", pc.VERSION)[:2])
        if have < NEEDS_PHOTOCLEANUP:
            raise pc.ConfigError("photocleanup.py %s is too old, %d.%d or later is needed" % (
                (pc.VERSION,) + NEEDS_PHOTOCLEANUP))
        cfg = pc.Config(args.config)
        mcfg = MediaConfig(args.config)
        return run(args, cfg, mcfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
