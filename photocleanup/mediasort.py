#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mediasort.py 1.3.3 - a clean split between Photos and the Videos folder on a
Synology NAS: photos in Photos, videos in Videos, under the same event names,
finished films and trailers in the film library.

  * Photos in the Videos folder move to the Photos folder of the same event:
    the one with the same name, else a similar name ("2015-11 - Cruise" and
    "2015-11 Cruise"), else the one whose dates cover the photo. If there is
    none, a Photos folder with the event's name is made.
  * Videos in Photos move to Videos/<same event>/RAW/<YYYY-MM-DD>/, the event
    found the same way (else a new event with the Photos folder's name).
    Camera names become the recording date and time (20130807_124818.MTS),
    as videotidy does. Videos in albums move too (they leave the album).
  * Copies: a photo in the Videos folder that is also in Photos, or a video
    in Photos that is also in the Videos folder or the film library: the
    copy on the wrong side goes to the holding folder. A photo in the Videos
    folder that is larger than its copy in Photos (same picture, same shape)
    replaces that copy in place, under its name, so albums keep it, unless
    the copy is shown turned the other way ([media] larger_photos = replace;
    list = only list it).
  * OneDrive conflict copies (IMG_1234-PCNAME-3.jpg, IMG_1234 (1).jpg)
    identical to the photo next to them go to the holding folder.
  * Photos in photocleanup's holding folder that exist nowhere else come
    back into the Photos folder whose dates cover them (else the folder of
    their month, else a new one).
  * Empty files (0 bytes, nothing inside) go to the holding folder.
  * Finished films live in the film library (finals_folders): a copy of a
    library film in the Videos folder goes to the holding folder, and a
    finished video in Photos moves into the library folder that matches it.
  * Event names: a video event whose Photos folder has another name gets
    the Photos folder's name (Photos is not renamed, so albums are not
    touched). The optional [names] section gives an event a new name, e.g.
    to fix a typo, or when the script can't pair it with its Photos folder.
  * Trailers: exactly the files listed in the [trailers] section. Each gets a
    copy in its event's Photos folder, so it shows in the event's album and in
    On This Day (Synology Photos shows only Photos); the original stays where
    it is. The copy is an MP4 (the picture is not re-encoded; sound other than
    AAC or MP3 becomes AAC) dated on the event's last day, a minute after its
    last photo or clip (several trailers a minute apart, by name; an event
    crossing New Year: its last day in the year the folder's name starts
    with). ", start" in the list: dated at the event's beginning instead, a
    minute before its first photo or clip (e.g. the trailer of the departure).
    "move" in the list: a trailer that is only in the Videos folder
    moves into the film library first (<library folder of the event>/Trailer).
    After apply the script reads back from Synology Photos which date it
    shows ([media] trailer_clock). Nothing else in the Videos folder is
    treated as a trailer or a film: versions and source clips stay.

Files a Premiere Pro project uses: [media] premiere_files = follow (they move
too; relink them in Premiere, the report lists them) or leave (default:
never touched, and their event keeps its name). Never touched: the Premiere
project folders, MobileBackup, finished videos in Photos, graphics and Plex
artwork in the Videos folder. They are listed.

Like videotidy: scan (read-only report) -> apply --test -> apply; undo
reverses the last apply. Nothing is deleted: removed copies go to
PhotoCleanup/MediaSort/holding/<run>/, and every change goes into an undo
journal there.

  mediasort.py scan  --user alice
  mediasort.py apply --user alice --test
  mediasort.py apply --user alice
  mediasort.py undo  --user alice

Needs photocleanup.py (1.6+), mediacheck.py (1.2.6+) and videotidy.py
(1.1.4+) in the same folder and uses their settings file ([media] section,
optional [pairs], [names] and [films] sections). Facts about videos and the
trailer copies need FFmpeg on the NAS ([media] ffmpeg = auto finds the
SynoCommunity package, e.g. /usr/local/bin/ffmpeg8). Only the Python 3.8
standard library is used. Egbert H. Schroeer.
MIT license, see LICENSE.
"""

import argparse
import configparser
import copy
import csv
import datetime as dt
import glob
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter, OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import videotidy as vt
except ImportError:
    sys.stderr.write("mediasort.py needs videotidy.py, mediacheck.py and photocleanup.py in the same folder (%s)\n"
                     % SCRIPT_DIR)
    sys.exit(1)
mc = vt.mc
pc = vt.pc

VERSION = "1.3.3"
NEEDS_MEDIACHECK = (1, 2, 7)
NEEDS_VIDEOTIDY = (1, 1, 4)
WORK_SUB = "MediaSort"
PLAN_NAME = "plan.json"
RESTORE_FOLDER = "Restored from holding"
KIND_ORDER = {"restore": 0, "empty": 1, "photo_copy": 2, "replace": 2, "video_copy": 3, "film_copy": 4,
              "onedrive": 5, "to_photos": 6, "to_videos": 7, "to_library": 8, "trailer_move": 8,
              "trailer_copy": 9, "rename": 10}
KIND_TEXT = OrderedDict([
    ("to_photos", "Photos from the Videos folder into Photos"),
    ("to_videos", "Videos from Photos into the Videos folder"),
    ("photo_copy", "Photos in the Videos folder that are also in Photos: to the holding folder"),
    ("replace", "Larger photos in the Videos folder: replace their smaller copy in place"),
    ("video_copy", "Videos in Photos that are also in the Videos folder: to the holding folder"),
    ("film_copy", "Copies of library films in the Videos folder: to the holding folder"),
    ("to_library", "Finished videos from Photos into the film library"),
    ("trailer_move", "Trailers only in the Videos folder: into the film library ([trailers] move)"),
    ("trailer_copy", "Trailers: a copy into their Photos event folder (albums, On This Day)"),
    ("onedrive", "OneDrive copies next to the same file: to the holding folder"),
    ("restore", "Back from photocleanup's holding folder into their event folder (no other copy)"),
    ("empty", "Empty files (0 bytes, nothing inside): to the holding folder"),
    ("rename", "Video events renamed to the name of their Photos folder"),
])
KIND_ANCHOR = {"trailer_move": "trailers", "trailer_copy": "trailers"}
REMOVE_KINDS = ("photo_copy", "video_copy", "film_copy", "onedrive")
COPY_SUFFIX_RE = re.compile(r"\s*\(\d+\)$")
VIDEO_COPY_OK = {"h264", "hevc", "mpeg4"}             # picture formats an MP4 for Synology Photos can carry
AUDIO_COPY_OK = {"aac", "mp3"}                        # sound kept as it is; anything else becomes AAC
GAP_DAYS = 14             # photos and clips more than this apart belong to separate stretches of an event
SAME_LENGTH = 2.0         # seconds: the same trailer (its copy in Photos, a second run)
READBACK_WAIT = 300       # seconds to wait for Synology Photos to index the trailer copies
FFMPEG_TIMEOUT = 1800
SIDECAR_EXT = {"modd", "moff", "thm", "xml", "lrv", "aae", "xmp"}
PLEX_ART_RE = re.compile(r"^(poster|fanart|folder|cover|thumb|background|backdrop|banner|clearart|clearlogo|logo|"
                         r"landscape|disc|art|season\d*)(\d+|[-_ ].*)?$", re.I)
PATH_MONTH_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})[/_-](\d{2})(?!\d)")
LEAD_DATE_RE = re.compile(r"^((?:18|19|20)\d{2})(?:-(\d{1,2}))?(?!\d)")


# --------------------------------------------------------------------------
# Small helpers

def norm(name):
    return " ".join(name.lower().split())


def stem_of(path):
    return os.path.splitext(os.path.basename(path))[0]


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


def date_parts(name):
    """(year, month or None) from a leading date ("2024-08 ...", "2025 ..."), else (None, None)."""
    m = LEAD_DATE_RE.match(name.strip())
    if not m:
        return None, None
    mo = int(m.group(2)) if m.group(2) else None
    return int(m.group(1)), (mo if mo and 1 <= mo <= 12 else None)


def name_score(a, b):
    """How well two folder names match (0 = not at all). The dates must fit:
    the same year and month (then half of the shorter title's words are
    enough), or the same year when one name has only a year (then every word
    of the shorter title must be in the other one)."""
    wa, wb = mc.title_words(a), mc.title_words(b)
    if not wa or not wb:
        return 0.0
    inter = len(wa & wb)
    if not inter:
        return 0.0
    share = inter / float(min(len(wa), len(wb)))
    ya, ma = date_parts(a)
    yb, mb = date_parts(b)
    if ya is None or yb is None:
        return share - 0.02 if (ya is None and yb is None and share >= 0.99 and inter >= 2) else 0.0
    if ya != yb:
        return 0.0
    if ma and mb:          # both name a month: it must be the same one (a place visited every year)
        return share if ma == mb and share >= 0.5 else 0.0
    return share - 0.01 if share >= 0.99 else 0.0


def years_fit(name, day):
    """Does a date fit the years in an event name ("2000 ...", "2005-2021 ...",
    "2014 until today ...")? Names without a year fit everything; early January
    counts for the year before (New Year's Eve)."""
    years = [int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", name)]
    if not years:
        return True
    lo, hi = min(years), max(years)
    if re.search(r"\b(today|heute|now|jetzt|until)\b", name, re.I):
        hi = max(hi, dt.date.today().year)
    return lo <= day.year <= hi or (day.year == hi + 1 and day.month == 1 and day.day <= 7)


def related(a, b):
    """Folder names that could be the same event: a common title word, or one without words."""
    wa, wb = mc.title_words(a), mc.title_words(b)
    return not wa or not wb or bool(wa & wb)


def read_section(path, section):
    """{key: value} of one section of the settings file, names as written."""
    out = OrderedDict()
    if not path or not os.path.exists(path):
        return out
    cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    cp.optionxform = str
    try:
        with open(path, encoding="utf-8") as f:
            cp.read_file(f)
    except configparser.Error as e:
        raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
    if cp.has_section(section):
        for key, value in cp.items(section):
            if key not in cp.defaults() and key.strip() and value.strip():
                out[key.strip()] = value.strip()
    return out


def media_choice(path, key, allowed, default):
    """A [media] setting that must be one of allowed."""
    value = (read_section(path, "media").get(key) or default).strip().lower()
    if value not in allowed:
        raise pc.ConfigError("[media] %s must be %s" % (key, " or ".join(allowed)))
    return value


def read_names(path):
    """[names] section: 'video event = new name' (also the name of a new Photos folder for it)."""
    return {norm(k): clean_name(v) for k, v in read_section(path, "names").items()}


def read_pairs(path):
    """[pairs] section: 'name in Photos = name in Videos' (either way round)."""
    out = {}
    if not path or not os.path.exists(path):
        return out
    cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    cp.optionxform = str
    try:
        with open(path, encoding="utf-8") as f:
            cp.read_file(f)
    except configparser.Error as e:
        raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
    if cp.has_section("pairs"):
        for key, value in cp.items("pairs"):
            if key in cp.defaults():
                continue
            a, b = key.strip(), value.strip()
            if a and b:
                out[norm(a)] = b
                out[norm(b)] = a
    return out


def read_trailer_list(path):
    """[trailers]: OrderedDict {file as written: (copy or move, end or start)}; exactly these files are
    trailers. "= copy" or "= move", optionally followed by ", start" (dated at the event's beginning)."""
    out = OrderedDict()
    for key, value in read_section(path, "trailers").items():
        words = [w for w in re.split(r"[\s,]+", value.strip().lower()) if w]
        if not words or words[0] not in ("copy", "move") or any(w not in ("start", "end") for w in words[1:]):
            raise pc.ConfigError("[trailers] %s: write = copy or = move, optionally followed by , start" % key)
        out[key.strip()] = (words[0], "start" if "start" in words[1:] else "end")
    return out


def film_key(path):
    """A film's name for comparing: the name without extension and copy suffix, lower case."""
    return COPY_SUFFIX_RE.sub("", stem_of(path).lower())


def find_ci(root, rel_lower):
    """The real path of root/<rel_lower> with any capitals, or None."""
    path = root
    for part in rel_lower.split("/"):
        try:
            hit = next((n for n in sorted(os.listdir(path)) if " ".join(n.lower().split()) == part), None)
        except OSError:
            return None
        if hit is None:
            return None
        path = os.path.join(path, hit)
    return path


def writable(path):
    """Can this user (not root) write here? Under AsUser the real user is still root."""
    if os.access in os.supports_effective_ids:
        return os.access(path, os.W_OK, effective_ids=True)
    return os.access(path, os.W_OK)


# --------------------------------------------------------------------------
# FFmpeg: facts about a video, and the trailer copies

def ffmpeg_candidates(setting):
    """ffmpegs to try, best first: SynoCommunity packages (newest first), then DSM's own (as onthisday)."""
    if setting.lower() != "auto":
        return [setting] if os.path.isfile(setting) and os.access(setting, os.X_OK) else []

    def newest_first(paths):
        def key(p):
            nums = re.findall(r"ffmpeg(\d+)", p)
            return int(nums[-1]) if nums else 0
        return sorted(paths, key=key, reverse=True)

    cands = []
    for pattern in ("/usr/local/bin/ffmpeg[0-9]*", "/var/packages/ffmpeg*/target/bin/ffmpeg",
                    "/volume*/@appstore/ffmpeg*/bin/ffmpeg"):
        cands += newest_first(glob.glob(pattern))
    cands += ["/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg", "/bin/ffmpeg"]
    found = shutil.which("ffmpeg")
    if found:
        cands.append(found)
    out, seen = [], set()
    for path in cands:
        if os.path.isfile(path) and os.access(path, os.X_OK) and os.path.realpath(path) not in seen:
            seen.add(os.path.realpath(path))
            out.append(path)
    return out


def parse_probe(data):
    """Facts from ffprobe's JSON: du (s), br (kbit/s), w, h, vc, vi, ac, ai, ct."""
    out = {}
    fmt = data.get("format") or {}
    try:
        out["du"] = round(float(fmt.get("duration")), 2)
    except (TypeError, ValueError):
        pass
    try:
        out["br"] = int(fmt.get("bit_rate")) // 1000
    except (TypeError, ValueError):
        pass
    tags = {str(k).lower(): v for k, v in (fmt.get("tags") or {}).items()}
    if tags.get("creation_time"):
        out["ct"] = str(tags["creation_time"])[:19]
    for s in data.get("streams") or []:
        kind = s.get("codec_type")
        if kind == "video" and "vc" not in out and not (s.get("disposition") or {}).get("attached_pic"):
            out.update(vc=str(s.get("codec_name") or "?"), vi=s.get("index"),
                       w=int(s.get("width") or 0), h=int(s.get("height") or 0))
        elif kind == "audio" and "ac" not in out:
            out.update(ac=str(s.get("codec_name") or "?"), ai=s.get("index"))
    return out


FF_DUR_RE = re.compile(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)")
FF_BR_RE = re.compile(r"Duration:[^\n]*bitrate: (\d+) kb/s")
FF_STREAM_RE = re.compile(r"Stream #0:(\d+)[^:\n]*: (Video|Audio): ([A-Za-z0-9_]+)([^\n]*)")
FF_RES_RE = re.compile(r"(?<![\dx])(\d{2,5})x(\d{2,5})(?![\dx])")
FF_CT_RE = re.compile(r"creation_time\s*:\s*(\S+)")


def parse_ffmpeg_info(text):
    """The same facts from what 'ffmpeg -i' prints (when there is no ffprobe)."""
    out = {}
    m = FF_DUR_RE.search(text)
    if m:
        out["du"] = round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 2)
    m = FF_BR_RE.search(text)
    if m:
        out["br"] = int(m.group(1))
    m = FF_CT_RE.search(text)
    if m:
        out["ct"] = m.group(1)[:19]
    for m in FF_STREAM_RE.finditer(text):
        idx, kind, codec, rest = int(m.group(1)), m.group(2), m.group(3), m.group(4)
        if kind == "Video" and "vc" not in out and "attached pic" not in rest:
            r = FF_RES_RE.search(rest)
            out.update(vc=codec, vi=idx, w=int(r.group(1)) if r else 0, h=int(r.group(2)) if r else 0)
        elif kind == "Audio" and "ac" not in out:
            out.update(ac=codec, ai=idx)
    return out


FF_CACHE = {}


class FF(object):
    """FFmpeg on the NAS (and ffprobe next to it). It always runs as the user, never as root."""

    def __init__(self, setting, pw):
        self.pw, self.ffmpeg, self.ffprobe, self.note = pw, None, None, ""
        setting = (setting or "auto").strip()
        if setting.lower() in ("", "no", "off", "none"):
            self.note = "ffmpeg is switched off ([media] ffmpeg = no)"
            return
        for path in ffmpeg_candidates(setting):
            if self.run([path, "-hide_banner", "-version"], 60)[0] == 0:
                self.ffmpeg = path
                break
        if not self.ffmpeg:
            self.note = "no working ffmpeg found on the NAS" if setting.lower() == "auto" else \
                "the ffmpeg in the settings doesn't work (%s)" % setting
            return
        for base in (self.ffmpeg, os.path.realpath(self.ffmpeg)):
            d, b = os.path.split(base)
            i = b.rfind("ffmpeg")
            cand = os.path.join(d, b[:i] + "ffprobe" + b[i + 6:]) if i >= 0 else ""
            if cand and os.path.isfile(cand) and os.access(cand, os.X_OK) and \
                    self.run([cand, "-hide_banner", "-version"], 60)[0] == 0:
                self.ffprobe = cand
                break

    def drop(self):
        """In the child process: become the user completely (also the real ids, which AsUser leaves root)."""
        pw = self.pw
        if pw is None:
            return
        if os.geteuid() == 0:
            os.setgroups(os.getgrouplist(pw.pw_name, pw.pw_gid))
            os.setgid(pw.pw_gid)
            os.setuid(pw.pw_uid)
        elif os.getuid() == 0:
            os.setresgid(pw.pw_gid, pw.pw_gid, pw.pw_gid)
            os.setresuid(pw.pw_uid, pw.pw_uid, pw.pw_uid)

    def run(self, args, timeout):
        """(exit code, stdout bytes, stderr text); -1 if it could not run."""
        try:
            p = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=timeout, preexec_fn=self.drop)
        except (OSError, subprocess.SubprocessError) as e:
            return -1, b"", str(e)
        return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace")

    def facts(self, e):
        """{du, br, w, h, vc, vi, ac, ai, ct} of a video, cached in its record; else what
        photocleanup read from an MP4/MOV header (du, w, h), or {}."""
        rec = e.rec
        if isinstance(rec.get("fp"), dict) and rec["fp"].get("vc"):
            return rec["fp"]
        out = {}
        if self.ffprobe:
            code, so, _ = self.run([self.ffprobe, "-v", "error", "-print_format", "json", "-show_format",
                                    "-show_streams", e.file], 300)
            if code == 0:
                try:
                    out = parse_probe(json.loads(so.decode("utf-8", "replace")))
                except ValueError:
                    out = {}
        elif self.ffmpeg:
            out = parse_ffmpeg_info(self.run([self.ffmpeg, "-hide_banner", "-nostdin", "-i", e.file], 300)[2])
        if out.get("vc"):
            rec["fp"] = out
            return out
        return {k: rec[k] for k in ("du", "w", "h") if rec.get(k)}

    def copy(self, a, src, dst):
        """The trailer copy: MP4, picture copied as it is, the date set inside. '' or what went wrong."""
        args = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", src,
                "-map", "0:%d" % a["vi"]]
        if a.get("ai") is not None:
            args += ["-map", "0:%d" % a["ai"]]
        args += ["-c:v", "copy"]
        if a.get("hevc"):
            args += ["-tag:v", "hvc1"]               # Apple devices play HEVC in MP4 only with this tag
        args += ["-c:a", "copy"] if a.get("audio") == "copy" else ["-c:a", "aac", "-b:a", "192k"]
        args += ["-map_metadata", "0", "-metadata", "creation_time=" + a["ct"], "-movflags", "+faststart",
                 "-f", "mp4", dst]
        code, _, err = self.run(args, FFMPEG_TIMEOUT)
        if code != 0:
            lines = [x for x in err.strip().splitlines() if x.strip()]
            return (lines[-1][:200] if lines else "exit code %d" % code)
        return ""


