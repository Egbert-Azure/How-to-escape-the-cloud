#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
videotidy.py 1.1.5 - tidy up raw video in the Videos folder of a Synology NAS:
every clip in Videos/<event>/RAW/<recording day>/, named by its recording time.

  * Day folders: every clip of an event goes into RAW/YYYY-MM-DD, the day it
    was recorded, wherever it is now (directly in the event folder, in RAW,
    in a folder like "Day 1 2010-04-21", "8-17-2015" or "Lavesum 2010-12-25").
    A folder's own words stay in the new name: "2010-12-25 Lavesum". A clip
    recorded outside the years in the event's name ("2000 ..." with a 2020
    date) or without a sure recording time gets no day folder and is listed.
    A clip without a time whose name carries the recording date (Windows
    Phone WP_20141128_004.mp4, Windows import "2017 07 04_1607.MP4") goes into
    the day folder of that date and keeps its name. A camera clip in an
    Edits or Trailer folder (raw footage kept for a trailer, with its own
    recording time, not made with an editing program) goes into its day
    folder too; finished videos and trailers there are mediasort's: they
    belong in the film library.
  * Identical copies: when the Videos folder holds the same file more than
    once, one copy is kept (the one in the right event and folder)
    and the others go to the holding folder.
  * Camera names: clips named by the camera or an import tool (00322.MTS,
    MAH00115.MP4, "2017 08 01_1572.MTS", 20130807124818.m2ts) are renamed to
    their recording date and time, like phone videos: 20130807_124818.MTS.
    The time comes from the clip itself (AVCHD camcorders store it in every
    clip), from Sony's XML sidecar, from phone metadata, or from a date and
    time already in the name of the clip or an identical copy (also Windows
    Phone names: WP_20180627_20_40_45_Pro.mp4). Never from the file date.
    When the name and the clip agree, the name's second is kept (Sony
    PlayMemories names are often one second later than the first frame).
    An MP4 that a Sony camcorder recorded together with an AVCHD clip ("Dual
    Video REC") takes that clip's time. Sidecar files (.xml, .lrv, .xmp)
    follow the clip.
  * Leftovers: Sony PlayMemories files (.modd, .moff, .thm), Windows preview
    files and system files (Thumbs.db, .DS_Store) go to the holding folder.

Files a Premiere Pro project uses: [media] premiere_files = follow (they move
and get their new name too; relink them in Premiere, the report lists them)
or leave (default: never touched). Never touched: anything outside the
Videos folder (e.g. the Premiere project folders), Stills folders, finished
videos in Edits/Trailers folders, camcorder card structures.

Like photocleanup: scan (read-only report) -> apply --test -> apply; undo
reverses the last apply. Nothing is deleted: removed copies go to
PhotoCleanup/VideoTidy/holding/<run>/, and every change goes into an undo
journal there.

  videotidy.py scan  --user alice
  videotidy.py apply --user alice --test
  videotidy.py apply --user alice
  videotidy.py undo  --user alice

Needs photocleanup.py (1.6+) and mediacheck.py (1.1+) in the same folder and
uses their settings file. Only the Python 3.8 standard library is used.
Egbert H. Schroeer. MIT license, see LICENSE.
"""

import argparse
import configparser
import copy
import csv
import datetime as dt
import html
import json
import os
import re
import shutil
import sys
import time
import _strptime  # noqa: F401  (loaded while the script can still read everything, see photocleanup)
from collections import Counter, OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import mediacheck as mc
except ImportError:
    sys.stderr.write("videotidy.py needs mediacheck.py and photocleanup.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)
pc = mc.pc

VERSION = "1.1.5"
NEEDS_MEDIACHECK = (1, 1)
WORK_SUB = "VideoTidy"
PLAN_NAME = "plan.json"

CAMERA_NAME_RE = re.compile(
    r"^(?:\d{3,6}"                                        # 00322 (AVCHD camcorders)
    r"|(?:19|20)\d{12}"                                   # 20130807124818 (Sony PlayMemories)
    r"|(?:19|20)\d{2} \d{2} \d{2}_\d{3,6}"                # 2017 08 01_1572 (Windows import)
    r"|(?:mah|mvi|mov|dsc|dscf|pict|m2u|clip|dji|img|c)_?\d{3,6}"   # MAH00115, MVI_1234, C0001
    r"|(?:gopr|gp\d\d|gx\d\d)\d{4})$", re.I)              # GoPro
DONE_NAME_RE = re.compile(r"^(?:19|20)\d{6}_\d{6}(?:_.+)?$")
DT_IN_NAME_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})_?(\d{2})(\d{2})(\d{2})(?!\d)")
# Windows Phone: WP_20180627_20_40_45_Pro (the phone's local time)
WP_NAME_RE = re.compile(r"^WP_((?:19|20)\d{2})(\d{2})(\d{2})_(\d{2})_(\d{2})_(\d{2})(?!\d)", re.I)
# the recording date without a time: Windows Phone WP_20141128_004, Windows import "2017 07 04_1607"
DAY_IN_NAME_RES = (re.compile(r"^WP_((?:19|20)\d{2})(\d{2})(\d{2})_\d{3,4}(?!\d)", re.I),
                   re.compile(r"^((?:19|20)\d{2}) (\d{2}) (\d{2})_\d{3,6}$"))
# a day folder: "2013-08-07", or with the folder's own words after the date: "2010-12-25 Lavesum"
DAY_FOLDER_RE = re.compile(r"^((?:19|20)\d{2})-(\d{2})-(\d{2})(?:\s+(\S.*?))?\s*$")
DAY_N_RE = re.compile(r"\bday\s*\d+\b", re.I)
DATE_BIT_RE = re.compile(r"(?<!\d)(?:(?:19|20)\d{2}[-_.]\d{1,2}[-_.]\d{1,2}|\d{1,2}[-./]\d{1,2}[-./](?:19|20)\d{2})(?!\d)")
SONY_XML_RE = re.compile(rb'CreationDate\s+value="((?:19|20)\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})')
SIDECAR_EXT = {"xml", "lrv", "xmp"}          # follow their clip
LEFTOVER_EXT = {"modd": "Sony PlayMemories file", "moff": "Sony PlayMemories file",
                "thm": "camera preview file", "mxc3": "Windows preview file", "tnl": "Windows preview file"}
LEFTOVER_NAMES = {"thumbs.db": "system file", "desktop.ini": "system file", ".ds_store": "system file"}
CARD_DIRS = {"bdmv", "avchd", "stream", "private"}     # camcorder card structure: left as it is
KIND_ORDER = {"leftover": 0, "remove": 1, "rename": 2, "move": 3}
TWIN_CLIP_EXT = {"mts", "m2ts"}
TWIN_TOL = 4              # seconds between the MP4 header and the AVCHD clip (after the offset)
TWIN_STEP = 1800          # time zones are whole or half hours
TWIN_MAX = 14 * 3600


# --------------------------------------------------------------------------
# Recording time

def parse_dt(text):
    try:
        return dt.datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def stem_of(path):
    return os.path.splitext(os.path.basename(path))[0]


def day_folder(name):
    """(date, its own words) for a day folder "YYYY-MM-DD" or "YYYY-MM-DD Lavesum", else None."""
    m = DAY_FOLDER_RE.match(name)
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), (m.group(4) or "").strip()
    except ValueError:
        return None


def folder_label(name):
    """A folder's own words without its date and "Day n": "Lavesum 2010-12-25" -> "Lavesum",
    "Day 1 12-28-2015" -> "", "Otter" -> "Otter"."""
    text = DATE_BIT_RE.sub(" ", DAY_N_RE.sub(" ", name))
    return " ".join(text.split()).strip(" -–_,.")


def years_fit(name, day):
    """Does a date fit the years in an event name ("2000 ...", "2005-2021 ...",
    "2014 until today ...")? Names without a year fit everything; early January
    counts for the year before (New Year's Eve). Same rule as mediasort."""
    years = [int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", name)]
    if not years:
        return True
    lo, hi = min(years), max(years)
    if re.search(r"\b(today|heute|now|jetzt|until)\b", name, re.I):
        hi = max(hi, dt.date.today().year)
    return lo <= day.year <= hi or (day.year == hi + 1 and day.month == 1 and day.day <= 7)


def premiere_policy(path):
    """[media] premiere_files: follow (files a Premiere project uses move too) or leave (default)."""
    cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    try:
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                cp.read_file(f)
    except configparser.Error as e:
        raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
    value = cp.get("media", "premiere_files", fallback="leave").strip().lower() or "leave"
    if value not in ("follow", "leave"):
        raise pc.ConfigError("[media] premiere_files must be follow or leave")
    return value


def time_in_name(path):
    name = os.path.basename(path)
    if name.upper().startswith("PXL_"):      # Pixel names are in UTC
        return None
    m = WP_NAME_RE.match(stem_of(path)) or DT_IN_NAME_RE.search(stem_of(path))
    if not m:
        return None
    try:
        d = dt.datetime(*[int(x) for x in m.groups()])
    except ValueError:
        return None
    return d if 1990 <= d.year <= dt.date.today().year + 1 else None


def day_in_name(path):
    """The recording date a phone or import tool put into the name (no time), else None."""
    for rx in DAY_IN_NAME_RES:
        m = rx.match(stem_of(path))
        if m:
            try:
                d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
            return d if 1990 <= d.year <= dt.date.today().year + 1 else None
    return None


def sony_xml_time(path, listing):
    """Local recording time from Sony's <clip>M01.XML sidecar, if there is one."""
    want = (stem_of(path) + "M01.XML").lower()
    for n in listing(os.path.dirname(path)):
        if n.lower() == want:
            try:
                with open(os.path.join(os.path.dirname(path), n), "rb") as f:
                    m = SONY_XML_RE.search(f.read(65536))
            except OSError:
                return None
            if m:
                try:
                    return dt.datetime.strptime(m.group(1).decode("ascii"), "%Y-%m-%dT%H:%M:%S")
                except ValueError:
                    return None
    return None


def header_time(rec):
    """The MP4/MOV header's creation time as stored (UTC or local, unknown)."""
    try:
        d = dt.datetime(1904, 1, 1) + dt.timedelta(seconds=int(rec.get("vt") or 0))
    except (OverflowError, ValueError, TypeError):
        return None
    return d if d.year >= 2000 else None


def phone_time(e):
    """Local time from phone metadata (Apple's creation date) in MP4/MOV."""
    ext = mc.ext_of(e.file)
    if ext not in pc.BMFF_VIDEO_EXT:
        return None
    try:
        meta = pc.read_file_meta(e.file, ext, e.rec["s"])
    except Exception:
        return None
    return parse_dt(meta.get("vdate")) if meta.get("vdate") else None


def recording_time(e, group, listing):
    """(datetime, where it came from, problem). Only sources that give the
    camera's local time; the file date never counts."""
    inside = parse_dt(e.rec.get("ad")) if e.rec.get("ad") else None
    named = time_in_name(e.file)
    named_how = "its name"
    if named is None:
        for x in group or ():
            named = time_in_name(x.file)
            if named:
                named_how = "the name of an identical copy"
                break
    if inside:
        if named and abs((inside - named).total_seconds()) > 90:
            return None, "", "the date inside the clip (%s) and %s (%s) disagree" % (
                inside, named_how, named)
        if named:       # same recording; keep the second the name already has
            return named, "%s, confirmed inside the clip" % named_how, ""
        return inside, "inside the clip", ""
    xml = sony_xml_time(e.file, listing)
    if xml:
        return xml, "Sony XML sidecar", ""
    phone = phone_time(e)
    if phone:
        return phone, "phone metadata", ""
    if named:
        return named, named_how, ""
    if e.rec.get("vt"):
        return None, "", "only the camera's header time (time zone unknown)"
    return None, "", "no recording time in the clip or its name"


# --------------------------------------------------------------------------
# Planning

class Planner(object):
    def __init__(self, ctx, cfg, mcfg, an, col, vroot, policy="leave"):
        self.ctx, self.cfg, self.mcfg, self.an, self.col, self.vroot = ctx, cfg, mcfg, an, col, vroot
        self.policy = policy     # files a Premiere project uses: follow or leave
        self.actions = []
        self.review = []
        self.names = {}          # folder -> lower-case names present after the planned changes
        self.new_dirs = {}       # (RAW folder, date, words) -> planned day folder
        self.relink = defaultdict(list)   # Premiere project -> [(old path, new path)]
        self.stats = Counter()
        self.times = {}
        self.group_of = {}       # file -> identical copies in the Videos folder
        self.twins = {}          # MP4 file -> (AVCHD clip entries, offset in half hours)

    def listing(self, d):
        if d not in self.names:
            try:
                self.names[d] = {n: None for n in os.listdir(d)}
            except OSError:
                self.names[d] = {}
        return list(self.names[d])

    def taken(self, d, name):
        self.listing(d)
        return name.lower() in {n.lower() for n in self.names[d]}

    def take(self, d, name):
        self.listing(d)
        self.names[d][name] = None

    def free(self, path):
        d, name = os.path.split(path)
        self.listing(d)
        self.names[d].pop(name, None)

    def sidecars(self, path):
        """[(sidecar path, suffix after the name, 'name'|'stem')] next to a clip."""
        d, name = os.path.split(path)
        stem = stem_of(path)
        out = []
        for n in self.listing(d):
            if n == name:
                continue
            low = n.lower()
            if low.startswith(name.lower() + "."):
                out.append((os.path.join(d, n), n[len(name):], "name"))
            elif (os.path.splitext(n)[0].lower() == stem.lower() and mc.ext_of(n) in SIDECAR_EXT) or \
                    low == (stem + "M01.XML").lower():
                out.append((os.path.join(d, n), n[len(stem):], "stem"))
        return out

    def when(self, e, group=None):
        if e.file not in self.times:
            r = recording_time(e, group, self.listing)
            if r[0] is None and e.file in self.twins:
                clips, k = self.twins[e.file]
                t = self.when(clips[0], self.group_of.get(clips[0].file))[0]
                if t:
                    shown = min(clips, key=lambda x: self.keep_score(x, clips))
                    r = (t, "its AVCHD twin %s (dual recording, header time %+g h)" % (
                        os.path.basename(shown.file), k / 2.0), "")
            self.times[e.file] = r
        return self.times[e.file]

    def content_key(self, e):
        g = self.group_of.get(e.file)
        return g[0].file if g else e.file

    def find_twins(self, videos):
        """Sony camcorders with "Dual Video REC" record a small MP4 together
        with every AVCHD clip. The MP4's header time is the clip's time plus
        a fixed offset (the time zone, if the camera writes UTC), the same for
        all twins of an event. A twin is accepted only when the MP4 is smaller
        than the clip, the offset is a whole or half hour (+-4 s), and at least
        two MP4s of the event share it (or it is 0, or another event proved
        it). Otherwise the MP4 stays listed as 'header time only'."""
        clips = defaultdict(dict)    # event -> content key -> [time, entries]
        mp4s = defaultdict(dict)     # event -> content key -> [header time, entries]
        for e in videos:
            ev = self.event_of(e)
            if not ev or not e.rec["s"] or e.rec.get("k") != "video":
                continue
            ext = mc.ext_of(e.file)
            group = self.group_of.get(e.file)
            if ext in TWIN_CLIP_EXT and e.rec.get("ad"):
                t = recording_time(e, group, self.listing)[0]
                if t:
                    clips[ev].setdefault(self.content_key(e), [t, []])[1].append(e)
            elif ext == "mp4" and CAMERA_NAME_RE.match(stem_of(e.file)) and not DONE_NAME_RE.match(stem_of(e.file)):
                h = header_time(e.rec)
                if h and recording_time(e, group, self.listing)[2].startswith("only the camera's header"):
                    mp4s[ev].setdefault(self.content_key(e), [h, []])[1].append(e)
        cand = defaultdict(dict)     # event -> mp4 key -> [(offset, residual, clip key)]
        support = defaultdict(Counter)
        for ev, ms in mp4s.items():
            for mk, (h, ents) in ms.items():
                found = []
                for ck, (t, cents) in clips.get(ev, {}).items():
                    if ents[0].rec["s"] >= cents[0].rec["s"]:
                        continue
                    diff = (h - t).total_seconds()
                    k = int(round(diff / TWIN_STEP))
                    res = abs(diff - k * TWIN_STEP)
                    if abs(k * TWIN_STEP) <= TWIN_MAX and res <= TWIN_TOL:
                        found.append((k, res, ck))
                if found:
                    cand[ev][mk] = found
                    for k in {f[0] for f in found}:
                        support[ev][k] += 1
        proven = {k for cnt in support.values() for k, n in cnt.items() if n >= 2}
        for ev, cnt in support.items():
            ranked = cnt.most_common()
            k, n = ranked[0]
            if len(ranked) > 1 and ranked[1][1] == n:
                continue                                  # two offsets fit equally well: unsure
            if n < 2 and k != 0 and k not in proven:
                continue
            chosen = {}
            for mk, found in cand[ev].items():
                fits = sorted((res, ck) for kk, res, ck in found if kk == k)
                if not fits or (len(fits) > 1 and fits[1][0] == fits[0][0]):
                    continue
                chosen[mk] = fits[0][1]
            used = Counter(chosen.values())
            for mk, ck in chosen.items():
                if used[ck] > 1:
                    continue                              # two MP4s for one clip: unsure
                for m in mp4s[ev][mk][1]:
                    self.twins[m.file] = (clips[ev][ck][1], k)

    def used(self, e):
        """Premiere projects that use (or may use) this file."""
        return sorted(set(self.an.used_by.get(e.file, ())) | set(self.an.maybe_used.get(e.file, ())))

    def untouchable(self, e):
        if self.in_card(e.file):
            return "inside a camcorder card structure"
        if self.policy == "follow":
            return ""
        used = self.an.used_by.get(e.file)
        if used:
            return "used by Premiere: %s" % ", ".join(sorted(os.path.basename(p) for p in used))
        maybe = self.an.maybe_used.get(e.file)
        if maybe:
            return "maybe used by Premiere (a file of this name): %s" % ", ".join(
                sorted(os.path.basename(p) for p in maybe))
        return ""

    def in_card(self, path):
        return any(p.lower() in CARD_DIRS for p in os.path.relpath(path, self.vroot).split("/")[:-1])

    def event_of(self, e):
        return self.top_event(e.file)

    def top_event(self, path):
        """The event folder: the folder directly in Videos that holds the file (also when it isn't
        dated, e.g. "Class Reunion/RAW/2025-10-18/...")."""
        rel = os.path.relpath(path, self.vroot).split("/")
        return os.path.join(self.vroot, rel[0]) if len(rel) > 1 else None

    def day_folder_of(self, path):
        """Date of the day folder a file sits in (below an event), or None."""
        parent = os.path.dirname(path)
        if os.path.dirname(parent) == self.vroot:
            return None
        d = day_folder(os.path.basename(parent))
        return d[0] if d else None

    def day_dir(self, raw, day, words=""):
        """The day folder for this date (and the old folder's own words) in RAW:
        an existing one, one planned already, else a new "YYYY-MM-DD[ words]"."""
        key = (raw, day, words.lower())
        if key in self.new_dirs:
            return self.new_dirs[key]
        for n in sorted(self.listing(raw)):
            d = day_folder(n)
            if d and d[0] == day and d[1].lower() == words.lower() and os.path.isdir(os.path.join(raw, n)):
                self.new_dirs[key] = os.path.join(raw, n)
                return self.new_dirs[key]
        self.new_dirs[key] = os.path.join(raw, day.isoformat() + (" " + words if words else ""))
        return self.new_dirs[key]

    def placement(self, e, when, problem, name_day=None):
        """(folder the clip belongs in, why) or (None, why it stays; "" = it is fine where it is).
        The folder layout: <event>/RAW/<YYYY-MM-DD>/. Without a time, the date in the name
        (name_day) decides the day folder."""
        ev = self.top_event(e.file)
        if not ev:
            return None, ""
        rel = os.path.relpath(os.path.dirname(e.file), ev)
        parts = [] if rel == "." else rel.split("/")
        role = self.mcfg.role_of(parts[0]) if parts else None
        if role in ("edits", "trailers", "stills"):
            if role != "stills" and when is not None and e.rec.get("k") == "video" and not mc.finished(e) \
                    and not self.in_card(e.file) and years_fit(os.path.basename(ev), when.date()):
                day = when.date()
                return self.day_dir(os.path.join(ev, self.mcfg.raw), day), \
                    "camera clip in %s (raw footage): recorded on %s" % ("/".join(parts), day.isoformat())
            return None, "in the %s folder (finished videos and trailers belong in the film library)" % parts[0]
        if self.in_card(e.file):
            return None, "inside a camcorder card structure"
        in_raw = bool(parts) and self.mcfg.role_of(parts[0]) == "raw"
        sub = parts[1:] if in_raw else parts            # below RAW, or below the event
        if len(sub) > 1:
            return None, "in a nested folder (%s)" % "/".join(parts)
        here = sub[0] if sub else ""
        raw = os.path.join(ev, parts[0] if in_raw else self.mcfg.raw)
        where = "/".join(parts) or "the event folder"
        if when is None and name_day is None:
            if not parts:
                return raw, "no sure recording time (%s): into %s, no day folder" % (problem, os.path.basename(raw))
            if in_raw and not here:
                return None, "no sure recording time (%s): stays in %s, no day folder" % (problem, where)
            return None, "no sure recording time (%s): stays in %s" % (problem, where)
        day = when.date() if when else name_day
        if not years_fit(os.path.basename(ev), day):
            text = "recorded on %s, outside the years in the event's name" % day.isoformat()
            if not parts:
                return raw, text + ": into %s, no day folder" % os.path.basename(raw)
            return None, text + ": stays in %s" % where
        cur = day_folder(here) if here else None
        if in_raw and cur and cur[0] == day:
            return None, ""
        words = cur[1] if cur else (folder_label(here) if here else "")
        why = "recorded on %s%s" % (day.isoformat(), "" if when else " (the date in its name; no time)")
        if words:
            why += "; the folder's own words stay: %s" % words
        return self.day_dir(raw, day, words), why

    def plan_leftovers(self):
        """Sony PlayMemories files, Windows previews and system files: to the holding folder."""
        for path, st in pc.walk_files(self.vroot, [self.ctx.work], include_all=True):
            if self.in_card(path):
                continue
            name = os.path.basename(path)
            what = LEFTOVER_EXT.get(mc.ext_of(name)) or LEFTOVER_NAMES.get(name.lower())
            if not what and name.startswith("._"):
                what = "Mac resource file (._)"
            if not what:
                continue
            ev = self.top_event(path)
            self.actions.append({"kind": "leftover", "src": path, "size": st.st_size, "mtime": int(st.st_mtime),
                                 "reason": what, "event": ev or "", "sidecars": []})
            self.free(path)

    def keep_score(self, e, group):
        info = self.an.vinfo.get(e.file) or {}
        role = info.get("role")
        rank = 0 if role in ("raw", "edits") else (1 if role in ("stills", "trailers") else 2)
        when = self.when(e, group)[0]
        ev = self.event_of(e)
        m = pc.DATE_PREFIX_RE.match(os.path.basename(ev)) if ev else None
        wrong_event = bool(when and m and (int(m.group(1)), int(m.group(2))) != (when.year, when.month))
        fday = self.day_folder_of(e.file)
        wrong_day = bool(when and fday and fday != when.date())
        return (wrong_event, rank, wrong_day, len(e.file), e.file)

    def plan(self):
        videos = [e for e in self.col.by_area["videos"]]
        group_of = self.group_of
        removed = set()
        vgroups = []
        for g in self.an.groups:
            members = sorted((x for x in g if self.an.area[x.file] == "videos"), key=lambda x: x.file)
            if len(members) < 2:
                continue
            vgroups.append(members)
            for x in members:
                group_of[x.file] = members
        self.find_twins(videos)
        # 0. leftovers (Sony PlayMemories files, Windows previews, system files)
        self.plan_leftovers()
        # 1. identical copies inside the Videos folder (a copy a Premiere project uses is kept)
        for members in vgroups:
            protected = [x for x in members if self.used(x) or self.in_card(x.file)]
            keep = protected or [min(members, key=lambda x: self.keep_score(x, members))]
            for x in members:
                if x in keep:
                    continue
                side = self.sidecars(x.file)
                self.add("remove", x, None, "identical copy of %s" % self.rel(keep[0].file), keep=keep[0].file,
                         sidecars=[(s, None) for s, _, _ in side])
                removed.add(x.file)
                self.free(x.file)
                for s, _, _ in side:
                    self.free(s)
        # 2. names and day folders
        for e in sorted(videos, key=lambda x: x.file):
            if e.file in removed or e.rec.get("k") != "video":
                continue
            if not e.rec["s"]:
                self.note(e, "empty file (0 bytes): nothing to rename; mediacheck looks for a full copy")
                continue
            if self.in_card(e.file):
                self.note(e, "inside a camcorder card structure: left as it is")
                continue
            stem, ext = os.path.splitext(os.path.basename(e.file))
            camera = bool(CAMERA_NAME_RE.match(stem)) and not DONE_NAME_RE.match(stem)
            group = group_of.get(e.file)
            when, source, problem = self.when(e, group)
            if e.rec.get("ad"):
                self.stats["clip date"] += 1
                if time_in_name(e.file) or any(time_in_name(x.file) for x in group or ()):
                    self.stats["checked"] += 1
                    if problem.startswith("the date inside"):
                        self.stats["disagree"] += 1
                    else:
                        self.stats["agree"] += 1
                        if when and when != parse_dt(e.rec["ad"]):
                            self.stats["name second"] += 1
            if source.startswith("its AVCHD twin"):
                self.stats["twins"] += 1
            name_day = None
            if when is None and not problem.startswith("the date inside"):
                name_day = day_in_name(e.file) or next((d for d in (day_in_name(x.file) for x in group or ())
                                                        if d), None)
            new_dir, where_why = self.placement(e, when, problem, name_day)
            new_name = when.strftime("%Y%m%d_%H%M%S") + ext if camera and when else None
            if when is None and camera:
                self.note(e, "camera name, not renamed: " + (
                    "only the date in its name, no time (the date gives the day folder)" if name_day else problem))
            elif when is None and problem.startswith("the date inside"):
                self.note(e, problem)
            if not new_dir and where_why and not (when is None and camera):
                self.note(e, where_why)
            if not new_dir and not new_name:
                continue
            why = self.untouchable(e)
            if why:
                self.note(e, "would be %s, but %s" % (
                    "renamed" if new_name else "moved to its day folder", why))
                continue
            folder = new_dir or os.path.dirname(e.file)
            name = new_name or os.path.basename(e.file)
            if self.taken(folder, name) and os.path.join(folder, name) != e.file:
                if new_name:
                    name = "%s_%s%s" % (when.strftime("%Y%m%d_%H%M%S"), stem, ext)
                name = self.unique(folder, name)
            dst = os.path.join(folder, name)
            if dst == e.file:
                continue
            new_stem = os.path.splitext(name)[0]
            side = []
            for s, suffix, how in self.sidecars(e.file):
                target = os.path.join(folder, (name if how == "name" else new_stem) + suffix)
                if self.taken(folder, os.path.basename(target)):
                    continue
                side.append((s, target))
            self.free(e.file)
            self.take(folder, name)
            for s, target in side:
                self.free(s)
                self.take(folder, os.path.basename(target))
            kind = "rename" if new_name else "move"
            reason = []
            if new_name:
                reason.append("recording time from %s" % source)
            if new_dir:
                reason.append(where_why)
            self.add(kind, e, dst, "; ".join(reason), sidecars=side, when=when,
                     moved=bool(new_dir) and os.path.dirname(dst) != os.path.dirname(e.file))
            for project in self.used(e):
                self.relink[project].append((e.file, dst))
        # the copy to keep may itself get a new name: apply accepts both places
        final = {a["src"]: a["dst"] for a in self.actions if a.get("dst")}
        for a in self.actions:
            if a["kind"] == "remove":
                a["keep_final"] = final.get(a["keep"], a["keep"])
        # 3. copies left alone because Premiere uses them, for the record
        for g in self.an.groups:
            members = [x for x in g if self.an.area[x.file] == "videos"]
            prot = [x for x in members if self.used(x) or self.in_card(x.file)]
            if len(members) > 1 and len(prot) > 1:
                for x in prot:
                    self.note(x, "identical copies, all kept: %s" % (
                        "used by Premiere: " + ", ".join(os.path.basename(p) for p in self.used(x))
                        if self.used(x) else "inside a camcorder card structure"))
        self.stats["new day folders"] = len({os.path.dirname(a["dst"]) for a in self.actions
                                             if a.get("moved") and not os.path.isdir(os.path.dirname(a["dst"]))
                                             and day_folder(os.path.basename(os.path.dirname(a["dst"])))})

    def unique(self, folder, name):
        stem, ext = os.path.splitext(name)
        k = 2
        while self.taken(folder, name):
            name = "%s (%d)%s" % (stem, k, ext)
            k += 1
        return name

    def add(self, kind, e, dst, reason, keep=None, sidecars=(), when=None, moved=False):
        a = {"kind": kind, "src": e.file, "size": e.rec["s"], "mtime": e.rec["m"], "reason": reason,
             "event": self.event_of(e) or ""}
        if dst:
            a["dst"] = dst
        if keep:
            a["keep"] = keep
        if when:
            a["when"] = when.isoformat(sep=" ")
        if moved:
            a["moved"] = True
        a["sidecars"] = [[s, d] for s, d in sidecars]
        self.actions.append(a)

    def note(self, e, why):
        if any(r["src"] == e.file and r["why"] == why for r in self.review):
            return
        self.review.append({"src": e.file, "why": why, "size": e.rec["s"], "event": self.event_of(e) or ""})

    def rel(self, path):
        return self.an.rel(path)


# --------------------------------------------------------------------------
# Report

def write_report(path, ctx, plan, planner, seconds):
    e = html.escape
    rel = planner.rel
    acts = plan["actions"]
    by = defaultdict(list)
    for a in acts:
        by[a["kind"]].append(a)
    moved = [a for a in acts if a.get("moved")]
    st = plan["stats"]
    p = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1">'
         '<title>Video tidy-up</title><style>%s%s</style></head><body><main>' % (pc.CSS, mc.EXTRA_CSS)]
    p.append("<h1>Raw video: what would change</h1>")
    p.append('<p class="muted">%s · videotidy %s · %d photos and videos in %s · %d min. Nothing has been changed '
             'yet.</p>' % (e(plan["created"].replace("T", " ")), VERSION, plan["files"], e(rel(plan["videos"])),
                           round(seconds / 60.0)))
    p.append('<div class="wide"><table class="sum"><tr><th>Change</th><th>Files</th><th>Size</th></tr>')
    rows = [("Moved into RAW/&lt;recording day&gt; (renamed or not)", len(moved), ""),
            ("… new day folders", st.get("new day folders", 0), ""),
            ("Renamed to recording date and time", len(by["rename"]), ""),
            ("Identical copies moved to the holding folder", len(by["remove"]),
             pc.human(sum(a["size"] for a in by["remove"]))),
            ("Leftovers (.modd, .moff, .thm, Windows previews, system files) to the holding folder",
             len(by["leftover"]), pc.human(sum(a["size"] for a in by["leftover"]))),
            ("Left alone, listed for you", len(plan["review"]), "")]
    for label, n, size in rows:
        p.append('<tr><td>%s</td><td class="n">%d</td><td class="n">%s</td></tr>' % (label, n, size))
    p.append("</table></div>")
    if st.get("checked"):
        p.append('<p><b>Date check:</b> %d clips carry their recording date inside. For %d of them the name of the '
                 'clip or of an identical copy also has date and time (Sony PlayMemories): <b>%d agree</b>, %d '
                 'disagree (those are left alone).</p>' % (st.get("clip date", 0), st["checked"], st.get("agree", 0),
                                                            st.get("disagree", 0)))
    elif st.get("clip date"):
        p.append('<p><b>Date check:</b> %d clips carry their recording date inside.</p>' % st["clip date"])
    if st.get("name second"):
        p.append('<p class="muted">For %d of the clips that agree, the name and the first frame are a second or so '
                 'apart. The name\'s time is kept, so <code>20100123142733.m2ts</code> simply becomes '
                 '<code>20100123_142733.m2ts</code>.</p>' % st["name second"])
    if st.get("twins"):
        p.append('<p><b>Dual recording:</b> %d MP4 files were recorded together with an AVCHD clip (Sony "Dual '
                 'Video REC": same recording, smaller file). They get the clip\'s date and time, so the pair '
                 'shares one name: <code>20170801_081411.MTS</code> and <code>20170801_081411.MP4</code>.</p>'
                 % st["twins"])
    p.append('<div class="note"><b>Before apply:</b><ul style="margin:6px 0;padding-left:18px">'
             '<li>Pause the Cloud Sync task for Videos (DSM → Cloud Sync → pause), so nothing syncs half '
             'renamed files.</li>'
             '<li>Close Premiere Pro on the Mac. Synology Drive passes the moves on to '
             '<code>~/Videos/Local-Videos</code>.</li>'
             '<li>%s</li></ul></div>' % (
                 "Files a Premiere project uses move too (premiere_files = follow): relink them in Premiere "
                 "afterwards, see the list below." if plan.get("premiere") == "follow" else
                 "Files a Premiere project uses are not touched (premiere_files = leave)."))
    if plan.get("relink"):
        p.append("<h2>Premiere: relink after apply (%s)</h2>" % mc.plural(len(plan["relink"]), "project"))
        p.append('<p class="muted">These projects use files that get a new place or name. Open the project, '
                 'Premiere shows them as offline: Link Media, then point it to the new place (untick File Name '
                 'for renamed clips).</p>')
        for project, pairs in sorted(plan["relink"].items()):
            p.append("<details><summary><b>%s</b> · %s</summary>" % (e(os.path.basename(project)),
                                                                    mc.plural(len(pairs), "file")))
            p.append('<div class="wide"><table class="list"><tr><th>Now</th><th>New</th></tr>')
            for old, new in pairs:
                p.append('<tr><td class="f">%s</td><td class="f">%s</td></tr>' % (e(rel(old)), e(rel(new))))
            p.append("</table></div></details>")
    new_dirs = sorted({os.path.dirname(a["dst"]) for a in moved if not os.path.isdir(os.path.dirname(a["dst"]))
                       and day_folder(os.path.basename(os.path.dirname(a["dst"])))})
    if new_dirs:
        per = OrderedDict()
        for d in new_dirs:
            per.setdefault(os.path.dirname(os.path.dirname(d)), []).append(os.path.basename(d))
        p.append("<h2>New day folders (%d)</h2>" % len(new_dirs))
        p.append('<p class="muted">Per event, inside RAW. A folder\'s own words stay after the date '
                 '(<code>Lavesum 2010-12-25</code> becomes <code>2010-12-25 Lavesum</code>); "Day 1" and dates '
                 'written otherwise (<code>8-17-2015</code>, <code>20.04.2015</code>) become the plain date.</p>')
        p.append('<div class="wide"><table class="list"><tr><th>Event</th><th>New day folders</th></tr>')
        for ev, names in per.items():
            p.append('<tr><td class="f">%s</td><td>%s</td></tr>' % (e(rel(ev)), e(", ".join(names))))
        p.append("</table></div>")

    def events(items):
        groups = OrderedDict()
        for a in sorted(items, key=lambda a: (a.get("event", ""), a["src"])):
            groups.setdefault(a.get("event") or os.path.dirname(a["src"]), []).append(a)
        return groups

    if by["leftover"]:
        p.append("<h2>Leftovers: to the holding folder (%d, %s)</h2>" % (
            len(by["leftover"]), pc.human(sum(a["size"] for a in by["leftover"]))))
        kinds = Counter(a["reason"] for a in by["leftover"])
        p.append('<p class="muted">%s. Not needed (Sony PlayMemories isn\'t used; Windows rebuilds its previews). '
                 'XML (Sony time zone) and .xmp stay with their clip.</p>' % e("; ".join(
                     "%s: %d" % (k, n) for k, n in kinds.most_common())))
        for ev, items in events(by["leftover"]).items():
            p.append("<details><summary><b>%s</b> · %d</summary><ul class=\"files\">%s</ul></details>" % (
                e(rel(ev)), len(items), "".join("<li>%s</li>" % e(rel(a["src"])) for a in items[:300])))
    if by["remove"]:
        p.append("<h2>Identical copies: to the holding folder (%d, %s)</h2>" % (
            len(by["remove"]), pc.human(sum(a["size"] for a in by["remove"]))))
        p.append('<p class="muted">Byte-for-byte the same file. The copy kept is the one in the event whose month '
                 'matches the recording, then in RAW/Edits, then in the right day folder.</p>')
        for ev, items in events(by["remove"]).items():
            p.append("<details><summary><b>%s</b> · %d · %s</summary>" % (
                e(rel(ev)), len(items), pc.human(sum(a["size"] for a in items))))
            p.append('<div class="wide"><table class="list"><tr><th>To the holding folder</th><th>Kept</th>'
                     '<th>Size</th></tr>')
            for a in items:
                p.append('<tr><td class="f">%s</td><td class="f">%s</td><td class="n">%s</td></tr>' % (
                    e(os.path.relpath(a["src"], ev) if ev and pc.inside(a["src"], ev) else rel(a["src"])),
                    e(os.path.relpath(a["keep"], ev) if ev and pc.inside(a["keep"], ev) else rel(a["keep"])),
                    pc.human(a["size"])))
            p.append("</table></div></details>")
    changes = by["rename"] + by["move"]
    if changes:
        p.append("<h2>Day folders and new names (%d)</h2>" % len(changes))
        p.append('<p class="muted">New name = recording date and time (camera clock), like phone videos. If two '
                 'clips start in the same second, the old name is added (<code>20130807_124818_00322.MTS</code>). '
                 'Sidecar files go along.</p>')
        for ev, items in events(changes).items():
            n_moved = sum(1 for a in items if a.get("moved"))
            p.append("<details><summary><b>%s</b> · %d into their day folder · %d renamed</summary>" % (
                e(rel(ev)), n_moved, sum(1 for a in items if a["kind"] == "rename")))
            p.append('<div class="wide"><table class="list"><tr><th>Now</th><th>New</th><th>Why</th></tr>')
            for a in items:
                src = os.path.relpath(a["src"], ev) if ev and pc.inside(a["src"], ev) else rel(a["src"])
                dst = os.path.relpath(a["dst"], ev) if ev and pc.inside(a["dst"], ev) else rel(a["dst"])
                extra = " (+%d sidecar)" % len(a["sidecars"]) if a["sidecars"] else ""
                p.append('<tr><td class="f">%s</td><td class="f">%s%s</td><td>%s</td></tr>' % (
                    e(src), e(dst), e(extra), e(a["reason"])))
            p.append("</table></div></details>")
    if plan["review"]:
        p.append("<h2>Left alone (%d)</h2>" % len(plan["review"]))
        why = Counter(" ".join(re.sub(r"\([^()]*(?:\([^()]*\)[^()]*)*\)|(?:19|20)\d{2}-\d{2}-\d{2}|:.*", "",
                                      r["why"]).split()) for r in plan["review"])
        p.append('<p class="muted">%s</p>' % e("; ".join("%s: %d" % (k, n) for k, n in why.most_common())))
        p.append('<div class="wide"><table class="list"><tr><th>File</th><th>Why</th></tr>')
        for r in sorted(plan["review"], key=lambda r: (r["why"].split(":")[0], r["src"]))[:500]:
            p.append('<tr><td class="f">%s</td><td>%s</td></tr>' % (e(rel(r["src"])), e(r["why"])))
        p.append("</table></div>")
        if len(plan["review"]) > 500:
            p.append('<p class="muted">… and %d more in plan.csv</p>' % (len(plan["review"]) - 500))
    p.append('<h2>Next step</h2><p>If this looks right: pause Cloud Sync for Videos, then run <code>apply --test</code> '
             '(one change of each kind) and look at those files in File Station, then <code>apply</code>. '
             '<code>undo</code> reverses the last apply. Full list: <code>%s/%s/plan.csv</code>.</p>'
             % (e(plan["work_folder"]), WORK_SUB))
    p.append("</main></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(p))


# --------------------------------------------------------------------------
# Commands

def video_ctx(ctx):
    v = copy.copy(ctx)
    v.work = os.path.join(ctx.work, WORK_SUB)
    return v


def cmd_scan(args, cfg, mcfg):
    ctx = pc.setup(args, cfg)
    ctx.config = args.config
    t0 = time.time()
    with pc.AsUser(ctx.pw):
        os.makedirs(ctx.work, exist_ok=True)
        try:
            with pc.Lock(os.path.join(ctx.work, ".lock")):
                return scan_inner(ctx, cfg, mcfg, t0)
        finally:
            pc.write_log(ctx)


def scan_inner(ctx, cfg, mcfg, t0):
    roots, skip, notes = mc.resolve_roots(ctx, cfg, mcfg)
    if not roots["videos"]:
        raise pc.ConfigError("the Videos folder was not found (videos_folder in the [media] settings)")
    vroot = roots["videos"][0]
    cache = pc.Cache(os.path.join(ctx.work, "cache.json"))
    col = mc.Collection()
    for area in ("videos", "premiere"):
        for r in roots[area]:
            pc.log("%-9s %s" % (area + ":", r))
            mc.collect(col, area, r, skip.get(area, [ctx.work]), cache)
    pc.log("found %d files in Videos, %d in the Premiere project folders (%d read)" % (
        len(col.by_area["videos"]), len(col.by_area["premiere"]), cache.parsed))
    an = mc.Analysis(ctx, cfg, mcfg, col, roots, {})
    an.find_identical()
    an.index_videos()
    an.index_names()
    an.read_projects()
    policy = premiere_policy(ctx.config)
    planner = Planner(ctx, cfg, mcfg, an, col, vroot, policy)
    planner.plan()
    for k, v in cache.old.items():          # keep the rest of photocleanup's cache (Photos)
        cache.data.setdefault(k, v)
    cache.save()
    vctx = video_ctx(ctx)
    os.makedirs(vctx.work, exist_ok=True)
    actions = sorted(planner.actions, key=lambda a: (KIND_ORDER[a["kind"]], 0))
    plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"), "user": ctx.pw.pw_name,
            "home": ctx.home, "videos": vroot, "work_folder": cfg.work_folder, "files": len(col.by_area["videos"]),
            "stats": dict(planner.stats), "actions": actions, "review": planner.review, "premiere": policy,
            "relink": {k: v for k, v in planner.relink.items()}}
    tmp = os.path.join(vctx.work, PLAN_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(vctx.work, PLAN_NAME))
    with open(os.path.join(vctx.work, "plan.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["what", "file", "new place / kept copy", "size", "why"])
        for a in actions:
            w.writerow([a["kind"], an.rel(a["src"]), an.rel(a.get("dst") or a.get("keep") or ""), a["size"],
                        a["reason"]])
        for r in planner.review:
            w.writerow(["left alone", an.rel(r["src"]), "", r["size"], r["why"]])
    write_report(os.path.join(vctx.work, "report.html"), ctx, plan, planner, time.time() - t0)
    kinds = Counter(a["kind"] for a in actions)
    pc.log("plan: %d into RAW/<day> (%d new day folders), %d renamed, %d copies and %d leftovers to the holding "
           "folder (%s), %d left alone" % (
               sum(1 for a in actions if a.get("moved")), planner.stats.get("new day folders", 0), kinds["rename"],
               kinds["remove"], kinds["leftover"],
               pc.human(sum(a["size"] for a in actions if a["kind"] in ("remove", "leftover"))), len(planner.review)))
    for project, pairs in sorted(planner.relink.items()):
        pc.log("  Premiere, relink after apply: %s (%d files)" % (os.path.basename(project), len(pairs)))
    st = planner.stats
    if st.get("checked"):
        pc.log("date check: %d clips with a date inside and a dated name: %d agree, %d disagree" % (
            st["checked"], st.get("agree", 0), st.get("disagree", 0)))
    pc.log("report: %s" % os.path.join(vctx.work, "report.html"))
    return 0


def cmd_apply(args, cfg, mcfg):
    ctx = pc.setup(args, cfg)
    vctx = video_ctx(ctx)
    with pc.AsUser(ctx.pw):
        try:
            with pc.Lock(os.path.join(ctx.work, ".lock")):
                return apply_inner(args, ctx, vctx)
        finally:
            pc.write_log(ctx)


def apply_inner(args, ctx, vctx):
    try:
        with open(os.path.join(vctx.work, PLAN_NAME), encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        raise pc.ConfigError("no usable plan: run 'scan' first")
    if plan.get("user") != ctx.pw.pw_name or plan.get("home") != ctx.home:
        raise pc.ConfigError("the plan was made for another user: run 'scan' again")
    vroot = plan["videos"]
    actions = plan["actions"]
    if args.test:
        seen, picked = set(), []
        for a in actions:
            key = (a["kind"], bool(a.get("moved")))
            if key not in seen:
                seen.add(key)
                picked.append(a)
        actions = picked
    journal = pc.Journal(vctx.work)
    holding = os.path.join(vctx.work, "holding", journal.run_id)
    pc.log("videotidy apply%s: %d changes from the scan of %s" % (" --test" if args.test else "", len(actions),
                                                                  plan["created"]))
    done, skipped, moved_paths, touched_dirs = Counter(), Counter(), [], set()
    try:
        for a in actions:
            try:
                result = apply_one(a, ctx, vroot, holding, journal, moved_paths)
            except OSError as err:
                result = "error: %s" % err
            if result == "ok":
                done[a["kind"]] += 1
                touched_dirs.add(os.path.dirname(a["src"]))
                if args.test:
                    pc.log("  test %-6s %s -> %s" % (a["kind"], a["src"], a.get("dst") or "holding folder"))
            else:
                skipped[result] += 1
                pc.log("  skipped %s: %s" % (a["src"], result))
    finally:
        journal.close()
    if journal.count == 0:
        os.remove(journal.path)
    for d in sorted(touched_dirs, key=len, reverse=True):
        while d != vroot and pc.inside(d, vroot) and os.path.isdir(d):    # emptied folders, upwards
            remove_if_empty(d, vroot)
            if os.path.isdir(d):
                break
            d = os.path.dirname(d)
    move_cache_entries(ctx, moved_paths)
    pc.log("done: %s" % (", ".join("%d %s" % (n, k) for k, n in sorted(done.items())) or "nothing changed"))
    if skipped:
        pc.log("skipped: %s" % ", ".join("%d %s" % (n, k) for k, n in sorted(skipped.items())))
    if args.test and journal.count:
        pc.log("test run finished: check these in File Station; 'undo' reverses them")
    return 0


def apply_one(a, ctx, vroot, holding, journal, moved_paths):
    src = a["src"]
    if not pc.unchanged(src, a["size"], a["mtime"]):
        return "already done" if not os.path.lexists(src) else "changed since the scan"
    if not pc.inside(src, vroot):
        return "outside the Videos folder"
    if a["kind"] == "leftover":
        dst = pc.holding_path(holding, ctx, src)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        pc.move(src, dst)
        journal.write(op="move", src=src, dst=dst)
        return "ok"
    if a["kind"] == "remove":
        keeps = [k for k in (a.get("keep"), a.get("keep_final")) if k]
        if not any(os.path.isfile(k) and os.path.getsize(k) == a["size"] for k in keeps):
            return "the copy to keep is gone or has changed"
        pairs = [(src, pc.holding_path(holding, ctx, src))]
        pairs += [(s, pc.holding_path(holding, ctx, s)) for s, _ in a["sidecars"] if os.path.lexists(s)]
        for s, d in pairs:
            os.makedirs(os.path.dirname(d), exist_ok=True)
            pc.move(s, d)
            journal.write(op="move", src=s, dst=d)
        return "ok"
    dst = a["dst"]
    if not pc.inside(dst, vroot):
        return "new place outside the Videos folder"
    if os.path.lexists(dst):
        return "the new name is taken"
    pc.makedirs_logged(os.path.dirname(dst), journal, vroot)
    pc.move(src, dst)
    journal.write(op="move", src=src, dst=dst)
    moved_paths.append((src, dst))
    for s, d in a["sidecars"]:
        if os.path.lexists(s) and not os.path.lexists(d):
            pc.move(s, d)
            journal.write(op="move", src=s, dst=d)
    return "ok"


def remove_if_empty(d, vroot):
    """Remove a folder emptied by apply (only Synology's @eaDir left)."""
    if d == vroot or not pc.inside(d, vroot) or not os.path.isdir(d):
        return
    try:
        rest = os.listdir(d)
        if rest == ["@eaDir"]:
            shutil.rmtree(os.path.join(d, "@eaDir"))
            rest = []
        if not rest:
            os.rmdir(d)
            pc.log("  removed the empty folder %s" % d)
    except OSError:
        pass


def move_cache_entries(ctx, moved):
    """Renamed files keep their cached details (dates, hashes)."""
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
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(blob, f, separators=(",", ":"))
        os.replace(tmp, path)
    except (OSError, ValueError):
        pass


def cmd_undo(args, cfg, mcfg):
    ctx = pc.setup(args, cfg)
    vctx = video_ctx(ctx)
    with pc.AsUser(ctx.pw):
        try:
            with pc.Lock(os.path.join(ctx.work, ".lock")):
                if not os.path.isdir(vctx.work):
                    pc.log("nothing to undo")
                    return 0
                return pc.undo_inner(vctx)
        finally:
            pc.write_log(ctx)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Tidy up raw video in the Videos folder")
    ap.add_argument("command", choices=("scan", "apply", "undo"))
    ap.add_argument("--user", required=True, help="DSM user name, e.g. alice")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (default: photocleanup.conf)")
    ap.add_argument("--test", action="store_true", help="apply: only one change of each kind")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("videotidy %s %s --user %s%s" % (VERSION, args.command, args.user, " --test" if args.test else ""))
    try:
        have = tuple(int(x) for x in re.findall(r"\d+", mc.VERSION)[:2])
        if have < NEEDS_MEDIACHECK:
            raise pc.ConfigError("mediacheck.py %s is too old, %d.%d or later is needed" % (
                (mc.VERSION,) + NEEDS_MEDIACHECK))
        cfg = pc.Config(args.config)
        mcfg = mc.MediaConfig(args.config)
        return {"scan": cmd_scan, "apply": cmd_apply, "undo": cmd_undo}[args.command](args, cfg, mcfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