def fmt_format(path, f):
    """"MKV · h264 + ac3"."""
    text = mc.ext_of(path).upper()
    if f.get("vc"):
        text += " · " + f["vc"] + (" + " + f["ac"] if f.get("ac") else " (no sound)")
    return text


def fmt_rate(f, size):
    return "%.1f Mbit/s" % (size * 8 / f["du"] / 1e6) if f.get("du") else ""


def fmt_facts(path, f, size):
    """"1920x1080 · 3:12 · 8.0 Mbit/s · MP4 · h264 + aac · 190 MB"."""
    bits = [mc.fmt_res(f), mc.fmt_len(f.get("du")), fmt_rate(f, size), fmt_format(path, f), pc.human(size)]
    return " · ".join(b for b in bits if b)


def spread_after(last, n):
    """n times a minute apart after `last`, on its day (seconds apart if midnight is near)."""
    room = int((dt.datetime.combine(last.date(), dt.time(23, 59, 59)) - last).total_seconds())
    step = 60 if room >= 60 * n else room // n
    return [last + dt.timedelta(seconds=step * (k + 1)) for k in range(n)]


def spread_before(first, n):
    """n times a minute apart before `first`, the last one a minute before it, on its day."""
    room = int((first - dt.datetime.combine(first.date(), dt.time(0, 0, 0))).total_seconds())
    step = 60 if room >= 60 * n else room // n
    return [first - dt.timedelta(seconds=step * (n - k)) for k in range(n)]


# --------------------------------------------------------------------------
# Planning

class Sorter(object):
    def __init__(self, ctx, cfg, mcfg, an, col, roots, albums_ok, pairs, names=None, policy="leave",
                 larger="list"):
        self.ctx, self.cfg, self.mcfg, self.an, self.col = ctx, cfg, mcfg, an, col
        self.policy, self.larger = policy, larger     # premiere_files, larger_photos
        self.relink = defaultdict(list)               # Premiere project -> [(old path, new path)]
        self.new_names = names or {}
        self.film_roots = list(roots.get("films") or [])
        self.photos, self.vroot = ctx.photos, an.vroot
        self.albums, self.albums_ok = an.albums, albums_ok
        self.pairs = pairs
        self.actions, self.review = [], []
        self.stats = Counter()
        self.names = {}                  # folder -> {lower name: name} after the planned changes
        self.handled = set()             # files with an action already
        excluded = set(roots["mobile"])
        for n in cfg.sort_folders:
            excluded.update(os.path.realpath(p) for p in pc.find_folders(n, [ctx.photos]) if "/" not in n)
        self.ptops = self.top_folders(self.photos, excluded | {os.path.join(self.photos, RESTORE_FOLDER)})
        self.vtops = self.top_folders(self.vroot, set())
        self.new_tops = {"photos": {}, "videos": {}}
        self.prange = self.ranges([e for e in col.by_area["photos"]], self.photos)
        self.vrange = self.ranges([e for e in col.by_area["videos"]
                                   if (an.vinfo.get(e.file) or {}).get("role") not in ("edits", "trailers")],
                                  self.vroot)
        self.name_pair_cache = {}
        self.pair_log = OrderedDict()    # (side, source top) -> Counter of (target, how)
        # finished films and trailers (set by scan_inner)
        self.ff = None                   # FF, or None: no facts, no trailer copies
        self.clock = "utc"               # [media] trailer_clock
        self.trailer_list = OrderedDict()   # [trailers]: file as written -> (copy or move, end or start)
        self.by_file = {e.file: e for e in col.items}
        self.trailer_rows = []           # every listed trailer, with its facts and where its copy goes
        self.photos_of = {}              # video event -> its Photos folder

    # ---- folders and their dates

    @staticmethod
    def top_folders(root, excluded):
        out = {}
        try:
            for n in sorted(os.listdir(root)):
                p = os.path.join(root, n)
                if os.path.isdir(p) and not os.path.islink(p) and not pc.skip_dir(n) and p not in excluded:
                    out.setdefault(norm(n), p)
        except OSError:
            pass
        return out

    def top_of(self, path, root):
        rel = os.path.relpath(path, root)
        parts = rel.split("/")
        return os.path.join(root, parts[0]) if len(parts) > 1 else None

    def ranges(self, entries, root):
        days = defaultdict(list)
        for e in entries:
            d = mc.rday(e.rec)
            top = self.top_of(e.file, root)
            if d and top:
                days[top].append(d)
        out = {}
        for top, ds in days.items():
            lo, hi = min(ds), max(ds)
            if (hi - lo).days <= self.cfg.max_event_days:
                out[top] = (lo, hi)
        return out

    # ---- which folder on the other side belongs to the same event

    def pair_by_name(self, name, side):
        """(path or None, how) on the other side for a folder name: the
        [pairs] settings, the same name, or one clearly best similar name."""
        key = (side, norm(name))
        if key in self.name_pair_cache:
            return self.name_pair_cache[key]
        tops = self.ptops if side == "photos" else self.vtops
        root = self.photos if side == "photos" else self.vroot
        result = (None, "")
        if norm(name) in self.pairs:
            target = self.pairs[norm(name)]
            result = (tops.get(norm(target)) or os.path.join(root, clean_name(target)), "[pairs] settings")
        elif norm(name) in tops:
            result = (tops[norm(name)], "same name")
        else:
            scored = sorted(((name_score(name, os.path.basename(p)), p) for p in tops.values()), reverse=True)
            scored = [s for s in scored if s[0] > 0]
            if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
                result = (scored[0][1], "similar name")
        self.name_pair_cache[key] = result
        return result

    def pair(self, name, day, side):
        path, how = self.pair_by_name(name, side)
        if path:
            return path, how
        if day:
            rng = self.prange if side == "photos" else self.vrange
            one = dt.timedelta(days=1)
            hits = [p for p, (lo, hi) in rng.items()
                    if lo - one <= day <= hi + one and related(name, os.path.basename(p))]
            if len(hits) == 1:
                return hits[0], "same dates"
        return None, ""

    def new_top(self, name, side):
        """A new event folder on the other side, named like the source."""
        root = self.photos if side == "photos" else self.vroot
        tops = self.ptops if side == "photos" else self.vtops
        path = tops.get(norm(name)) or self.new_tops[side].get(norm(name))
        if not path:
            path = os.path.join(root, clean_name(name))
            self.new_tops[side][norm(name)] = path
        return path

    # ---- names in a folder after the planned changes

    def listing(self, d):
        if d not in self.names:
            try:
                self.names[d] = {n.lower(): n for n in os.listdir(d)}
            except OSError:
                self.names[d] = {}
        return self.names[d]

    def take(self, folder, name):
        """A free name in folder (' (2)' added if needed), reserved."""
        used = self.listing(folder)
        name = unique_name(name, set(used))
        used[name.lower()] = name
        return name

    def free(self, path):
        self.listing(os.path.dirname(path)).pop(os.path.basename(path).lower(), None)

    def sidecars(self, path):
        d, name = os.path.split(path)
        stem = stem_of(path)
        out = []
        for low, n in list(self.listing(d).items()):
            if low == name.lower():
                continue
            if low.startswith(name.lower() + "."):
                out.append((os.path.join(d, n), n[len(name):], "name"))
            elif (os.path.splitext(low)[0] == stem.lower() and mc.ext_of(n) in SIDECAR_EXT) or \
                    low == (stem + "M01.XML").lower():
                out.append((os.path.join(d, n), n[len(stem):], "stem"))
        return out

    def used(self, path):
        """Premiere projects that use (or may use) this file."""
        return sorted(set(self.an.used_by.get(path, ())) | set(self.an.maybe_used.get(path, ())))

    def untouchable(self, e):
        if "stream" in [p.lower() for p in e.file.split("/")[:-1]]:
            return "inside an AVCHD card structure (STREAM folder)"
        if self.policy == "follow":
            return ""
        used = self.an.used_by.get(e.file)
        if used:
            return "used by Premiere: %s" % ", ".join(sorted(os.path.basename(p) for p in used))
        maybe = self.an.maybe_used.get(e.file)
        if maybe:
            return "maybe used by Premiere (a file of this name): %s" % ", ".join(
                sorted(os.path.basename(p) for p in maybe))
        if "stream" in [p.lower() for p in e.file.split("/")[:-1]]:
            return "inside an AVCHD card structure (STREAM folder)"
        return ""

    # ---- actions

    def add(self, kind, e, reason, dst=None, keep=None, keep_final=None, sidecars=(), extra=None):
        a = {"kind": kind, "src": e.file, "size": e.rec["s"], "mtime": e.rec["m"], "reason": reason,
             "date": (e.rec.get("d") or "")[:19]}
        if dst:
            a["dst"] = dst
        if keep:
            a["keep"] = keep
            if keep_final and keep_final != keep:
                a["keep_final"] = keep_final
        a["sidecars"] = [[s, d] for s, d in sidecars]
        albums = self.albums.get(e.file)
        if albums:
            a["albums"] = albums[:5]
        if extra:
            a.update(extra)
        for project in self.used(e.file):
            self.relink[project].append((e.file, dst or "the holding folder (copy: %s)" % (keep or "")))
        self.actions.append(a)
        self.handled.add(e.file)
        self.stats[kind] += 1
        return a

    def note(self, e, why, group=""):
        self.review.append({"src": e.file, "why": why, "size": e.rec["s"], "group": group or why.split(":")[0]})
        self.handled.add(e.file)

    def remove(self, kind, e, keep, reason, keep_final=None):
        side = self.sidecars(e.file)
        a = self.add(kind, e, reason, keep=keep.file, keep_final=keep_final,
                     sidecars=[(s, None) for s, _, _ in side])
        self.free(e.file)
        for s, _, _ in side:
            self.free(s)
        return a

    def move(self, kind, e, folder, name, reason, extra=None):
        side = self.sidecars(e.file)
        name = self.take(folder, name)
        new_stem = os.path.splitext(name)[0]
        moves = []
        for s, suffix, how in side:
            target_name = (name if how == "name" else new_stem) + suffix
            if target_name.lower() in self.listing(folder):
                continue
            self.listing(folder)[target_name.lower()] = target_name
            moves.append((s, os.path.join(folder, target_name)))
        self.free(e.file)
        for s, _ in moves:
            self.free(s)
        return self.add(kind, e, reason, dst=os.path.join(folder, name), sidecars=moves, extra=extra)

    # ---- the plan

    def plan(self):
        self.name_rows = self.name_check()
        self.photos_of = {ev: ph for ev, ph, how in self.name_rows if ph}
        self.plan_restore()
        self.plan_empty()
        self.plan_onedrive()
        self.plan_photos_in_videos()
        self.plan_film_copies()
        self.plan_videos_in_photos()
        self.plan_trailers()
        self.plan_renames()
        # a copy to keep may itself move, or go because another copy stays:
        # apply accepts the place where it ends up
        by_src = {a["src"]: a for a in self.actions if a["kind"] != "trailer_copy"}    # a copy: its source stays

        def final_place(path, depth=0):
            a = by_src.get(path)
            if a is None or depth > 8:
                return path
            if a.get("dst"):
                return a["dst"]
            return final_place(a["keep"], depth + 1) if a["kind"] in REMOVE_KINDS else path

        for a in self.actions:
            if a["kind"] in REMOVE_KINDS:
                end = final_place(a["keep"])
                if end != a["keep"]:
                    a["keep_final"] = end
        self.stats["premiere folders"] = sum(1 for x in self.col.by_area["premiere"] if x.rec.get("k") == "photo")
        self.stats["mobile videos"] = sum(1 for x in self.col.by_area["mobile"] if x.rec.get("k") == "video")
        self.stats["shared videos"] = sum(1 for x in self.col.by_area["shared"] if x.rec.get("k") == "video")

    def restore_folder(self, x, orig):
        """(Photos folder, why) for a photo coming back from the holding folder:
        the folder whose dates cover it, else the one folder of its month,
        else a new "YYYY-MM" folder (with the home name if its GPS says home)."""
        day = mc.rday(x.rec)
        month = (day.year, day.month) if day else None
        if month is None:
            m = PATH_MONTH_RE.search(os.path.relpath(orig, self.ctx.home))
            if m and 1 <= int(m.group(2)) <= 12:
                month = (int(m.group(1)), int(m.group(2)))
        if day:
            side = pc.side_of(x.rec, self.cfg)
            hits = self.an.lib.folders_for(day, side)
            if len(hits) == 1:
                return hits[0], "taken during this folder's dates (%s)" % day.isoformat()
        if month is None:
            return os.path.join(self.photos, RESTORE_FOLDER), "no date"
        prefix = "%04d-%02d" % month
        same = sorted(p for p in self.ptops.values() if os.path.basename(p).startswith(prefix))
        if len(same) > 1 and self.cfg.home_name:
            home = [p for p in same if self.cfg.home_name.lower() in os.path.basename(p).lower()]
            same = home if len(home) == 1 else same
        if len(same) == 1:
            return same[0], "the folder of its month (%s)" % prefix
        at_home = pc.side_of(x.rec, self.cfg) == "home" and self.cfg.home_name
        name = prefix + (" " + self.cfg.home_name if at_home else "")
        return self.new_top(name, "photos"), "new folder for its month (%s)" % prefix

    def plan_restore(self):
        """Photos in photocleanup's holding folder that exist nowhere else."""
        for x in sorted(self.col.by_area["holding"], key=lambda i: i.file):
            if x.rec.get("k") not in ("photo", "video") or self.an.holding_copies(x):
                continue
            orig = self.an.original_of(x.file)
            if x.rec.get("k") == "video":
                self.note(x, "video in photocleanup's holding folder with no other copy: move it back by hand "
                             "(it came from %s)" % self.an.rel(orig), "holding: video without another copy")
                continue
            folder, why = self.restore_folder(x, orig)
            self.move("restore", x, folder, os.path.basename(x.file),
                      "no other copy anywhere; %s" % why, extra={"from": orig})

    def plan_empty(self):
        """Photos and videos of 0 bytes in Photos and the Videos folder."""
        for x in sorted(self.col.by_area["photos"] + self.col.by_area["videos"], key=lambda i: i.file):
            if x.rec["s"] or x.rec.get("k") not in ("photo", "video") or x.file in self.handled:
                continue
            why = self.untouchable(x)
            if why:
                self.note(x, "empty file (0 bytes), but " + why, "empty file used by Premiere")
                continue
            self.add("empty", x, "0 bytes: the file has nothing inside, so nothing is lost")
            self.free(x.file)

    def plan_onedrive(self):
        """Identical copies next to each other in a Photos folder whose names
        differ only by a copy suffix ('-PCNAME-3', ' (1)')."""
        for g in self.an.groups:
            by_dir = defaultdict(list)
            for x in g:
                if self.an.area[x.file] == "photos":
                    by_dir[os.path.dirname(x.file)].append(x)
            for d, xs in by_dir.items():
                if len(xs) < 2 or len({pc.base_name(x.file) for x in xs}) != 1:
                    continue
                keep = min(xs, key=lambda x: (pc.base_name(x.file) != stem_of(x.file).lower(),
                                              not self.albums.get(x.file), len(os.path.basename(x.file)), x.file))
                for x in xs:
                    if x is keep:
                        continue
                    if self.cfg.check_albums and not self.albums_ok:
                        self.note(x, "copy of %s, left: albums could not be checked (run as root)"
                                  % os.path.basename(keep.file), "OneDrive copy: albums not checked")
                    elif self.albums.get(x.file) and not self.albums.get(keep.file):
                        self.note(x, "copy of %s, but this one is in album %s" % (
                            os.path.basename(keep.file), ", ".join(self.albums[x.file][:3])),
                            "OneDrive copy: in an album")
                    else:
                        self.remove("onedrive", x, keep, "identical to %s in the same folder"
                                    % os.path.basename(keep.file))

    def plan_photos_in_videos(self):
        an = self.an
        for x in sorted(self.col.by_area["videos"], key=lambda i: i.file):
            if x.rec.get("k") != "photo" or x.file in self.handled:
                continue
            why = self.untouchable(x)
            if why:
                self.note(x, "photo in the Videos folder, " + why, "photo in Videos used by Premiere")
                continue
            info = an.vinfo.get(x.file) or {}
            stem = stem_of(x.file)
            if PLEX_ART_RE.match(stem) or any(
                    n.lower() != os.path.basename(x.file).lower() and os.path.splitext(n)[0].lower() == stem.lower()
                    and pc.kind_of(mc.ext_of(n)) == "video" for n in self.listing(os.path.dirname(x.file)).values()):
                self.note(x, "artwork for a video (Plex poster or thumbnail), or a Live Photo next to its video: "
                             "left", "artwork or Live Photo next to a video: left")
                continue
            cs = an.copies(x, ("photos", "shared"))
            same = [c for c, how in cs if how == "same file"]
            if same:
                keep = sorted(same, key=lambda c: (an.area[c.file] != "photos", c.file))[0]
                self.remove("photo_copy", x, keep, "identical copy in %s" % an.rel(os.path.dirname(keep.file)))
                continue
            if cs:
                better = [c for c, _ in cs if pc.pixels(c.rec) >= pc.pixels(x.rec) > 0
                          and self.same_aspect(c.rec, x.rec)]
                if better:
                    keep = sorted(better, key=lambda c: (an.area[c.file] != "photos", c.file))[0]
                    self.remove("photo_copy", x, keep, "same photo in %s, as large or larger"
                                % an.rel(os.path.dirname(keep.file)))
                else:
                    smaller = sorted((c for c, _ in cs if 0 < pc.pixels(c.rec) < pc.pixels(x.rec)
                                      and self.same_aspect(c.rec, x.rec) and c.file not in self.handled
                                      and self.same_way_up(x, c)),
                                     key=lambda c: (an.area[c.file] != "photos", c.file))
                    if smaller and self.larger == "replace":
                        self.add("replace", x, "%dx%d instead of %dx%d: replaces %s in place (same name and place, "
                                 "so albums keep it); the old version goes to the holding folder" % (
                                     x.rec["w"], x.rec["h"], smaller[0].rec["w"], smaller[0].rec["h"],
                                     " and ".join(an.rel(c.file) for c in smaller)),
                                 keep=smaller[0].file,
                                 extra={"targets": [[c.file, c.rec["s"], c.rec["m"]] for c in smaller]})
                        self.free(x.file)
                        for c in smaller:
                            self.handled.add(c.file)
                    else:
                        c = cs[0][0]
                        turned = [c2 for c2, _ in cs if not self.same_way_up(x, c2)]
                        self.note(x, "same photo as %s, but this copy is %s: compare and keep the better one by "
                                     "hand" % (an.rel(c.file), "larger (larger_photos = list)" if smaller else
                                               "shown turned the other way (%s, the copy %s)" % (
                                                   pc.upright(x), pc.upright(turned[0])) if turned else
                                               "cut differently or of unknown size"),
                                  "photo in Videos: larger than the Photos copy")
                continue
            if mc.ext_of(x.file) in mc.GRAPHIC_EXT and not x.rec.get("model") and x.rec.get("ds") != "exif":
                self.note(x, "graphic or screenshot (no camera data), probably made for the video: left",
                          "graphic in Videos: left")
                continue
            top = self.top_of(x.file, self.vroot)
            if not top:
                self.note(x, "photo directly in the Videos folder (no event folder): move it by hand",
                          "photo without an event folder")
                continue
            day = mc.rday(x.rec)
            folder, how = self.pair(os.path.basename(top), day, "photos")
            wanted = self.new_names.get(norm(os.path.basename(top)))
            if not folder and wanted and norm(wanted) in self.ptops:
                folder, how = self.ptops[norm(wanted)], "[names] settings"
            if not folder:
                folder = self.new_top(wanted or os.path.basename(top), "photos")
                how = "new Photos folder with the event's %sname" % ("new " if wanted else "")
            self.pair_log.setdefault(("photos", top), Counter())[(folder, how)] += 1
            role = info.get("role")
            self.move("to_photos", x, folder, os.path.basename(x.file),
                      "%s%s" % (how, " (from %s)" % info.get("sub") if role in ("stills", "other") and info.get("sub")
                                else ""))

    @staticmethod
    def same_way_up(a, b):
        """Both shown the same way round (EXIF orientation counts): portrait, landscape or square."""
        ua, ub = pc.upright(a), pc.upright(b)
        return ua == ub or "square" in (ua, ub)

    @staticmethod
    def same_aspect(ra, rb):
        a, b = pc.pixels(ra) and max(ra["w"], ra["h"]) / float(min(ra["w"], ra["h"])), \
            pc.pixels(rb) and max(rb["w"], rb["h"]) / float(min(rb["w"], rb["h"]))
        return bool(a and b and abs(a - b) <= 0.02 * b)

    def plan_videos_in_photos(self):
        an = self.an
        clips = [x for x in sorted(self.col.by_area["photos"], key=lambda i: i.file)
                 if x.rec.get("k") == "video" and x.file not in self.handled]
        # identical clips in two Photos folders: one moves, the others go to holding
        by_group = defaultdict(list)
        for x in clips:
            g = an.ident_of.get(x.file)
            if g is not None:
                by_group[g].append(x)
        second = {}
        for g, xs in by_group.items():
            if len(xs) > 1:
                keep = min(xs, key=lambda x: (not self.month_fits(x), len(x.file), x.file))
                for x in xs:
                    if x is not keep:
                        second[x.file] = keep
        for x in clips:
            twin = an.trailer_copy_of(x)
            if twin is not None:
                self.note(x, "copy of the trailer %s in its Photos folder (by design)" % an.rel(twin.file),
                          "trailer copy in Photos (by design)")
                continue
            why = self.untouchable(x)
            if why:
                self.note(x, "video in Photos, " + why + " (moving it would make it offline there)",
                          "video in Photos used by Premiere")
                continue
            cs = an.copies(x, mc.VID_AREAS + ("films",))
            same = [c for c, how in cs if how == "same file"]
            if same:
                keep = sorted(same, key=lambda c: (mc.AREA_PRIO.get(an.area[c.file], 9), c.file))[0]
                self.remove("video_copy", x, keep, "identical copy in %s" % an.rel(os.path.dirname(keep.file)))
                continue
            if cs:
                bigger = [c for c, _ in cs if c.rec["s"] >= x.rec["s"]]
                if bigger:
                    keep = sorted(bigger, key=lambda c: (mc.AREA_PRIO.get(an.area[c.file], 9), c.file))[0]
                    self.remove("video_copy", x, keep, "same recording in %s (that file is as large or larger)"
                                % an.rel(os.path.dirname(keep.file)))
                else:
                    self.note(x, "same recording as %s, but this file is larger: compare and keep the better "
                                 "one by hand" % an.rel(cs[0][0].file), "video in Photos: larger than the Videos copy")
                continue
            if x.file in second:
                self.remove("video_copy", x, second[x.file], "identical copy in %s, which moves to the Videos "
                            "folder" % an.rel(os.path.dirname(second[x.file].file)))
                continue
            if mc.finished(x):
                self.plan_to_library(x)
                continue
            self.plan_clip_move(x)

    def plan_film_copies(self):
        """A film in the library that also sits in the Videos folder (same file): the library copy stays."""
        for g in self.an.groups:
            lib = sorted((x for x in g if self.an.area[x.file] == "films"), key=lambda x: (len(x.file), x.file))
            if not lib:
                continue
            for x in g:
                if self.an.area[x.file] != "videos" or x.file in self.handled:
                    continue
                why = self.untouchable(x)
                if why:
                    self.note(x, "copy of a library film, but " + why, "film copy used by Premiere")
                    continue
                self.remove("film_copy", x, lib[0], "identical to the film in %s" % self.an.rel(lib[0].file))

    # ---- finished films and trailers in the Videos folder: one home, the film library

    def facts(self, e):
        return self.ff.facts(e) if self.ff else {k: e.rec[k] for k in ("du", "w", "h") if e.rec.get(k)}

    def film_root_of(self, path):
        return next((r for r in self.film_roots if pc.inside(path, r)), None)

    def library_folder(self, ev):
        """(library folder for a video event's films, how), or (None, why not): the folder of the
        library films that belong to the event, the [films] settings, else a new folder named like
        the event (its Photos folder's name, as the event will be called)."""
        if not self.film_roots:
            return None, "no film library is set (finals_folders)"
        tops = Counter()
        for f in self.an.event_films.get(ev, ()):
            root = self.film_root_of(f.file)
            parts = os.path.relpath(f.file, root).split("/")
            tops[os.path.join(root, parts[0]) if len(parts) > 1 else root] += 1
        if tops:
            best = tops.most_common()
            if len(best) > 1 and best[0][1] == best[1][1]:
                return None, "its library films are in several folders (%s): move it by hand" % ", ".join(
                    self.an.rel(p) for p, _ in best[:3])
            return best[0][0], "the library folder of its films"
        name = os.path.basename(ev)
        for key, value in self.mcfg.film_events.items():
            if norm(value) == norm(name):
                for root in self.film_roots:
                    p = find_ci(root, key)
                    if p and os.path.isdir(p):
                        return p, "[films] settings"
        wanted = self.new_names.get(norm(name)) or (os.path.basename(self.photos_of[ev]) if ev in self.photos_of
                                                    else name)
        return os.path.join(self.film_roots[0], clean_name(wanted)), "new library folder named like the event"

    def trailer_dir(self, lib_dir):
        """Where trailers go in a library folder: its folder with "trailer" in the name, else a new
        "Trailer" folder (as in a long trip's film), so a trailer stays one by its place."""
        if lib_dir in self.film_roots:
            return lib_dir
        for n in sorted(self.listing(lib_dir).values()):
            if "trailer" in n.lower() and os.path.isdir(os.path.join(lib_dir, n)):
                return os.path.join(lib_dir, n)
        return os.path.join(lib_dir, "Trailer")

    def resolve_listed(self, text):
        """The file a [trailers] line names: Videos/..., <library folder>/... (e.g. Our Films/...)
        or a full path; capitals and double spaces don't matter. None if not found."""
        text = text.strip().strip("/") if not text.startswith("/") else text.strip()
        if text.startswith("/"):
            return text if os.path.isfile(text) else None
        parts = text.split("/", 1)
        if len(parts) < 2:
            return None
        head, rest = norm(parts[0]), " ".join(parts[1].lower().split())
        roots = ([self.vroot] if head == norm(os.path.basename(self.vroot)) else []) + \
            [r for r in self.film_roots if head == norm(os.path.basename(r))]
        for root in roots:
            hit = find_ci(root, "/".join(" ".join(x.split()) for x in rest.split("/")))
            if hit and os.path.isfile(hit):
                return hit
        return None

    def plan_trailers(self):
        """The trailers listed in [trailers]: a copy of each in its event's Photos folder (D1, D3);
        "move": a trailer only in the Videos folder moves into the film library first."""
        an = self.an
        in_photos = defaultdict(list)
        for p in self.col.by_area["photos"]:
            if p.rec.get("k") == "video":
                in_photos[film_key(p.file)].append(p)
        sources = []                     # (entry, path after apply, video event, Photos folder from the library)
        for text, (what, place) in self.trailer_list.items():
            path = self.resolve_listed(text)
            x = self.by_file.get(path) if path else None
            if x is None and what == "move":
                # moved by an earlier apply: the one library file of that name
                name = os.path.basename(text.strip()).lower()
                hits = [f for f in self.col.by_area["films"] if os.path.basename(f.file).lower() == name]
                x = hits[0] if len(hits) == 1 else None
            if x is None or x.rec.get("k") != "video":
                self.trailer_rows.append({"src": text, "event": None, "photos": None, "facts": {}, "size": 0,
                                          "listed": what, "why": "not found%s: check the [trailers] line" % (
                                              " as a video" if x is not None else "")})
                continue
            area = an.area[x.file]
            if area == "videos":
                ev = (an.vinfo.get(x.file) or {}).get("event")
                ph = None
            elif area == "films":
                ev, ph = an.film_match.get(x.file, (None, None))
            else:
                self.trailer_rows.append({"src": x.file, "event": None, "photos": None, "facts": {},
                                          "size": x.rec["s"], "listed": what,
                                          "why": "not in the Videos folder or the film library"})
                continue
            final, moved = x.file, None
            if what == "move" and area == "videos":
                why = self.untouchable(x)
                lib_dir, how = self.library_folder(ev) if ev and not why else (None, why or "no video event")
                if not lib_dir:
                    self.trailer_rows.append({"src": x.file, "event": ev, "photos": None, "facts": self.facts(x),
                                              "size": x.rec["s"], "listed": what,
                                              "why": "can't move it into the library: %s" % how})
                    continue
                a = self.move("trailer_move", x, self.trailer_dir(lib_dir), os.path.basename(x.file), how,
                              extra={"root": self.film_root_of(lib_dir)})
                final, moved = a["dst"], a["dst"]
            sources.append((x, final, ev, ph, what, moved, place))
        groups = OrderedDict()
        for x, final, ev, ph, what, moved, place in sources:
            folder = self.photos_of.get(ev) if ev else None
            if not folder and ph and os.path.isdir(ph) and pc.inside(ph, self.photos):
                folder = ph
            facts = self.facts(x)
            row = {"src": final, "now": x.file, "event": ev, "photos": folder, "facts": facts, "size": x.rec["s"],
                   "moves": bool(moved), "listed": what, "place": place}
            if what == "move" and not moved:
                row["note"] = "in the library already"
            self.trailer_rows.append(row)
            there = [p for p in in_photos.get(film_key(final), [])
                     if not (p.rec.get("du") and facts.get("du")) or abs(p.rec["du"] - facts["du"]) <= SAME_LENGTH]
            if there:
                row["why"] = "already in Photos: %s" % an.rel(there[0].file)
                continue
            if not folder:
                row["why"] = "no Photos folder found for %s" % (
                    "its event %s" % os.path.basename(ev) if ev else "it (no video event matches its name)")
                continue
            if not (self.ff and self.ff.ffmpeg):
                row["why"] = "the copy needs ffmpeg (%s)" % (self.ff.note if self.ff else "not checked")
                continue
            vc = facts.get("vc")
            if not vc or facts.get("vi") is None:
                row["why"] = "ffmpeg could not read it"
                continue
            if vc not in VIDEO_COPY_OK:
                row["why"] = "picture format %s: Synology Photos can't play it without converting the picture" % vc
                continue
            name = stem_of(final) + ".mp4"
            if name.lower() in self.listing(folder):
                row["why"] = "a file named %s is already in %s" % (name, an.rel(folder))
                continue
            if any(name.lower() == os.path.basename(r.get("dst", "")).lower() and r.get("photos") == folder
                   for r in self.trailer_rows if r is not row):
                row["why"] = "another listed trailer has the same name in %s" % an.rel(folder)
                continue
            row["name"] = name
            row["dst"] = os.path.join(folder, name)
            groups.setdefault(folder, []).append((x, final, ev, row))
        for folder, items in groups.items():
            ev = next((i[2] for i in items if i[2]), None)
            first, last, why, album = self.event_moments(folder, ev)
            if why:
                for i in items:
                    i[3]["why"] = why
                continue
            for place in ("start", "end"):
                these = sorted((i for i in items if i[3]["place"] == place), key=lambda i: os.path.basename(i[1]).lower())
                if not these:
                    continue
                if place == "start":
                    times = spread_before(first[0], len(these))
                    how = "before the first photo or clip%s (%s)" % (first[1], first[0].strftime("%Y-%m-%d %H:%M:%S"))
                else:
                    times = spread_after(last[0], len(these))
                    how = "after the last photo or clip%s (%s)" % (last[1], last[0].strftime("%Y-%m-%d %H:%M:%S"))
                for (x, final, ev_, row), when in zip(these, times):
                    self.add_trailer_copy(x, final, folder, row, when, how, album)
        for row in self.trailer_rows:
            if row.get("why", "").startswith("already in Photos"):
                self.review.append({"src": row["src"], "why": "listed trailer: " + row["why"], "size": row["size"],
                                    "group": "trailers: copy already in Photos (done)"})
            elif row.get("why"):
                self.review.append({"src": row["src"], "why": "listed trailer, not copied into Photos: " + row["why"],
                                    "size": row["size"], "group": "trailers: not copied into Photos"})

    def event_moments(self, folder, ev):
        """((first, note), (last, note), why not, album) of an event: its first and last photo (in the
        Photos folder) or clip (in the video event). Photos and clips more than 14 days apart are
        separate stretches; the one with the most items is the event. An event crossing New Year
        ends on its last day in the year its folder's name starts with (and begins in it)."""
        pts, albums = [], Counter()
        for p in self.col.by_area["photos"]:
            if not pc.inside(p.file, folder):
                continue
            for a in self.albums.get(p.file, ()):
                albums[a] += 1
            if mc.reliable(p.rec):
                t = vt.parse_dt(p.rec.get("d"))
                if t:
                    pts.append(t)
        if ev:
            for x in self.col.by_area["videos"]:
                info = self.an.vinfo.get(x.file) or {}
                if info.get("event") != ev or x.rec.get("k") != "video" or \
                        info.get("role") in ("edits", "trailers") or mc.finished(x):
                    continue
                t = vt.time_in_name(x.file) or (vt.parse_dt(x.rec["ad"]) if x.rec.get("ad") else None)
                if t:
                    pts.append(t)
        album = albums.most_common(1)[0][0] if albums else ""
        if not pts:
            return None, None, "no dated photo or clip of this event, so no date for the trailer", album
        pts.sort()
        stretches = [[pts[0]]]
        for t in pts[1:]:
            if (t.date() - stretches[-1][-1].date()).days > GAP_DAYS:
                stretches.append([t])
            else:
                stretches[-1].append(t)
        main = max(stretches, key=lambda s: (len(s), s[-1]))
        year = date_parts(os.path.basename(folder))[0] or (date_parts(os.path.basename(ev))[0] if ev else None)
        start, end = main, main
        if year and any(t.year == year for t in main):
            start = [t for t in main if t.year >= year]
            end = [t for t in main if t.year <= year]
        first = (start[0], " of %d" % year if start[0] != main[0] else "")
        last = (end[-1], " of %d" % year if end[-1] != main[-1] else "")
        return first, last, "", album

    def add_trailer_copy(self, x, final, folder, row, when, how, album):
        facts = row["facts"]
        if self.clock == "utc":
            ct = when                                     # Synology Photos shows it as written
        else:
            ct = dt.datetime.utcfromtimestamp(time.mktime(when.timetuple()))   # the NAS's local time
        audio = "copy" if facts.get("ac") in AUDIO_COPY_OK or facts.get("ai") is None else "aac"
        dst = os.path.join(folder, row["name"])
        self.listing(folder)[row["name"].lower()] = row["name"]
        a = {"kind": "trailer_copy", "src": final, "size": x.rec["s"], "mtime": x.rec["m"], "dst": dst,
             "reason": "dated %s %s" % (when.strftime("%Y-%m-%d %H:%M:%S"), how), "date": when.isoformat(" "),
             "sidecars": [], "event": row["event"] or "", "when": when.strftime("%Y-%m-%d %H:%M:%S"),
             "ct": ct.strftime("%Y-%m-%dT%H:%M:%S.000000Z"), "file_time": int(time.mktime(when.timetuple())),
             "vi": facts["vi"], "ai": facts.get("ai"), "audio": audio, "hevc": facts.get("vc") == "hevc",
             "album": album, "moves_first": final != x.file, "du": facts.get("du"), "clock": self.clock}
        row.update(when=a["when"], audio=audio, album=album, dst=dst, how=how)
        self.actions.append(a)
        self.stats["trailer_copy"] += 1

    def plan_to_library(self, x):
        """A finished video in Photos goes into the film library folder whose
        name shares a word with where it was (e.g. "2009 - EXPO" -> Expo),
        else into a folder named like its Photos folder in the first library."""
        if not self.film_roots:
            self.note(x, "finished video (made with %s), but no film library is set (finals_folders)"
                      % mc.made_with(x), "finished video in Photos")
            return
        words = set()
        for part in os.path.relpath(x.file, self.photos).split("/"):
            words |= mc.title_words(os.path.splitext(part)[0])
        cands = []
        for root in self.film_roots:
            cands.append(root)
            try:
                cands += [os.path.join(root, n) for n in sorted(os.listdir(root))
                          if os.path.isdir(os.path.join(root, n)) and not pc.skip_dir(n)]
            except OSError:
                pass
        scored = sorted(((len(words & mc.title_words(os.path.basename(c))), c) for c in cands), reverse=True)
        top = self.top_of(x.file, self.photos)
        if scored and scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            folder, how = scored[0][1], "library folder with a matching name"
        else:
            folder = os.path.join(self.film_roots[0], clean_name(os.path.basename(top) if top else "From Photos"))
            how = "new library folder with the Photos folder's name"
        root = next(r for r in self.film_roots if pc.inside(folder, r))
        self.move("to_library", x, folder, os.path.basename(x.file),
                  "finished video (made with %s); %s" % (mc.made_with(x), how), extra={"root": root})

    def month_fits(self, x):
        d = mc.rday(x.rec)
        top = self.top_of(x.file, self.photos)
        if not d or not top:
            return False
        y, m = date_parts(os.path.basename(top))
        return (y, m) == (d.year, d.month)

    def plan_clip_move(self, x):
        top = self.top_of(x.file, self.photos)
        if not top:
            self.note(x, "video directly in Photos (no event folder): move it by hand", "video without an event folder")
            return
        when, source, problem = vt.recording_time(x, None, lambda d: list(self.listing(d).values()))
        day = when.date() if when else mc.rday(x.rec)
        event, how = self.pair(os.path.basename(top), day, "videos")
        if not event:
            event, how = self.new_top(os.path.basename(top), "videos"), "new video event with the Photos folder's name"
        self.pair_log.setdefault(("videos", top), Counter())[(event, how)] += 1
        off = ""
        if day and not years_fit(os.path.basename(event), day):
            # e.g. a video from 2000, converted in 2020: that date is not the recording day
            off = "; its date (%s) doesn't fit the event, so no day folder" % day.isoformat()
            day = None
        folder = self.day_folder(event, day)
        stem, ext = os.path.splitext(os.path.basename(x.file))
        name = os.path.basename(x.file)
        renamed = ""
        if when and vt.CAMERA_NAME_RE.match(stem) and not vt.DONE_NAME_RE.match(stem):
            name = when.strftime("%Y%m%d_%H%M%S") + ext
            renamed = "; named by its recording time (%s)" % source
            if name.lower() in self.listing(folder):
                name = "%s_%s%s" % (when.strftime("%Y%m%d_%H%M%S"), stem, ext)
        albums = self.albums.get(x.file)
        self.move("to_videos", x, folder, name, how + renamed + off +
                  ("; leaves album %s" % ", ".join(albums[:3]) if albums else ""))

    def day_folder(self, event, day):
        """event/RAW/<existing day folder for that date>, else event/RAW/YYYY-MM-DD (event/RAW without a date)."""
        raw = os.path.join(event, self.mcfg.raw)
        if not day:
            return raw
        for n in sorted(self.listing(raw).values()):       # RAW/YYYY-MM-DD, as videotidy lays it out
            d = vt.day_folder(n)
            if d and d[0] == day and not d[1] and os.path.isdir(os.path.join(raw, n)):
                return os.path.join(raw, n)
        folder = os.path.join(raw, day.isoformat())
        self.listing(raw)[day.isoformat()] = day.isoformat()
        self.names.setdefault(folder, {})
        return folder

    # ---- event names in Photos and Videos

    def premiere_inside(self, folder):
        """Premiere projects that use (or may use) files inside folder."""
        out = set()
        for d in (self.an.used_by, self.an.maybe_used):
            for path, projects in d.items():
                if pc.inside(path, folder):
                    out.update(os.path.basename(p) for p in projects)
        return sorted(out)

    def plan_renames(self):
        """A video event gets the name of its Photos folder (or its [names] name)."""
        self.renamed, self.not_renamed = [], []
        targets = {norm(os.path.basename(p)): p for p in self.vtops.values()}
        targets.update(self.new_tops["videos"])
        for ev, ph, how in self.name_rows:
            name = os.path.basename(ev)
            wanted = self.new_names.get(norm(name)) or (os.path.basename(ph) if ph else None)
            if not wanted or wanted == name or (norm(wanted) == norm(name) and norm(name) not in self.new_names):
                continue        # only spaces or capitals differ: not worth a rename
            why = ("[names] settings" if norm(name) in self.new_names else
                   "Photos folder %s (%s)" % (os.path.basename(ph), how))
            projects = self.premiere_inside(ev)
            if projects and self.policy != "follow":
                self.not_renamed.append((ev, wanted, "Premiere uses files in it: %s" % ", ".join(projects[:3])))
                continue
            other = targets.get(norm(wanted))
            if other and other != ev:
                self.not_renamed.append((ev, wanted, "a video event with that name exists already"))
                continue
            dst = os.path.join(self.vroot, wanted)
            for d in (self.an.used_by, self.an.maybe_used):
                for path, prs in d.items():
                    if pc.inside(path, ev):
                        for project in prs:
                            pair = (path, dst + path[len(ev):])
                            if pair not in self.relink[project]:
                                self.relink[project].append(pair)
            targets[norm(wanted)] = ev
            self.actions.append({"kind": "rename", "src": ev, "dst": dst, "size": 0, "mtime": 0, "reason": why,
                                 "date": "", "sidecars": []})
            self.stats["rename"] += 1
            self.renamed.append((ev, dst, why))

    def name_check(self):
        """[(Videos event, Photos folder or None, how)] for every event."""
        rows = []
        for key, ev in sorted(self.vtops.items()):
            name = os.path.basename(ev)
            path, how = self.pair_by_name(name, "photos")
            if not path and ev in self.vrange:
                lo, hi = self.vrange[ev]
                hits = [p for p, (plo, phi) in self.prange.items()
                        if plo <= hi and phi >= lo and related(name, os.path.basename(p))]
                if len(hits) == 1:
                    path, how = hits[0], "same dates"
            if path and not os.path.isdir(path):
                path, how = None, ""
            rows.append((ev, path, how))
        return rows


# --------------------------------------------------------------------------
# Report

def write_report(path, plan, sorter, an, seconds, name_rows):
    e = html.escape
    rel = an.rel
    acts = plan["actions"]
    by = defaultdict(list)
    for a in acts:
        by[a["kind"]].append(a)
    previews = mc.Previews(sorter.cfg.report_thumbnails)

    def img(p):
        uri = previews.src(p)
        return '<img src="%s" alt="">' % uri if uri else '<div class="noimg">no preview</div>'

    def size(items):
        return pc.human(sum(a["size"] for a in items))

    p = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1">'
         '<title>Photos and videos: clean split</title><style>%s%s</style></head><body><main>' % (pc.CSS, mc.EXTRA_CSS)]
    p.append("<h1>Photos in Photos, videos in Videos: what would change</h1>")
    p.append('<p class="muted">%s · mediasort %s · %s · %d min. Nothing has been changed yet.</p>' % (
        e(plan["created"].replace("T", " ")), VERSION, e(plan["album_note"]), round(seconds / 60.0)))
    p.append('<div class="wide"><table class="sum"><tr><th>Change</th><th>Files</th><th>Size</th></tr>')
    for kind, label in KIND_TEXT.items():
        if by[kind]:
            p.append('<tr><td><a href="#%s">%s</a></td><td class="n">%d</td><td class="n">%s</td></tr>'
                     % (KIND_ANCHOR.get(kind, kind), e(label), len(by[kind]), size(by[kind])))
    p.append('<tr><td><a href="#left">Left alone, listed for you</a></td><td class="n">%d</td><td></td></tr>'
             % len(plan["review"]))
    p.append("</table></div>")
    st = plan["stats"]
    notes = []
    if st.get("premiere folders"):
        notes.append("%s in your Premiere project folders (they belong to the projects)"
                     % mc.plural(st["premiere folders"], "photo"))
    if st.get("mobile videos"):
        notes.append("%s in MobileBackup (the phone backup)" % mc.plural(st["mobile videos"], "video"))
    if st.get("shared videos"):
        notes.append("%s in Shared Space" % mc.plural(st["shared videos"], "video"))
    if notes:
        p.append('<p class="muted">Not touched: %s.</p>' % e("; ".join(notes)))
    p.append('<div class="note"><b>Before apply:</b><ul style="margin:6px 0;padding-left:18px">'
             '<li>Close Premiere Pro on the Mac. Synology Drive passes the moves in the Videos folder on to the '
             'Mac.</li>'
             '<li>Pause the Cloud Sync tasks for Photos and Videos; they pass the moves on to OneDrive afterwards.</li>'
             '<li>Videos that move out of Photos also leave Synology Photos, its albums and On This Day.</li>'
             '<li>%s</li></ul></div>' % (
                 "Files a Premiere project uses move too (premiere_files = follow): relink them afterwards, see "
                 "the list below." if plan.get("premiere") == "follow" else
                 "Files a Premiere project uses are not touched (premiere_files = leave)."))

    def grouped(items, key):
        groups = OrderedDict()
        for a in sorted(items, key=lambda a: (key(a), a["src"])):
            groups.setdefault(key(a), []).append(a)
        return groups

    if by["to_photos"]:
        items = by["to_photos"]
        p.append('<h2 id="to_photos">Photos from the Videos folder into Photos (%d, %s)</h2>' % (len(items), size(items)))
        p.append('<p class="muted">Grouped by the Photos folder they go to. "Same name" and "similar name" '
                 'compare the event names; "same dates" means the photo was taken during that folder\'s dates. '
                 'A new folder gets the video event\'s name.</p>')
        for folder, xs in grouped(items, lambda a: os.path.dirname(a["dst"])).items():
            srcs = Counter(rel(sorter.top_of(a["src"], sorter.vroot) or os.path.dirname(a["src"])) for a in xs)
            hows = Counter(a["reason"].split(" (from")[0] for a in xs)
            new = not os.path.isdir(folder)
            p.append('<details><summary><b>%s</b>%s · %d · %s · from %s · %s</summary>' % (
                e(rel(folder)), ' <span class="tag">new</span>' if new else "", len(xs), size(xs),
                e(", ".join(s for s, _ in srcs.most_common(3))), e(", ".join(h for h, _ in hows.most_common(2)))))
            p.append('<div class="grid" style="margin-top:8px">')
            step = max(1, len(xs) // 8)
            for a in xs[::step][:8]:
                p.append('<div class="card">%s<div style="margin-top:4px">%s</div><span class="muted">%s</span></div>'
                         % (img(a["src"]), e(os.path.basename(a["src"])), e(a["date"][:10])))
            p.append('</div><ul class="files">%s</ul></details>' % "".join(
                "<li>%s</li>" % e(rel(a["src"])) for a in xs[:300]))
    if by["to_videos"]:
        items = by["to_videos"]
        p.append('<h2 id="to_videos">Videos from Photos into the Videos folder (%d, %s)</h2>' % (len(items), size(items)))
        p.append('<p class="muted">Grouped by the video event they go to, each into <code>RAW/&lt;day&gt;</code>. '
                 'Camera names get the recording date and time, like in videotidy.</p>')
        for event, xs in grouped(items, lambda a: sorter.top_of(a["dst"], sorter.vroot)).items():
            srcs = Counter(rel(sorter.top_of(a["src"], sorter.photos) or os.path.dirname(a["src"])) for a in xs)
            new = not os.path.isdir(event)
            p.append('<details><summary><b>%s</b>%s · %d · %s · from %s</summary>' % (
                e(rel(event)), ' <span class="tag">new</span>' if new else "", len(xs), size(xs),
                e(", ".join(s for s, _ in srcs.most_common(3)))))
            p.append('<div class="wide"><table class="list"><tr><th></th><th>Now</th><th>New place</th><th>Why</th>'
                     '<th>Size</th></tr>')
            for a in xs:
                p.append('<tr><td>%s</td><td class="f">%s</td><td class="f">%s</td><td>%s</td><td class="n">%s</td>'
                         '</tr>' % (img(a["src"]).replace('<div class="noimg">no preview</div>', ""),
                                    e(rel(a["src"])), e(os.path.relpath(a["dst"], event)), e(a["reason"]),
                                    pc.human(a["size"])))
            p.append("</table></div></details>")
    for kind in REMOVE_KINDS:
        items = by[kind]
        if not items:
            continue
        p.append('<h2 id="%s">%s (%d, %s)</h2>' % (kind, e(KIND_TEXT[kind]), len(items), size(items)))
        p.append('<p class="muted">Grouped by folder. "Identical" = the same file, byte for byte. Nothing is '
                 'deleted: the copies go to <code>%s/%s/holding/</code>.</p>' % (e(plan["work_folder"]), WORK_SUB))
        for folder, xs in grouped(items, lambda a: os.path.dirname(a["src"])).items():
            p.append('<details><summary><b>%s</b> · %d · %s</summary>' % (e(rel(folder)), len(xs), size(xs)))
            p.append('<div class="wide"><table class="list"><tr><th></th><th>To the holding folder</th><th>Kept</th>'
                     '<th>Why</th></tr>')
            for a in xs:
                tags = "".join('<span class="tag">album: %s</span>' % e(x) for x in a.get("albums", [])[:3])
                p.append('<tr><td>%s</td><td class="f">%s%s</td><td class="f">%s</td><td>%s</td></tr>' % (
                    img(a["src"]).replace('<div class="noimg">no preview</div>', ""), e(os.path.basename(a["src"])),
                    tags, e(rel(a.get("keep_final") or a["keep"])), e(a["reason"])))
            p.append("</table></div></details>")
    if by["replace"]:
        items = by["replace"]
        p.append('<h2 id="replace">Larger photos in the Videos folder replace their smaller copy (%d)</h2>' % len(items))
        p.append('<p class="muted">Same photo (same camera and second), same shape, more pixels. The larger one '
                 'is written into the smaller copy\'s file: same name, same place, so albums keep it. The old '
                 'version goes to <code>%s/%s/holding/&lt;run&gt;/replaced/</code>, the Videos copy to the '
                 'holding folder; undo puts both back.</p>' % (e(plan["work_folder"]), WORK_SUB))
        p.append('<div class="wide"><table class="list"><tr><th></th><th>Larger, in Videos</th><th>Replaces</th>'
                 '<th>Why</th></tr>')
        for a in items:
            p.append('<tr><td>%s</td><td class="f">%s</td><td class="f">%s</td><td>%s</td></tr>' % (
                img(a["src"]).replace('<div class="noimg">no preview</div>', ""), e(rel(a["src"])),
                "<br>".join(e(rel(t[0])) for t in a["targets"]), e(a["reason"].split(":")[0])))
        p.append("</table></div>")
    if plan.get("relink"):
        p.append("<h2>Premiere: relink after apply (%s)</h2>" % mc.plural(len(plan["relink"]), "project"))
        p.append('<p class="muted">premiere_files = follow: these projects use files that get a new place or '
                 'name. Open the project, then Link Media and point it to the new place.</p>')
        for project, pairs_ in sorted(plan["relink"].items()):
            p.append("<details><summary><b>%s</b> · %s</summary>" % (e(os.path.basename(project)),
                                                                    mc.plural(len(pairs_), "file")))
            p.append('<div class="wide"><table class="list"><tr><th>Now</th><th>New</th></tr>%s</table></div>'
                     '</details>' % "".join('<tr><td class="f">%s</td><td class="f">%s</td></tr>' % (
                         e(rel(old)), e(rel(new) if new.startswith("/") else new)) for old, new in pairs_))
    write_trailers(p, plan, sorter, an)
    if by["to_library"]:
        items = by["to_library"]
        p.append('<h2 id="to_library">Finished videos from Photos into the film library (%d, %s)</h2>'
                 % (len(items), size(items)))
        p.append('<div class="wide"><table class="list"><tr><th>Now</th><th>New place</th><th>Why</th></tr>')
        for a in items:
            p.append('<tr><td class="f">%s</td><td class="f">%s</td><td>%s</td></tr>' % (
                e(rel(a["src"])), e(rel(a["dst"])), e(a["reason"])))
        p.append("</table></div>")
    if by["restore"]:
        items = by["restore"]
        p.append('<h2 id="restore">Back from photocleanup\'s holding folder (%d)</h2>' % len(items))
        p.append('<p class="muted">photocleanup removed these as duplicates, but no other copy exists anywhere. '
                 'They go into the Photos folder whose dates cover them, else the folder of their month (not back '
                 'into MobileBackup, where photocleanup would remove them again).</p>')
        p.append('<div class="grid">')
        for a in items:
            p.append('<div class="card">%s<div style="margin-top:4px">%s</div><span class="muted">%s<br>to <b>%s</b>'
                     '<br>%s<br>was in %s</span></div>' % (
                         img(a["src"]), e(os.path.basename(a["src"])), e(a["date"][:10]),
                         e(rel(os.path.dirname(a["dst"]))), e(a["reason"].replace("no other copy anywhere; ", "")),
                         e(rel(os.path.dirname(a.get("from", ""))))))
        p.append("</div>")
    if by["empty"]:
        items = by["empty"]
        p.append('<h2 id="empty">Empty files (%d)</h2>' % len(items))
        p.append('<p class="muted">0 bytes: the file has nothing inside (a copy failed long ago). Where a full '
                 'copy of the clip exists, it stays where it is.</p><ul class="files">%s</ul>'
                 % "".join("<li>%s</li>" % e(rel(a["src"])) for a in items))

    # event names
    none = [(ev, ph, how) for ev, ph, how in name_rows if not ph]
    same = sum(1 for ev, ph, how in name_rows if ph and norm(os.path.basename(ev)) == norm(os.path.basename(ph)))
    p.append('<h2 id="rename">Event names in Videos and Photos (%d video events)</h2>' % len(name_rows))
    p.append('<p class="muted"><b>%d</b> video events already have a Photos folder with exactly the same name. The '
             'Photos name wins: the video event is renamed, Photos stays as it is (so albums are not touched). '
             'If a pair is wrong, add a line <code>Photos name = Videos name</code> to a <code>[pairs]</code> '
             'section in the settings; <code>[names]</code> gives an event a new name.</p>' % same)
    if by["rename"]:
        p.append("<h3>Renamed (%d)</h3>" % len(by["rename"]))
        p.append('<div class="wide"><table class="list"><tr><th>Video event now</th><th>New name</th>'
                 '<th>From</th></tr>')
        for a in sorted(by["rename"], key=lambda a: a["src"]):
            p.append('<tr><td class="f">%s</td><td class="f"><b>%s</b></td><td>%s</td></tr>' % (
                e(os.path.basename(a["src"])), e(os.path.basename(a["dst"])), e(a["reason"])))
        p.append("</table></div>")
    if sorter.not_renamed:
        p.append("<h3>Not renamed (%d)</h3>" % len(sorter.not_renamed))
        p.append('<div class="wide"><table class="list"><tr><th>Video event</th><th>Would be</th><th>Why not</th>'
                 '</tr>')
        for ev, wanted, why in sorter.not_renamed:
            p.append('<tr><td class="f">%s</td><td class="f">%s</td><td>%s</td></tr>' % (
                e(os.path.basename(ev)), e(wanted), e(why)))
        p.append("</table></div>")
    if none:
        p.append("<h3>No Photos folder found (%d)</h3>" % len(none))
        p.append('<p class="muted">Fine for a video-only event. Photos moving out of these events get a new Photos '
                 'folder with the same name.</p><ul class="files">%s</ul>' % "".join(
                     "<li>%s</li>" % e(os.path.basename(ev)) for ev, _, _ in none))

    if plan["review"]:
        p.append('<h2 id="left">Left alone, listed for you (%d)</h2>' % len(plan["review"]))
        p.append('<p class="muted">These stay where they are, safely. Nothing here needs doing; look only if you '
                 'are curious.</p>')
        groups = OrderedDict()
        for r in sorted(plan["review"], key=lambda r: (r["group"], r["src"])):
            groups.setdefault(r["group"], []).append(r)
        for g, rs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            p.append('<details><summary><b>%s</b> · %d</summary><div class="wide"><table class="list">'
                     '<tr><th>File</th><th>Why</th></tr>' % (e(g), len(rs)))
            for r in rs[:300]:
                p.append('<tr><td class="f">%s</td><td>%s</td></tr>' % (e(rel(r["src"])), e(r["why"])))
            p.append("</table></div></details>")
    p.append('<h2>Next step</h2><p>If this looks right: close Premiere Pro, run <code>apply --test</code> (one change '
             'of each kind), look at those files in Synology Photos and File Station, then <code>apply</code>. '
             '<code>undo</code> reverses the last apply. A trailer copy is read back from Synology Photos after '
             'apply (its date there, in the task\'s log). Afterwards run <code>videotidy.py scan</code> once '
             'more: it checks the moved videos like the rest. Full list: <code>%s/%s/plan.csv</code>.</p>'
             % (e(plan["work_folder"]), WORK_SUB))
    p.append("</main></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(p))


def write_trailers(p, plan, sorter, an):
    """The trailers listed in [trailers]: moves into the library, copies into Photos, and why not."""
    e = html.escape
    rows = sorter.trailer_rows
    made = [r for r in rows if r.get("when")]
    moves = [a for a in plan["actions"] if a["kind"] == "trailer_move"]
    p.append('<h2 id="trailers">Trailers: your [trailers] list (%d lines)</h2>' % len(plan.get("trailers_listed", [])))
    if not plan.get("trailers_listed"):
        p.append('<p>No <code>[trailers]</code> section in the settings: no trailer copies.</p>')
        return
    p.append('<p class="muted">Exactly the files in the list are trailers; nothing else in the Videos folder or '
             'the library is touched. The original stays where it is ("move": a trailer only in the Videos folder '
             'goes into the film library first). The copy in Photos is an MP4 named like the trailer: the picture '
             'is copied as it is (not re-encoded), sound other than AAC or MP3 becomes AAC. Its date: the event\'s '
             'last day, a minute after its last photo or clip (several trailers a minute apart, by name; an event '
             'crossing New Year: its last day in the folder\'s year); ", start" in the list: the event\'s first '
             'day, a minute before its first photo or clip. Album Tool\'s next update adds it to the '
             'album made from the folder. trailer_clock = %s; after apply the date Synology Photos shows is read '
             'back (task log).</p>' % e(plan.get("trailer_clock", "utc")))
    if moves:
        p.append('<h3>Into the film library first (%d, %s)</h3><div class="wide"><table class="list">'
                 '<tr><th>Now (Videos)</th><th>New place</th><th>Why there</th></tr>' % (
                     len(moves), pc.human(sum(a["size"] for a in moves))))
        for a in moves:
            p.append('<tr><td class="f">%s</td><td class="f">%s</td><td>%s</td></tr>' % (
                e(an.rel(a["src"])), e(an.rel(a["dst"])), e(a["reason"])))
        p.append("</table></div>")
    p.append('<h3>Copies into Photos (%d of %d, %s)</h3>' % (len(made), len(rows),
                                                            pc.human(sum(r["size"] for r in made))))
    groups = OrderedDict()
    for r in sorted(made, key=lambda r: (r["photos"], r["when"])):
        groups.setdefault(r["photos"], []).append(r)
    for folder, rs in groups.items():
        album = rs[0].get("album")
        dates = OrderedDict()
        for r in rs:
            dates.setdefault("%s, %s" % (r["when"][:10], r["how"]), None)
        p.append('<details open><summary><b>%s</b> · %s · album: %s · %s</summary><div class="wide">'
                 '<table class="list"><tr><th>Copy of</th><th>Facts</th><th>Sound</th><th>Copy</th>'
                 '<th>Date and time</th></tr>' % (
                     e(an.rel(folder)), mc.plural(len(rs), "trailer"),
                     e(album) if album else '<span class="muted">none known%s</span>' % (
                         "" if sorter.albums_ok else " (albums not checked)"),
                     e("; ".join(dates))))
        for r in rs:
            tag = ' <span class="tag">moves into the library now</span>' if r.get("moves") else ""
            if r.get("note"):
                tag += ' <span class="tag">%s</span>' % e(r["note"])
            p.append('<tr><td class="f">%s%s</td><td>%s</td><td>%s</td><td class="f">%s</td><td>%s</td></tr>' % (
                e(an.rel(r["src"])), tag, e(fmt_facts(r["src"], r["facts"], r["size"])),
                "as it is" if r["audio"] == "copy" else "to AAC (%s)" % e(r["facts"].get("ac", "")),
                e(os.path.basename(r["dst"])), e(r["when"])))
        p.append("</table></div></details>")
    left = [r for r in rows if r.get("why")]
    if left:
        p.append('<h3>Listed, but not copied (%d)</h3><div class="wide"><table class="list"><tr><th>Trailer</th>'
                 '<th>Event</th><th>Why</th></tr>' % len(left))
        for r in left:
            p.append('<tr><td class="f">%s</td><td>%s</td><td>%s</td></tr>' % (
                e(an.rel(r["src"]) if r["src"].startswith("/") else r["src"]),
                e(os.path.basename(r["event"]) if r["event"] else ""), e(r["why"])))
        p.append("</table></div>")
    if plan.get("films_paired"):
        p.append('<p class="muted">[films] read: %s.</p>' % e("; ".join(
            "%s = %s" % (k, v) for k, v in plan["films_paired"])))


# --------------------------------------------------------------------------
# Commands

def sort_ctx(ctx):
    s = copy.copy(ctx)
    s.work = os.path.join(ctx.work, WORK_SUB)
    return s


def cmd_scan(args, cfg, mcfg):
    ctx = pc.setup(args, cfg)
    t0 = time.time()
    albums, albums_ok, album_note = {}, False, "album check switched off (check_albums = no)"
    if cfg.check_albums:
        try:
            albums, n_albums, _ = pc.load_albums(cfg, args.user, ctx.photos)
            albums_ok = True
            album_note = "%d albums checked" % n_albums
        except pc.ApiError as err:
            album_note = "albums could not be checked (%s): OneDrive copies are left" % err
        pc.log(album_note)
    with pc.AsUser(ctx.pw):
        os.makedirs(ctx.work, exist_ok=True)
        try:
            with pc.Lock(os.path.join(ctx.work, ".lock")):
                return scan_inner(args, ctx, cfg, mcfg, albums, albums_ok, album_note, t0)
        finally:
            pc.write_log(ctx)


def scan_inner(args, ctx, cfg, mcfg, albums, albums_ok, album_note, t0):
    pairs = read_pairs(args.config)
    roots, skip, notes = mc.resolve_roots(ctx, cfg, mcfg)
    if not roots["videos"]:
        raise pc.ConfigError("the Videos folder was not found (videos_folder in the [media] settings)")
    for n in notes:
        pc.log("note: " + n)
    cache = pc.Cache(os.path.join(ctx.work, "cache.json"))
    col = mc.Collection()
    for area in mc.AREAS:
        for r in roots[area]:
            pc.log("%-9s %s" % (area + ":", r))
            mc.collect(col, area, r, skip.get(area, [ctx.work]), cache)
    pc.log("found %s (%d files read)" % (", ".join("%s %d" % (a, len(col.by_area[a])) for a in mc.AREAS),
                                         cache.parsed))
    an = mc.Analysis(ctx, cfg, mcfg, col, roots, albums)
    an.find_identical()
    an.find_similar()
    an.index_photos()
    an.index_videos()
    an.index_names()
    an.read_projects()
    an.index_films()
    policy = vt.premiere_policy(args.config)
    larger = media_choice(args.config, "larger_photos", ("replace", "list"), "list")
    sorter = Sorter(ctx, cfg, mcfg, an, col, roots, albums_ok, pairs, read_names(args.config), policy, larger)
    sorter.clock = media_choice(args.config, "trailer_clock", ("utc", "local"), "utc")
    sorter.trailer_list = read_trailer_list(args.config)
    pc.log("settings: %d trailers listed ([trailers]), %d library folders paired ([films])" % (
        len(sorter.trailer_list), len(mcfg.film_events)))
    sorter.ff = FF(read_section(args.config, "media").get("ffmpeg", "auto"), ctx.pw)
    if sorter.ff.ffmpeg:
        pc.log("ffmpeg: %s%s" % (sorter.ff.ffmpeg, ", ffprobe: %s" % sorter.ff.ffprobe if sorter.ff.ffprobe else ""))
    else:
        pc.log("note: %s: no facts about films, no trailer copies" % sorter.ff.note)
    sorter.plan()
    name_rows = sorter.name_rows
    for k, v in cache.old.items():          # keep the rest of the cache
        cache.data.setdefault(k, v)
    cache.save()
    sctx = sort_ctx(ctx)
    os.makedirs(sctx.work, exist_ok=True)
    actions = sorted(sorter.actions, key=lambda a: (KIND_ORDER[a["kind"]], a["src"]))
    plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"), "user": ctx.pw.pw_name,
            "home": ctx.home, "photos": ctx.photos, "videos": sorter.vroot, "work_folder": cfg.work_folder,
            "album_note": album_note, "stats": dict(sorter.stats), "actions": actions, "review": sorter.review,
            "premiere": policy, "relink": {k: v for k, v in sorter.relink.items()},
            "ffmpeg": sorter.ff.ffmpeg, "trailer_clock": sorter.clock,
            "trailers_listed": list(sorter.trailer_list.items()),
            "films_paired": sorted(mcfg.film_events.items())}
    tmp = os.path.join(sctx.work, PLAN_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(sctx.work, PLAN_NAME))
    with open(os.path.join(sctx.work, "plan.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["what", "file", "new place / kept copy", "size", "why"])
        for a in actions:
            w.writerow([a["kind"], an.rel(a["src"]), an.rel(a.get("dst") or a.get("keep_final") or a.get("keep")),
                        a["size"], a["reason"]])
        for r in sorter.review:
            w.writerow(["left alone", an.rel(r["src"]), "", r["size"], r["why"]])
        for ev, ph, how in name_rows:
            w.writerow(["event name", an.rel(ev), an.rel(ph) if ph else "", "", how or "no Photos folder found"])
    write_report(os.path.join(sctx.work, "report.html"), plan, sorter, an, time.time() - t0, name_rows)
    kinds = Counter(a["kind"] for a in actions)
    pc.log("plan: %s; %d left alone" % (", ".join("%d %s" % (kinds[k], k) for k in KIND_TEXT if kinds[k])
                                         or "nothing to change", len(sorter.review)))
    pc.log("report: %s" % os.path.join(sctx.work, "report.html"))
    return 0


def cmd_apply(args, cfg, mcfg):
    ctx = pc.setup(args, cfg)
    sctx = sort_ctx(ctx)
    copies = []                      # trailer copies made: read back from Synology Photos afterwards
    try:
        with pc.AsUser(ctx.pw):
            with pc.Lock(os.path.join(ctx.work, ".lock")):
                rc = apply_inner(args, ctx, sctx, copies)
        if copies:
            read_back(cfg, ctx, copies)          # as root: synowebapi needs it
        return rc
    finally:
        with pc.AsUser(ctx.pw):
            pc.write_log(ctx)


def apply_inner(args, ctx, sctx, copies):
    try:
        with open(os.path.join(sctx.work, PLAN_NAME), encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        raise pc.ConfigError("no usable plan: run 'scan' first")
    if plan.get("user") != ctx.pw.pw_name or plan.get("home") != ctx.home:
        raise pc.ConfigError("the plan was made for another user: run 'scan' again")
    actions = plan["actions"]
    if args.test:
        # a test rename only for an event no other change touches, so the full run still finds its files;
        # a test trailer copy only of a trailer that is in the library already
        busy = [x for a in actions if a["kind"] != "rename"
                for x in (a["src"], a.get("dst"), a.get("keep"), a.get("keep_final")) if x]
        seen, picked = set(), []
        for a in actions:
            if a["kind"] in seen:
                continue
            if a["kind"] == "rename" and any(pc.inside(x, a["src"]) for x in busy):
                continue
            if a["kind"] == "trailer_copy" and a.get("moves_first"):
                continue
            seen.add(a["kind"])
            picked.append(a)
        actions = picked
    journal = pc.Journal(sctx.work)
    holding = os.path.join(sctx.work, "holding", journal.run_id)
    pc.log("mediasort apply%s: %d changes from the scan of %s" % (" --test" if args.test else "", len(actions),
                                                                  plan["created"]))
    done, skipped, moved, touched = Counter(), Counter(), [], set()

    def run(batch):
        for a in batch:
            try:
                if a["kind"] == "trailer_copy":
                    result = apply_trailer(a, ctx, plan, holding, journal)
                else:
                    result = apply_one(a, ctx, plan, holding, journal, moved)
            except OSError as err:
                result = "error: %s" % err
            if result == "ok":
                done[a["kind"]] += 1
                if a["kind"] == "trailer_copy":
                    copies.append(a)
                else:
                    touched.add(os.path.dirname(a["src"]))
                if args.test:
                    pc.log("  test %-10s %s -> %s" % (a["kind"], a["src"], a.get("dst") or "holding folder"))
            else:
                skipped[result] += 1
                pc.log("  skipped %s: %s" % (a["src"], result))

    try:
        run([a for a in actions if a["kind"] != "rename"])
        # folders emptied by the moves go before events are renamed
        for d in sorted(touched, key=len, reverse=True):
            for root in (plan["videos"], plan["photos"]):
                if pc.inside(d, root) and d != root:
                    remove_empty(d, root)
        run([a for a in actions if a["kind"] == "rename"])
    finally:
        journal.close()
    if journal.count == 0:
        os.remove(journal.path)
    move_cache(ctx, moved)
    pc.log("done: %s" % (", ".join("%d %s" % (n, k) for k, n in sorted(done.items())) or "nothing changed"))
    if skipped:
        pc.log("skipped: %s" % ", ".join("%d %s" % (n, k) for k, n in sorted(skipped.items())))
    if args.test and journal.count:
        pc.log("test run finished: check these in Synology Photos and File Station; 'undo' reverses them")
    return 0


def apply_one(a, ctx, plan, holding, journal, moved):
    src = a["src"]
    if a["kind"] == "rename":
        dst = a["dst"]
        if not os.path.isdir(src) or os.path.islink(src):
            return "already done" if os.path.isdir(dst) else "emptied by the moves, nothing left to rename"
        if not (pc.inside(src, plan["videos"]) and pc.inside(dst, plan["videos"])):
            return "outside the Videos folder"
        if os.path.lexists(dst) and os.path.realpath(dst) != os.path.realpath(src):
            return "the new name is taken"
        pc.move(src, dst)
        journal.write(op="move", src=src, dst=dst)
        moved.append((src, dst))
        return "ok"
    if not pc.unchanged(src, a["size"], a["mtime"]):
        return "already done" if not os.path.lexists(src) else "changed since the scan"
    if not pc.inside(src, ctx.home):
        return "outside the home folder"
    if a["kind"] == "replace":
        # the smaller copies get this file's content under their own name and place (albums keep them)
        for t, size, mtime in a["targets"]:
            if not pc.unchanged(t, size, mtime):
                return "a copy to replace has changed since the scan"
            if not os.access(t, os.W_OK):
                return "no write access to %s" % t
        for t, size, mtime in a["targets"]:
            backup = pc.holding_path(holding, ctx, t, "replaced")
            os.makedirs(os.path.dirname(backup), exist_ok=True)
            shutil.copy2(t, backup)
            journal.write(op="replace", target=t, backup=backup)     # first: undo can always put it back
            pc.write_into(src, t)
        dst = pc.holding_path(holding, ctx, src)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        pc.move(src, dst)
        journal.write(op="move", src=src, dst=dst)
        return "ok"
    if a["kind"] in REMOVE_KINDS or a["kind"] == "empty":
        keeps = [k for k in (a.get("keep"), a.get("keep_final")) if k]
        if keeps and not any(os.path.isfile(k) for k in keeps):
            return "the copy to keep is gone"
        pairs = [(src, pc.holding_path(holding, ctx, src))]
        pairs += [(s, pc.holding_path(holding, ctx, s)) for s, _ in a["sidecars"] if os.path.lexists(s)]
        for s, d in pairs:
            os.makedirs(os.path.dirname(d), exist_ok=True)
            pc.move(s, d)
            journal.write(op="move", src=s, dst=d)
        return "ok"
    dst = a["dst"]
    library = a["kind"] in ("to_library", "trailer_move")
    root = a.get("root") if library else plan["videos"] if a["kind"] == "to_videos" else plan["photos"]
    if not root or not pc.inside(dst, root):
        return "new place outside %s" % os.path.basename(root or "the library")
    folder = os.path.dirname(dst)
    probe = folder
    while not os.path.isdir(probe) and pc.inside(probe, root) and probe != root:
        probe = os.path.dirname(probe)
    if not (writable(probe) if library else os.access(probe, os.W_OK)):
        return "no write access to %s" % probe
    pc.makedirs_logged(folder, journal, root)
    used = {n.lower() for n in os.listdir(folder)}
    name = unique_name(os.path.basename(dst), used)
    dst = os.path.join(folder, name)
    pc.move(src, dst)
    journal.write(op="move", src=src, dst=dst)
    moved.append((src, dst))
    for s, d in a["sidecars"]:
        if os.path.lexists(s) and not os.path.lexists(d):
            pc.move(s, d)
            journal.write(op="move", src=s, dst=d)
    return "ok"


def apply_trailer(a, ctx, plan, holding, journal):
    """A trailer's copy in its Photos folder: made in the holding folder by ffmpeg, dated, then moved
    in. Undo moves it back to the holding folder (nothing is deleted)."""
    src, dst = a["src"], a["dst"]
    if not pc.unchanged(src, a["size"], a["mtime"]):
        return "the trailer is gone or has changed since the scan" if os.path.lexists(src) or \
            not a.get("moves_first") else "the trailer did not move into the library"
    if os.path.lexists(dst):
        return "already there"
    folder = os.path.dirname(dst)
    if not pc.inside(dst, plan["photos"]) or not os.path.isdir(folder):
        return "its Photos folder is gone"
    if not writable(folder):
        return "no write access to %s" % folder
    if shutil.disk_usage(folder).free < a["size"] + (2 << 30):
        return "not enough free space for the copy"
    key = plan.get("ffmpeg") or "auto"
    if key not in FF_CACHE:
        FF_CACHE[key] = FF(key, ctx.pw)
    ff = FF_CACHE[key]
    if not ff.ffmpeg:
        return ff.note
    tmp = pc.holding_path(holding, ctx, dst, "created")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    err = ff.copy(a, src, tmp)
    if not err and not os.path.isfile(tmp):
        err = "no file written"
    if not err:
        got = ff.facts(pc.Entry(tmp, {"s": os.path.getsize(tmp)}, True))
        want = a.get("du")
        if not got.get("vc") or (want and got.get("du") and abs(got["du"] - want) > SAME_LENGTH):
            err = "the copy doesn't look right (%s)" % (fmt_facts(tmp, got, os.path.getsize(tmp)) or "unreadable")
    if err:
        try:
            os.remove(tmp)                   # our own unfinished copy, not one of your files
        except OSError:
            pass
        return "ffmpeg: %s" % err
    os.utime(tmp, (a["file_time"], a["file_time"]))
    pc.move(tmp, dst)
    journal.write(op="move", src=tmp, dst=dst)
    return "ok"


class PhotosFolders(object):
    """Folder ids in Synology Photos (personal space), found from the root down, as albumtool does."""

    def __init__(self, api, photos_root):
        self.api, self.photos = api, photos_root
        self.info, self.kids = {}, {}
        self.root = None

    def folder(self, fid):
        if fid not in self.info:
            f = self.api.call("SYNO.Foto.Browse.Folder", "get", 1, id=fid).get("folder") or {}
            self.info[fid] = (f.get("name") or "/", f.get("parent"))
        return self.info[fid]

    def find_root(self):
        items = self.api.call("SYNO.Foto.Browse.Item", "list", 1, offset=0, limit=1).get("list") or []
        if not items or items[0].get("folder_id") is None:
            raise pc.ApiError("no photo found in Synology Photos")
        fid = items[0]["folder_id"]
        for _ in range(60):
            name, parent = self.folder(fid)
            if name in ("/", "") or parent in (None, 0, fid):
                self.root = fid
                return
            fid = parent
        raise pc.ApiError("the Photos root folder was not found")

    def children(self, fid):
        if fid not in self.kids:
            self.kids[fid] = {}
            for f in self.api.pages("SYNO.Foto.Browse.Folder", "list", 1, 1000, id=fid):
                if f.get("id") is not None:
                    self.kids[fid][str(f.get("name") or "").rstrip("/").lower()] = f["id"]
        return self.kids[fid]

    def find(self, folder):
        """The folder id of a Photos folder, or None (not indexed yet)."""
        if self.root is None:
            self.find_root()
        fid, sofar = self.root, ""
        for part in os.path.relpath(folder, self.photos).split("/"):
            sofar += "/" + part
            hit = self.children(fid).get(sofar.lower())
            if hit is None:
                self.kids.pop(fid, None)        # look again next round
                return None
            fid = hit
        return fid


def read_back(cfg, ctx, copies):
    """Ask Synology Photos which date it shows for the trailer copies (it may take a few minutes to
    index them) and compare with the planned date."""
    api = pc.PhotosApi(cfg.synowebapi, ctx.pw.pw_name)
    folders = PhotosFolders(api, ctx.photos)
    todo = list(copies)
    deadline = time.time() + READBACK_WAIT
    pc.log("asking Synology Photos which date it shows for %s (up to %d minutes)" % (
        mc.plural(len(todo), "trailer copy", "trailer copies"), READBACK_WAIT // 60))
    ok, off = 0, []
    try:
        while todo:
            left, seen = [], {}
            for a in todo:
                folder = os.path.dirname(a["dst"])
                if folder not in seen:              # one listing per folder and round
                    fid = folders.find(folder)
                    seen[folder] = {} if fid is None else {
                        str(it.get("filename") or "").lower(): it
                        for it in api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, folder_id=fid)}
                item = seen[folder].get(os.path.basename(a["dst"]).lower())
                if item is None or not isinstance(item.get("time"), int):
                    left.append(a)
                    continue
                shown = dt.datetime.utcfromtimestamp(item["time"])
                planned = dt.datetime.strptime(a["when"], "%Y-%m-%d %H:%M:%S")
                diff = (shown - planned).total_seconds()
                if abs(diff) <= 90:
                    ok += 1
                    pc.log("  Synology Photos: %s shown on %s, as planned" % (
                        os.path.basename(a["dst"]), shown.strftime("%Y-%m-%d %H:%M")))
                else:
                    off.append((a, shown, diff))
            todo = left
            if not todo or time.time() >= deadline:
                break
            time.sleep(20)
    except pc.ApiError as err:
        pc.log("note: could not read the dates back from Synology Photos (%s): look at the trailer in its "
               "folder in Synology Photos" % err)
        return
    for a, shown, diff in off:
        hours = diff / 3600.0
        if abs(diff) >= 1800 and abs(diff - round(diff / 1800.0) * 1800) <= 90 and abs(hours) <= 14:
            hint = "%+g hours off (a time zone): set [media] trailer_clock = %s, then undo, scan and apply" % (
                hours, "utc" if a.get("clock") == "local" else "local")
        else:
            hint = "Synology Photos did not take the date from the file; check it there"
        pc.log("  Synology Photos: %s shown on %s, planned %s: %s" % (
            os.path.basename(a["dst"]), shown.strftime("%Y-%m-%d %H:%M"), a["when"][:16], hint))
    for a in todo:
        pc.log("  Synology Photos: %s not indexed yet after %d minutes: look later in %s" % (
            os.path.basename(a["dst"]), READBACK_WAIT // 60, os.path.relpath(os.path.dirname(a["dst"]),
                                                                           ctx.home)))
    pc.log("read back: %d as planned, %d off, %d not indexed yet" % (ok, len(off), len(todo)))


def move_cache(ctx, moved):
    """Moved files and renamed folders keep their cached details (dates, hashes)."""
    if not moved:
        return
    path = os.path.join(ctx.work, "cache.json")
    try:
        with open(path, encoding="utf-8") as f:
            blob = json.load(f)
        files = blob.get("files") or {}
        for src, dst in moved:
            if src in files:
                files[dst] = files.pop(src)
            prefix = src.rstrip("/") + "/"
            for k in [k for k in files if k.startswith(prefix)]:
                files[dst.rstrip("/") + "/" + k[len(prefix):]] = files.pop(k)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(blob, f, separators=(",", ":"))
        os.replace(tmp, path)
    except (OSError, ValueError):
        pass


def remove_empty(d, root):
    """Remove folders emptied by apply (only Synology's @eaDir left), upwards to root."""
    while d != root and pc.inside(d, root) and os.path.isdir(d):
        before = os.path.isdir(d)
        vt.remove_if_empty(d, root)
        if before and os.path.isdir(d):
            return
        d = os.path.dirname(d)


def cmd_undo(args, cfg, mcfg):
    ctx = pc.setup(args, cfg)
    sctx = sort_ctx(ctx)
    with pc.AsUser(ctx.pw):
        try:
            with pc.Lock(os.path.join(ctx.work, ".lock")):
                if not os.path.isdir(sctx.work):
                    pc.log("nothing to undo")
                    return 0
                return pc.undo_inner(sctx)
        finally:
            pc.write_log(ctx)


def version_tuple(text):
    return tuple(int(x) for x in re.findall(r"\d+", text)[:3])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Photos in Photos, videos in the Videos folder")
    ap.add_argument("command", choices=("scan", "apply", "undo"))
    ap.add_argument("--user", required=True, help="DSM user name, e.g. alice")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (default: photocleanup.conf)")
    ap.add_argument("--test", action="store_true", help="apply: only one change of each kind")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("mediasort %s %s --user %s%s" % (VERSION, args.command, args.user, " --test" if args.test else ""))
    try:
        if version_tuple(mc.VERSION) < NEEDS_MEDIACHECK:
            raise pc.ConfigError("mediacheck.py %s is too old, %d.%d.%d or later is needed" % (
                (mc.VERSION,) + NEEDS_MEDIACHECK))
        if version_tuple(vt.VERSION) < NEEDS_VIDEOTIDY:
            raise pc.ConfigError("videotidy.py %s is too old, %d.%d.%d or later is needed" % (
                (vt.VERSION,) + NEEDS_VIDEOTIDY))
        cfg = pc.Config(args.config)
        mcfg = mc.MediaConfig(args.config)
        return {"scan": cmd_scan, "apply": cmd_apply, "undo": cmd_undo}[args.command](args, cfg, mcfg)
    except (pc.ConfigError, pc.ApiError, OSError) as err:
        pc.log("ERROR: %s" % err)
        return 1


if __name__ == "__main__":
    sys.exit(main())
