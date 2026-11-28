#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
albumtool.py 1.3.3 - names your albums in Synology Photos consistently, keeps
them up to date with their folders, and creates albums that bring several
folders together (collections).

  scan     read-only: AlbumTool/report.html. The first time it also writes
           AlbumTool/names.txt, the proposed album names, for you to edit.
  rename   renames the albums as listed in names.txt.
  sync     adds photos that are new in an album's folder: first the ones
           moved in after the album was made (by the cleanup scripts or by
           hand), later the ones that are new since the last sync. Photos you
           left out stay out. Albums listed in whole_albums get all of their
           folder's photos. When a folder was renamed, its album follows it
           and gets its photos back. Also for albums made from a Shared
           Space folder (e.g. after sharedcheck merged your twin into it).
           Photos that left the folder and came back (Synology Photos took
           them out of the album) are added again, also to an album left
           empty, unless another album shows that folder already: then the
           report asks which one to keep.
  collect  creates the albums of the [collections] settings (all photos of
           their folders), shares them like your other albums, and adds
           photos of new folders with the same title later.
  update   scan, sync and collect in one go (for a scheduled task). It only
           adds what is new since it last looked: an album (or folder, or
           collection) it has no notes about yet, e.g. the first time or
           after the AlbumTool folder was emptied, is only noted that day,
           nothing added or renamed (albums listed in whole_albums still get
           their whole folder). From the next run on, new photos are added.
  undo     reverses the last rename, sync or collect.

  rename, sync and collect take --test: one album only, to check first.

Names: the date of the folder first, then your title ("2023-10 Lake Trip");
albums that bring several folders together get the years ("2015–2025
Lake Cabin"). Renaming keeps the album itself: its photos, cover and
sharing stay.

Nothing in your folders is changed. Everything is done through Synology
Photos (DSM's synowebapi, run as root, no password stored); every change goes
into an undo journal in PhotoCleanup/AlbumTool/.

  albumtool.py scan    --user alice
  albumtool.py rename  --user alice --test
  albumtool.py sync    --user alice
  albumtool.py collect --user alice
  albumtool.py undo    --user alice

Needs albumcheck.py (1.1+) and photocleanup.py (1.6+) in the same folder and
uses their settings file ([albums] and [collections]). Only the Python 3.8
standard library is used. Egbert H. Schroeer. MIT license, see LICENSE.

1.3.0 (27 Oct 2026, an album left empty after its folder was emptied and
filled again; a second album made by hand):
  * Photos come back: a photo that was in the album at the last run, is not
    now, and whose file left the folder and came back since (new number in
    Synology Photos, or put into the folder after the last run) is added
    again. Photos you take out by hand stay out (their file isn't touched).
  * An album left without its folder's photos is filled again the same way,
    unless another album of yours shows that folder: then the report and the
    log say so ("delete one of them?") and nothing is added.
  * Empty albums and folders shown by two albums: one line each in the
    report and the log.
  * A folder whose photos are leaving while the run looks (the album still
    lists photos that are gone from the disk) is left for the next run, so
    photos you took out don't come back as "new".
  * Every batch of photos added goes into the undo journal at once; a new
    collection is shared before the rest of its photos are added.

1.3.1 (27 Oct 2026, an album seen for the first time was not named):
  * The log and the report name each album the scheduled update sees for the
    first time, with the photos it leaves out.
  * An album made since the last run gets the photos that came into its
    folder after it was made (the update used to only note them, and then
    they never came). Albums that were there before and have no notes yet
    (e.g. the AlbumTool folder was emptied) are still only noted.

1.3.2 (27 Oct 2026, a folder merged into another event folder, and its album
followed it as if it were a rename):
  * A photo belongs to the album of the event folder it is in (the folder
    directly in Photos or the Shared Space, with its subfolders). Moved into
    another event folder, it leaves the albums kept up to date with the folder
    it came from, also when the new place has no album, and
    goes into the album of the new event folder, also into a new subfolder.
  * A folder that went into another event folder is no rename: its album
    doesn't follow it. Renamed or moved inside its event folder, and an event
    folder renamed, it does, as before.
  * Left alone: photos you added to an album from other folders, other
    users' photos, conditional albums. The collections lose photos moved out of
    their folders too.
  * To see moves, the tool notes where each photo and video is (by its file,
    so a renamed folder is no move); the first run uses the album notes.
  * Every photo taken out goes into the undo journal; undo puts it back.
  * A photo the album saw in its folder and that isn't in it stays out, also
    when a script rewrote the file. "Seen for the first time" is only said of
    albums without notes, no longer of a known album with a new subfolder.
"""

import argparse
import configparser
import datetime as dt
import glob
import html
import json
import os
import re
import stat
import sys
import time
from collections import Counter, OrderedDict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import albumcheck as ac
except ImportError:
    sys.stderr.write("albumtool.py needs albumcheck.py and photocleanup.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)
pc = ac.pc

VERSION = "1.3.3"
NEEDS_ALBUMCHECK = (1, 1, 2)
WORK_SUB = "AlbumTool"
NAMES = "names.txt"
STATE = "state.json"
PLAN = "plan.json"
KNOWN = "names-known.json"      # albums names.txt has already dealt with
BATCH = 100
RUN_RE = re.compile(r"^journal-(\d{8}-\d{6})(?:-(\d+))?\.jsonl$")
NAME_LINE_RE = re.compile(r"^\[(\d+)\]\s*(.*?)\s*=>\s*(.*?)\s*$")
ALBUM_ID_RE = re.compile(r"^\[?\s*(\d+)\s*\]?$")        # album: [16] in [collections]
NEAR_KM = 2.0            # near: photos taken within this distance of the collection's place
STAY_GAP_H = 24          # photos taken there less than this many hours apart belong to one stay
STAY_PAD_H = 2           # photos without GPS count as taken there during a stay (plus this margin)
SUGGEST_MIN = 5          # other folders with at least this many photos taken there are suggested
RENAMED_SHARE = 0.8      # a folder holding this share of a vanished folder's photos is that folder, renamed
GEO_DATE_SOURCES = ("exif", "exifmod", "meta", "name")
YEARS = "{years}"
LEFT = "left"            # in the notes of a photo's numbers: it left the album, its old number is unknown
BACK_WHY = "back in the folder after it left (Synology Photos had taken it out of the album)"

TOOL_DEFAULTS = {"share_role": "view", "sync_skip": "", "whole_albums": ""}

MONTH_WORD = (r"(?:jan(?:uary|uar)?|feb(?:ruary|ruar)?|m(?:arch|ärz|aerz)|apr(?:il)?|may|mai|june?|juni|july?|"
              r"juli|aug(?:ust)?|sep(?:t(?:ember)?)?|o[ck]t(?:ober)?|nov(?:ember)?|de[cz](?:ember)?)")
DATE_BITS = [
    re.compile(r"(?<!\d)\d{1,2}[/.]\d{1,2}[/.](?:18|19|20)\d{2}(?!\d)"),            # 14.02.2025
    re.compile(r"(?<!\d)\d{1,2}/(?:18|19|20)\d{2}(?!\d)"),                          # 09/2026
    re.compile(r"(?<!of )\b" + MONTH_WORD + r"\b\.?(?:\s+\d{1,2}(?:st|nd|rd|th)?\b,?)?", re.I),  # July 24th,
    re.compile(r"(?<!\d)(?:18|19|20)\d{2}(?:\s*[-–]\s*(?:18|19|20)\d{2})?(?!\d)"),  # 2023, 2015-2023
]
FOLDER_DATE_RE = re.compile(r"^((?:18|19|20)\d{2})(?:-(\d{2}))?(?:-(\d{2}))?(?:\s*[-–]\s*((?:18|19|20)\d{2}))?"
                            r"(?=[\s_\-–:]|$)")


# --------------------------------------------------------------------------
# Settings

class ToolConfig(object):
    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        cp.optionxform = str
        cp.read_dict({"albums": TOOL_DEFAULTS})
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    cp.read_file(f)
            except configparser.Error as e:
                raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
        a = cp["albums"]
        self.share_role = a["share_role"].strip().lower()
        if self.share_role not in ("view", "download"):
            raise pc.ConfigError("[albums] share_role must be view or download")
        self.sync_skip = {ac.norm_name(x) for x in pc.split_list(a["sync_skip"])}
        self.whole_albums = pc.split_list(a["whole_albums"])
        self.collections = OrderedDict()
        if cp.has_section("collections"):
            for key, value in cp.items("collections"):
                if key in cp.defaults() or not key.strip() or not value.strip():
                    continue
                self.collections[key.strip()] = parse_spec(value)


def parse_spec(value):
    """'Lake Cabin; +2019-05 Roadtrip; -2018-12 Christmas …' ->
    {'titles': [...], 'plus': [...], 'minus': [...]}"""
    spec = {"titles": [], "plus": [], "minus": [], "album": "", "near": [], "place": None, "radius": NEAR_KM,
            "bad": [], "text": value.strip()}
    for part in value.split(";"):
        part = part.strip()
        if not part:
            continue
        low = part.lower()
        if low.startswith("album:"):
            spec["album"] = part[len("album:"):].strip()      # use this existing album as the collection
        elif low.startswith("near:"):
            spec["near"].append(part[len("near:"):].strip())  # only the photos of this folder taken at the place
        elif low.startswith("place:"):
            try:
                lat, lon = [float(x) for x in part[len("place:"):].split(",")]
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    raise ValueError
                spec["place"] = (lat, lon)
            except ValueError:
                spec["bad"].append("place: needs 'latitude, longitude', e.g. place: 47.123, -120.456")
        elif low.startswith("radius:"):
            try:
                spec["radius"] = max(0.1, float(part[len("radius:"):].lower().replace("km", "").strip()))
            except ValueError:
                spec["bad"].append("radius: needs kilometres, e.g. radius: 2")
        elif part.startswith("+"):
            spec["plus"].append(part[1:].strip())
        elif part.startswith("-"):
            spec["minus"].append(part[1:].strip())
        else:
            words = tuple(ac.title_words("2000 " + part))   # a leading date makes strip_date leave the title alone
            if words:
                spec["titles"].append((part, words))
    return spec


def album_matches(al, text):
    """Is this album meant by a settings entry: its number ([16]) or its name?"""
    m = ALBUM_ID_RE.match(text.strip())
    if m:
        return str(al.id) == m.group(1)
    return ac.norm_name(text) == ac.norm_name(al.name)


# --------------------------------------------------------------------------
# Names

def folder_date(name):
    """'2025-2-14 Valentine …' -> '2025-02-14'; '2015-2023 Garden' -> '2015–2023'; '' if none."""
    m = FOLDER_DATE_RE.match(ac.tidy_folder_name(name))
    if not m:
        return ""
    if m.group(4):
        return "%s–%s" % (m.group(1), m.group(4))
    return "-".join(x for x in m.groups()[:3] if x)


def clean_title(text):
    for rx in DATE_BITS:
        text = rx.sub(" ", text)
    text = re.sub(r"\(\s*\)", " ", text)
    text = re.sub(r"\s+[-–]\s+", " – ", " " + text + " ")
    text = re.sub(r"\s+,", ",", text)
    text = " ".join(text.split())
    return text.strip(" -–_,&:").strip()


def photo_days(al, folder):
    """The days (camera time) of the album's photos in this folder and its subfolders."""
    out = []
    for it in al.items:
        if it.path and pc.inside(it.path, folder) and isinstance(getattr(it, "time", None), (int, float)) \
                and it.time > 0:
            try:
                out.append(dt.datetime.utcfromtimestamp(it.time).date())
            except (ValueError, OverflowError, OSError):
                pass
    return out


def day_or_month(date, days):
    """'2025-04-19' stays only if the photos are from that day (or the night after);
    a trip over several days gets the month: '2025-04'. Returns (date, note)."""
    if len(date) != 10 or not days:
        return date, ""
    try:
        d0 = dt.date(int(date[:4]), int(date[5:7]), int(date[8:10]))
    except ValueError:
        return date, ""
    on_day = sum(1 for d in days if 0 <= (d - d0).days <= 1)
    if on_day >= 0.9 * len(days):
        return date, ""
    lo, hi = min(days), max(days)
    when = lo.isoformat() if lo == hi else "%s to %s, %d days" % (lo.isoformat(), hi.isoformat(), (hi - lo).days + 1)
    return date[:7], "the folder is dated %s, but its photos are from %s: month only" % (date, when)


def propose_name(al, an, notes=None):
    """The proposed name for an album, or '' to leave it as it is."""
    if ac.LEAD_DATE_RE.match(al.name):
        return " ".join(al.name.split())
    if al.kind == "folder" and al.main_event and al.main_event != an.ctx.photos \
            and pc.inside(al.main_event, an.ctx.photos):          # never for Shared Space folders
        date = folder_date(os.path.basename(al.main_event))
        if not date:
            return ""
        date, note = day_or_month(date, photo_days(al, al.main_event))
        if note and notes is not None:
            notes.append(note)
        title = clean_title(al.name) or ac.strip_date(ac.tidy_folder_name(os.path.basename(al.main_event)))
        return "%s %s" % (date, title)
    if al.kind == "collection" and al.events:
        years = sorted({y for y in (ac.lead_year(os.path.basename(ev)) for ev in al.events) if y})
        if years:
            span = str(years[0]) if years[0] == years[-1] else "%d–%d" % (years[0], years[-1])
            return "%s %s" % (span, clean_title(al.name))
    return ""


def read_names(path):
    """[(album id, old name, new name)] from names.txt."""
    out = []
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise pc.ConfigError("%s is not UTF-8 text: save it as plain text (UTF-8) and run again" % path)
    for line in lines:
        m = NAME_LINE_RE.match(line)
        if m and not line.lstrip().startswith("#"):
            out.append((int(m.group(1)), m.group(2), " ".join(m.group(3).split())))
    return out


def load_known(work):
    """Album ids names.txt has already dealt with, or None (before 1.0.5)."""
    try:
        with open(os.path.join(work, KNOWN), encoding="utf-8") as f:
            return {int(x) for x in json.load(f)}
    except (OSError, ValueError, TypeError):
        return None


def save_known(work, ids):
    tmp = os.path.join(work, KNOWN + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sorted(ids), f)
    os.replace(tmp, os.path.join(work, KNOWN))


def write_names(path, albums, an, existing, skip=(), work=None):
    """Write names.txt the first time; later only add albums that are new.
    An album whose line you deleted stays out (names-known.json remembers it).
    Collections get their names from the settings: skip."""
    if existing is None:
        known = set()               # no names.txt (yet, or deleted to start over): propose for all
    else:
        known = load_known(work) if work else None
        if known is None:           # names.txt from before 1.0.5: every album there is now counts as dealt with
            known = {al.id for al in albums}
    have = {aid for aid, _, _ in (existing or [])} | set(skip) | known
    new = []
    for al in sorted(albums, key=lambda a: a.name.lower()):
        if al.id in have or al.conditional:
            continue
        why = []
        p = propose_name(al, an, why)
        if p and p != al.name:
            new.append((al, p, why))
        if p:
            known.add(al.id)        # proposed, or its name is fine already; '' = can't tell yet, try again later
    known |= {aid for aid, _, _ in (existing or [])}
    if work:
        save_known(work, known)
    if existing is not None and not new:
        return 0
    lines = []
    if existing is None:
        lines += ["# One line per album:  [number] name now => new name",
                  "# - Only the text after => is used. Change it if you like; keep the date at the start.",
                  "# - Delete a line to keep that album's name as it is.",
                  "# - Lines starting with # are notes; they are ignored.",
                  "# - \"LONG\" marks a new name over %d characters: it may be cut off on the phone." % ac.LONG_NAME,
                  "#   Optional: write a shorter name after =>.",
                  "# When done: save, then run the Album Tool task with 'rename --user <you> --test'.", ""]
    else:
        lines += ["", "# added %s" % dt.date.today().isoformat()]
    for al, p, why in new:
        for w in why:
            lines.append("# %s" % w)
        if len(p) > ac.LONG_NAME:
            lines.append("# LONG (%d characters): may be cut off on the phone; optional: shorten after =>" % len(p))
        lines.append("[%s] %s => %s" % (al.id, al.name, p))
    mode = "w" if existing is None else "a"
    with open(path, mode, encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return len(new)


# --------------------------------------------------------------------------
# Synology Photos: reading folders and items, changing albums (root only)

class Api(object):
    def __init__(self, cfg, user):
        self.api = pc.PhotosApi(cfg.synowebapi, user)
        self.user = user
        self.folders = {}           # id -> {"name", "parent"}
        self.children_of = {}
        self.items_of = {}

    def call(self, api, method, version, **params):
        return self.api.call(api, method, version, **params)

    def pages(self, api, method, limit, versions, **params):
        err = None
        for v in versions:
            try:
                return self.api.pages(api, method, v, limit, **params)
            except pc.ApiError as e:
                err = e
        raise err

    def folder(self, fid):
        if fid not in self.folders:
            data = self.call("SYNO.Foto.Browse.Folder", "get", 1, id=fid)
            f = data.get("folder") or {}
            self.folders[fid] = {"name": f.get("name") or "/", "parent": f.get("parent")}
        return self.folders[fid]

    def root_from(self, fid):
        """The id of the Photos root, walking up from a known folder."""
        for _ in range(50):
            f = self.folder(fid)
            if f["name"] in ("/", "") or f["parent"] in (None, 0, fid):
                return fid
            fid = f["parent"]
        return fid

    def children(self, fid):
        if fid not in self.children_of:
            out = []
            for f in self.pages("SYNO.Foto.Browse.Folder", "list", 1000, (1, 2), id=fid):
                if f.get("id") is not None:
                    self.folders[f["id"]] = {"name": f.get("name") or "", "parent": fid}
                    out.append(f["id"])
            self.children_of[fid] = out
        return self.children_of[fid]

    def folder_items(self, fid, team=False):
        """{lower file name: item id} of one folder (not its subfolders); team = in the Shared Space."""
        key = ("t" if team else "p", fid)
        if key not in self.items_of:
            out = {}
            name = "SYNO.FotoTeam.Browse.Item" if team else "SYNO.Foto.Browse.Item"
            for it in self.pages(name, "list", 500, (1,), folder_id=fid):
                if it.get("filename") and it.get("id") is not None:
                    out[str(it["filename"]).lower()] = it["id"]
            self.items_of[key] = out
        return self.items_of[key]

    def album_item_ids(self, aid):
        return {it.get("id") for it in self.pages("SYNO.Foto.Browse.Item", "list", 500, (1,), album_id=aid)}

    def album_names(self):
        out = {}
        for v in (2, 1):
            try:
                for a in self.api.pages("SYNO.Foto.Browse.Album", "list", v, 100):
                    out[a.get("id")] = str(a.get("name") or "")
                return out
            except pc.ApiError as e:
                err = e
        raise err

    # ---- changes

    def rename(self, aid, name):
        self.call("SYNO.Foto.Browse.Album", "set_name", 1, id=aid, name=name)

    def add(self, aid, ids, journal=None, folder=""):
        """Adds in batches; each batch goes into the undo journal as soon as it is in (1.3.0)."""
        for i in range(0, len(ids), BATCH):
            part = ids[i:i + BATCH]
            self.call("SYNO.Foto.Browse.NormalAlbum", "add_item", 1, id=aid, item=part)
            if journal is not None:
                journal.write(op="add", id=aid, items=part, folder=folder)

    def remove(self, aid, ids, journal=None, to=""):
        """Takes photos out in batches (the call Sanity Fix uses); with a journal, each batch is noted at once
        so undo can put it back (1.3.2)."""
        for i in range(0, len(ids), BATCH):
            part = ids[i:i + BATCH]
            self.call("SYNO.Foto.Browse.NormalAlbum", "delete_item", 1, id=aid, item=part)
            if journal is not None:
                journal.write(op="out", id=aid, items=part, to=to)

    def create(self, name, ids, rest=True):
        """A new album with the photos. rest=False: only the first batch, the caller adds the rest (and
        journals it); Album Pairs and Sanity Fix use the default."""
        data = self.call("SYNO.Foto.Browse.NormalAlbum", "create", 1, name=name, item=ids[:BATCH])
        aid = (data.get("album") or {}).get("id")
        if aid is None:
            raise pc.ApiError("creating album %r gave no album id" % name)
        if rest and ids[BATCH:]:
            self.add(aid, ids[BATCH:])
        return aid

    def delete_album(self, aid):
        self.call("SYNO.Foto.Browse.Album", "delete", 1, id=[aid])

    def member_id(self, user):
        data = self.call("SYNO.Foto.Sharing.Misc", "list_user_group", 1, team_space_sharable_list=False)
        for m in data.get("list") or []:
            if str(m.get("type")) == "user" and str(m.get("name", "")).lower() == user.lower():
                return m.get("id")
        return None

    def share(self, aid, member, role):
        data = self.call("SYNO.Foto.Sharing.Passphrase", "set_shared", 1, policy="album", album_id=aid, enabled=True)
        passphrase = data.get("passphrase")
        if not passphrase:
            raise pc.ApiError("sharing album %s gave no share code" % aid)
        self.call("SYNO.Foto.Sharing.Passphrase", "update", 1, passphrase=passphrase, expiration=0,
                  permission=[{"role": role, "action": "update", "member": {"type": "user", "id": member}}])

    def shared_with_ids(self, cfg, other):
        api = pc.PhotosApi(cfg.synowebapi, other)
        return {s.get("id") for s in api.pages("SYNO.Foto.Sharing.Misc", "list_shared_with_me_album", 1, 100)}


# --------------------------------------------------------------------------
# State (what sync saw last time) and the undo journal

def load_state(work):
    try:
        with open(os.path.join(work, STATE), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    # album id -> {"folders": {folder: [lower names seen]}, "in_album": {folder: [photos in the album]}}
    st.setdefault("albums", {})
    st.setdefault("collections", {})     # collection key -> album id
    return st


def last_run(state):
    """When sync last ran (not --test), or the latest time in the notes of an album (notes before 1.3.1)."""
    if state.get("last_run"):
        return state["last_run"]
    times = [e.get("time") for e in state["albums"].values() if isinstance(e, dict)]
    return max([t for t in times if isinstance(t, (int, float))] or [None]) if times else None


def made_after(created, when):
    """Was the album made after this time? (False if either is unknown.)"""
    try:
        return bool(when) and float(created) > float(when)
    except (TypeError, ValueError):
        return False


def save_state(work, st):
    tmp = os.path.join(work, STATE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(work, STATE))


class Journal(object):
    """Opened with the user's rights, written to while the changes are made as root."""

    def __init__(self, work):
        base = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        for k in range(1, 100):
            self.run_id = base if k == 1 else "%s-%d" % (base, k)
            self.path = os.path.join(work, "journal-%s.jsonl" % self.run_id)
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
                break
            except FileExistsError:
                continue
        else:
            raise pc.ConfigError("can't create an undo journal in %s" % work)
        self.f = os.fdopen(fd, "w", encoding="utf-8")
        self.count = 0

    def write(self, **op):
        self.f.write(json.dumps(op, ensure_ascii=False) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())
        self.count += 1

    def close(self):
        self.f.close()


def journals(work):
    out = []
    for p in glob.glob(os.path.join(work, "journal-*.jsonl")):
        m = RUN_RE.match(os.path.basename(p))
        if m:
            out.append(((m.group(1), int(m.group(2) or 1)), p))
    return [p for _, p in sorted(out)]


# --------------------------------------------------------------------------
# Planning (scan)

class Geo(object):
    """Date and GPS of photos, from photocleanup's cache (PhotoCleanup/cache.json);
    files not in it, or changed since, are read. The cache is only read, never written."""

    def __init__(self, work):
        self.cache = pc.Cache(os.path.join(work, "cache.json"))

    def rec(self, path):
        try:
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode):
                return None
            return self.cache.lookup(path, st)
        except OSError:
            return None


def rec_time(rec):
    if not rec or rec.get("ds") not in GEO_DATE_SOURCES or not rec.get("d"):
        return None
    try:
        return dt.datetime.strptime(rec["d"][:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def find_place(points):
    """(lat, lon) of the spot where most of these points were taken: the densest
    cell of about 500 m (with its neighbours), then the median of the points
    within 1 km of it. None without points."""
    if not points:
        return None
    step = 0.005
    cells = Counter((int(round(la / step)), int(round(lo / step))) for la, lo in points)

    def score(c):
        return sum(cells.get((c[0] + i, c[1] + j), 0) for i in (-1, 0, 1) for j in (-1, 0, 1))

    best = max(sorted(cells), key=lambda c: (score(c), cells[c]))
    clat, clon = best[0] * step, best[1] * step
    close = [p for p in points if pc.distance_km(p[0], p[1], clat, clon) <= 1.0] or points
    lats, lons = sorted(p[0] for p in close), sorted(p[1] for p in close)
    return round(lats[len(lats) // 2], 5), round(lons[len(lons) // 2], 5)


def taken_at(geo, folder_names, place, radius):
    """The photos of these folders taken at place: with GPS within radius km, or
    without GPS but taken during a stay there (between the first and last photo
    with GPS there, less than STAY_GAP_H hours apart). Returns ({folder: [lower
    names]}, info)."""
    recs = []
    for folder, names in folder_names.items():
        for low, real in names.items():
            r = geo.rec(os.path.join(folder, real))
            if r is None:
                continue
            here = None
            if "lat" in r and "lon" in r:
                here = pc.distance_km(place[0], place[1], r["lat"], r["lon"]) <= radius
            recs.append((folder, low, rec_time(r), here))
    stays = []
    for t in sorted(t for _, _, t, here in recs if here and t):
        if stays and (t - stays[-1][1]).total_seconds() <= STAY_GAP_H * 3600:
            stays[-1][1] = t
        else:
            stays.append([t, t])
    pad = dt.timedelta(hours=STAY_PAD_H)
    chosen, times = OrderedDict(), []
    info = {"total": len(recs), "gps": 0, "during": 0, "first": "", "last": ""}
    for folder, low, t, here in recs:
        if here:
            info["gps"] += 1
        elif here is None and t and any(a - pad <= t <= b + pad for a, b in stays):
            info["during"] += 1
        else:
            continue
        chosen.setdefault(folder, []).append(low)
        if t:
            times.append(t)
    if times:
        info["first"], info["last"] = min(times).date().isoformat(), max(times).date().isoformat()
    for folder in chosen:
        chosen[folder].sort()
    return chosen, info


class Planner(object):
    def __init__(self, ctx, cfg, acfg, tcfg, an, albums, state):
        self.ctx, self.cfg, self.acfg, self.tcfg, self.an = ctx, cfg, acfg, tcfg, an
        self.albums = albums
        self.by_id = {al.id: al for al in albums}
        self.state = state
        self.sync = []            # {"album", "name", "folder", "fid", "add": [(name, why)], "seen": [...]}
        self.left_out = []        # (album, why)
        self.collections = []     # {"key", "name", "album", "events", "files": {folder: [names]}, ...}
        self.renamed = []         # (album, old folder, new folder)
        self.forget = []          # (album id, folder): gone, no renamed folder found
        self.gone = []            # (album id, name, [folders]): synced before, no longer in Synology Photos
        self.whole_missing = []   # whole_albums entries that match no album
        self.showing = {}         # folder -> [(album id, name)]: albums that show it whole (not collections)
        self.empty = []           # albums without a photo: (album, its folders from the notes)
        self.doubles = []         # (folder, [album names]): one folder, two albums
        self.held = []            # (sync entry, [names]): back in the folder, but another album shows it
        self.noted = []           # (album name, folder, photos, added?, album has notes?): seen for the first time
        self.outs = []            # {"album", "name", "items", "files", "to"}: moved into another event folder
        self.moved_in = []        # (album name, from, photos): added because they moved into its event folder
        self.not_followed = []    # (album, old folder, new folder): went into another event folder
        self.arrived = {}         # path -> event folder it came from ("" = new) since the last run
        self.where = None         # the snapshot to note: {"events": [...], "files": {device:inode: index}}
        self.follows = {}         # album id -> {old folder: new folder} followed this run
        self._album_of = {}
        self._geo = None

    def geo(self):
        if self._geo is None:
            self._geo = Geo(self.ctx.work)
        return self._geo

    def top_folders(self):
        return [ev for ev in self.an.events if pc.inside(ev, self.ctx.photos) and ev != self.ctx.photos]

    def plan_place(self, c, spec, events, files):
        """near: the photos of other folders taken at the collection's place."""
        if spec["bad"]:
            c["error"] = c["missing"] = "; ".join(spec["bad"])
            return
        geo = self.geo()
        place, src = spec["place"], "settings"
        points = []
        for folder, names in files.items():
            real = self.an.inv.files.get(folder) or {}
            for low in names:
                r = geo.rec(os.path.join(folder, real.get(low, low)))
                if r and "lat" in r and "lon" in r:
                    points.append((r["lat"], r["lon"]))
        if place is None:
            place, src = find_place(points), "photos"
        if place is None:
            c["error"] = c["missing"] = ("near: no place known: the collection's folders have no photos with "
                                         "GPS; add place: latitude, longitude")
            return
        radius = spec["radius"]
        inside = sum(1 for la, lo in points if pc.distance_km(place[0], place[1], la, lo) <= radius)
        c["place"] = {"lat": place[0], "lon": place[1], "from": src, "radius": radius,
                      "gps": len(points), "inside": inside}
        by_name = {ac.norm_name(os.path.basename(ev)): ev for ev in self.top_folders()}
        taken = set(events)
        for name in spec["near"]:
            ev = by_name.get(ac.norm_name(name))
            if ev is None or ev in taken:
                continue
            folder_names = OrderedDict((f, self.an.inv.files[f]) for f in sorted(self.an.inv.files)
                                       if pc.inside(f, ev))
            chosen, info = taken_at(geo, folder_names, place, radius)
            info["folder"] = ev
            c["near"].append(info)
            if chosen:
                files.update(chosen)
                events.append(ev)
                taken.add(ev)
        # other folders with photos taken there (from photocleanup's last scan): suggestions
        minus = {ac.norm_name(x) for x in spec["minus"]}
        counts = Counter()
        tops = set(self.top_folders())
        for path, r in geo.cache.old.items():
            if "lat" not in r or not pc.inside(path, self.ctx.photos):
                continue
            rel = os.path.relpath(path, self.ctx.photos).split("/")
            if len(rel) < 2:
                continue
            top = os.path.join(self.ctx.photos, rel[0])
            if top in taken or top not in tops or ac.norm_name(rel[0]) in minus:
                continue
            if pc.distance_km(place[0], place[1], r["lat"], r["lon"]) <= radius:
                counts[top] += 1
        c["suggest"] = [(ev, n) for ev, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))
                        if n >= SUGGEST_MIN][:10]

    def renamed_folder(self, old, names):
        """The folder that holds most of the photos a vanished folder held (it was
        renamed or moved, e.g. merged into its Shared Space twin), or None. Your own
        folders in Photos and the Shared Space count, not MobileBackup."""
        names = set(names or [])
        if not names:
            return None
        best, tie = None, False
        for folder, files in self.an.inv.files.items():
            if folder == old or self.an.inv.area(folder) not in ("photos", "shared"):
                continue
            n = len(names & set(files))
            if n < max(1, RENAMED_SHARE * len(names)):
                continue
            if best is None or n > best[0]:
                best, tie = (n, folder), False
            elif n == best[0]:
                tie = True
        return None if best is None or tie else best[1]

    # ---- 1.3.2: photos belong to the album of their event folder

    def event(self, folder):
        """The event folder (directly in Photos or the Shared Space) of a folder; None for MobileBackup, the sort
        folders and anything outside."""
        if not folder or self.an.inv.area(folder) not in ("photos", "shared"):
            return None
        ev = self.an.inv.event_of(folder)
        return None if ev in (None, self.ctx.photos, self.an.inv.shared_root) else ev

    def find_arrivals(self, coll_ids):
        """Which photos came into their event folder since the last run, and from where: by the snapshot of the
        last run (each file by device and inode, so a renamed folder moves nothing), and by the albums' notes
        (a photo noted in one event folder, now in another; for the first run of 1.3.2)."""
        events, files = [], {}
        index = {}
        for d, names in self.an.inv.files.items():
            ev = self.event(d) or ""
            if ev not in index:
                index[ev] = len(events)
                events.append(ev)
            for name in names.values():
                p = os.path.join(d, name)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                k = "%d:%d" % (st.st_dev, st.st_ino)
                files[k] = index[ev]
                if ev:
                    old = self.state.get("where")
                    if old:
                        i = (old.get("files") or {}).get(k)
                        was = old["events"][i] if i is not None and i < len(old.get("events") or []) else None
                        if was is None:
                            self.arrived[p] = ""            # new
                        elif was != ev:
                            self.arrived[p] = was           # moved in from another event folder (or MobileBackup)
        self.where = {"events": events, "files": files}
        # an event folder renamed (or moved as a whole to the top): its photos didn't move anywhere
        total, came = Counter(), Counter()
        for d, names in self.an.inv.files.items():
            ev = self.event(d)
            if ev:
                total[ev] += len(names)
        for p, was in self.arrived.items():
            came[(self.event(os.path.dirname(p)), was)] += 1
        for (ev, was), n in came.items():
            if was and not total.get(was) and n >= RENAMED_SHARE * total[ev] and \
                    sum(k for (e, _), k in came.items() if e == ev) == total[ev]:
                for p in [p for p, w in self.arrived.items() if w == was and self.event(os.path.dirname(p)) == ev]:
                    del self.arrived[p]
        # the albums' notes: the numbers of their photos per folder at the last run
        noted = {}
        for entry in self.state["albums"].values():
            for d, stems in ((entry or {}).get("ids") or {}).items():
                if isinstance(stems, dict):
                    for nums in stems.values():
                        for i in nums:
                            noted.setdefault(i, d)
                elif isinstance(stems, str):      # a collection: {folder/name: number}
                    noted.setdefault(stems, d.rpartition("/")[0])
        for al in self.an.normal:
            for it in al.items:
                if not it.path or it.path in self.arrived:
                    continue
                d = noted.get(str(it.id))
                ev = self.event(os.path.dirname(it.path))
                if d and ev and self.event(d) != ev and os.path.isdir(os.path.dirname(it.path)):
                    self.arrived[it.path] = self.event(d) or ""
        # the albums the tool keeps up to date (with notes), with their photos per event folder
        self.kept = {}
        for al in self.an.normal:
            if str(al.id) in coll_ids or al.status in ("error", "others") or str(al.id) not in self.state["albums"] \
                    or ac.norm_name(al.name) in self.tcfg.sync_skip:
                continue
            per = {}
            for it in al.items:
                if it.path:
                    ev = self.event(os.path.dirname(it.path))
                    if ev:
                        per.setdefault(ev, set()).add((os.path.dirname(it.path), ac.stem(it.filename)))
            self.kept[al.id] = per

    def moving(self):
        """Is a folder moving right now (photos still listed in an album, gone from the disk)?"""
        return any("still moving?" in why for _, why in self.left_out) or \
            any(c.get("unsettled") for c in self.collections)

    def album_of(self, ev):
        """The albums kept up to date that are the album of this event folder: they hold at least whole_folder
        (80 %) of the photos that were in it before this run. An event folder made only of photos moved in has
        none (they leave their old album, you said); a renamed one keeps its photos (find_arrivals)."""
        if ev not in self._album_of:
            base = set()
            for d, names in self.an.inv.files.items():
                if d == ev or pc.inside(d, ev):
                    for low, name in names.items():
                        if os.path.join(d, name) not in self.arrived:
                            base.add((d, ac.stem(low)))
            self._album_of[ev] = {aid for aid, per in self.kept.items()
                                  if base and len(per.get(ev, set()) & base) >= self.acfg.whole * len(base)}
        return self._album_of[ev]

    def may_follow(self, al, old, new, names):
        """A noted folder that is gone and whose photos are in new now: renamed (the album follows) or gone into
        another event folder (it doesn't)."""
        eo, en = self.event(old), self.event(new)
        if eo == en or al.id in self.album_of(en):
            return True
        # an event folder renamed: the folder holding its photos is an event folder of its own, made of them
        files = set(self.an.inv.files.get(new, {}))
        return old == eo and new == en and bool(files) and \
            len(files & set(names or [])) >= RENAMED_SHARE * len(files)

    def plan_outs(self, al, entry):
        """Photos the album holds because of a folder it is kept up to date with, moved into another event
        folder whose album it isn't: they leave it."""
        noted = {}
        for d, stems in (entry.get("ids") or {}).items():
            if isinstance(stems, dict):
                for nums in stems.values():
                    for i in nums:
                        noted[i] = d
        follows = self.follows.get(al.id, {})
        groups = OrderedDict()
        for it in al.items:
            if not it.path or it.id is None:
                continue
            d = noted.get(str(it.id))
            here = os.path.dirname(it.path)
            y = self.event(here)
            if not d or not y or self.an.inv.area(it.path) not in ("photos", "shared"):
                continue
            if self.event(d) == y or (d in follows and self.event(follows[d]) == y) or al.id in self.album_of(y):
                continue
            g = groups.setdefault(y, {"album": al.id, "name": al.name, "items": [], "files": [], "to": y})
            g["items"].append(it.id)
            g["files"].append(it.filename)
        self.outs.extend(groups.values())

    def plan_joins(self, by_key, uses):
        """Photos that came into an event folder since the last run go into the album of that event folder
        (also from a new subfolder)."""
        per = OrderedDict()
        for p, was in sorted(self.arrived.items()):
            y = self.event(os.path.dirname(p))
            if y:
                for aid in sorted(self.album_of(y)):
                    per.setdefault((aid, os.path.dirname(p)), []).append((p, was))
        count = Counter()
        for (aid, d), lst in per.items():
            al = self.by_id.get(aid)
            if al is None or self.an.inv.area(d) not in ("photos", "shared"):
                continue
            here = [it for it in al.items if it.path and os.path.dirname(it.path) == d]
            in_album = {ac.stem(it.filename) for it in here}
            # a file the album saw in this folder last time is not new, even with a new inode (a script that
            # rewrites it): if it isn't in the album, it was taken out on purpose
            seen = set((((self.state["albums"].get(str(aid)) or {}).get("folders") or {}).get(d)) or [])
            add = []
            for p, was in lst:
                if ac.stem(os.path.basename(p)) in in_album or os.path.basename(p).lower() in seen:
                    continue
                add.append((os.path.basename(p), "moved in from %s" % self.an.rel(was) if was else
                            "new in %s" % self.an.rel(self.event(d))))
                count[(al.name, self.an.rel(was) if was else "")] += 1
            if not add:
                continue
            s = by_key.get((aid, d))
            if s is False:
                continue          # the folder is moving right now: next run
            if s is None:
                entry = self.state["albums"].get(str(aid)) or {}
                fid, space = uses.get(d, (None, "personal"))
                if fid is None and self.an.inv.area(d) == "shared":
                    self.left_out.append((al, "%d photos came into the Shared Space folder %s: add them by hand"
                                          % (len(add), self.an.rel(d))))
                    continue
                s = {"album": aid, "name": al.name, "folder": d, "fid": fid, "team": space == "shared", "add": [],
                     "join": True, "seen": sorted(self.an.inv.files.get(d, {})), "in_album": sorted(in_album),
                     "now_ids": album_ids(here), "rec_ids": (entry.get("ids") or {}).get(d) or {}}
                by_key[(aid, d)] = s
                self.sync.append(s)
            s.setdefault("join_add", []).extend(add)
        for (name, src), n in count.items():
            self.moved_in.append((name, src, n))

    def plan_sync(self):
        an = self.an
        coll_ids = {str((v or {}).get("id")) for v in self.state["collections"].values()} | \
            {str(c["album"]) for c in self.collections}
        self.find_showing(coll_ids)
        self.find_arrivals(coll_ids)
        by_key = {}               # (album id, folder) -> its sync entry, or False: moving right now
        for x in self.tcfg.whole_albums:
            if not any(album_matches(al, x) for al in an.normal):
                self.whole_missing.append(x)
        live = {str(al.id) for al in self.albums}
        for key, entry in sorted(self.state["albums"].items()):
            if key not in live and key not in coll_ids:
                self.gone.append((key, (entry or {}).get("name", ""), sorted((entry or {}).get("folders") or {})))
        for al in an.normal:
            if al.status in ("error", "others"):
                continue
            if str(al.id) in coll_ids:
                continue          # collections are kept up to date by collect
            if ac.norm_name(al.name) in self.tcfg.sync_skip:
                self.left_out.append((al, "sync_skip in the settings"))
                continue
            seen = (self.state["albums"].get(str(al.id)) or {}).get("folders") or {}
            was_in = (self.state["albums"].get(str(al.id)) or {}).get("in_album") or {}
            # once synced, an album stays synced (even if you take photos out of it later)
            whole = [u for u in al.uses if u.whole or u.folder in seen]
            main = None
            forced = any(album_matches(al, x) for x in self.tcfg.whole_albums)
            if forced:
                # whole_albums: the folder most of its photos are in (uses are sorted by photo count)
                main = next((u for u in al.uses if u.area in ("photos", "shared")), None)
                if main is None:
                    self.left_out.append((al, "whole_albums: none of its photos is in one of your folders"))
                elif main not in whole:
                    whole.append(main)
            if not whole and al.uses and not seen:
                self.left_out.append((al, "a selection of its folder: new photos are yours to choose (or list it "
                                          "in whole_albums)"))
                continue
            entry = self.state["albums"].get(str(al.id)) or {}
            planned = {}
            for u in whole:
                if u.area not in ("photos", "shared") or u.fid is None:
                    self.left_out.append((al, "photos in %s: not synced" % an.rel(u.folder)))
                    continue
                files = an.inv.files.get(u.folder, {})
                here = [it for it in al.items if it.path and os.path.dirname(it.path) == u.folder]
                in_album = {ac.stem(it.filename) for it in here}
                gone = sum(1 for it in here if not an.inv.exists(it.path))
                if u.folder in seen and here and gone * 2 >= len(here):
                    # its photos are leaving the folder right now (Synology Photos still lists them): the
                    # notes stay as they are, so a photo you took out doesn't come back as "new" later
                    self.left_out.append((al, "%d of its photos are no longer in %s (still moving?): looked at "
                                              "again next run" % (gone, an.rel(u.folder))))
                    planned[u.folder] = None
                    by_key[(al.id, u.folder)] = False
                    continue
                add, maybe, later = [], [], []
                if u.folder in seen:
                    add, maybe, later = self.followup(entry, u.folder, files, in_album, False)
                else:
                    for name, mv in u.miss_added:
                        add.append((name, mv.text(an.rel)))
                    if u is main:
                        for name in u.miss_other:
                            add.append((name, "in the folder, not in the album yet (whole_albums)"))
                before = set(seen.get(u.folder) or [])
                s = {"album": al.id, "name": al.name, "folder": u.folder, "fid": u.fid, "team": u.area == "shared",
                     "forced": u is main, "add": add, "maybe": maybe,
                     # photos still listed in the album but gone from the disk stay noted (see above)
                     "seen": sorted(set(files) | {n for n in before if ac.stem(n) in in_album and n not in files}),
                     "in_album": sorted(in_album), "now_ids": album_ids(here),
                     "rec_ids": (entry.get("ids") or {}).get(u.folder) or {},
                     "twin": self.twins(al, u.folder), "created": al.created}
                planned[u.folder] = s
                by_key[(al.id, u.folder)] = s
                self.sync.append(s)
            # a folder synced before whose photos the album lost (e.g. the folder was emptied and filled
            # again): the ones that come back are added again (1.3.0)
            for old in sorted(seen):
                if old in planned or not os.path.isdir(old) or an.inv.area(old) not in ("photos", "shared"):
                    continue
                if an.inv.area(old) == "shared":
                    self.left_out.append((al, "its photos of the Shared Space folder %s left the album: not filled "
                                              "again by this tool" % an.rel(old)))
                    continue
                add, maybe, later = self.followup(entry, old, an.inv.files.get(old, {}), set(), True)
                if not maybe:
                    continue          # taken out by hand, or nothing of it is back: left as it is
                s = {"album": al.id, "name": al.name, "folder": old, "fid": None, "team": False, "lost": True,
                     "add": [], "maybe": maybe, "later": later, "seen": sorted(an.inv.files.get(old, {})),
                     "in_album": [], "now_ids": {}, "rec_ids": (entry.get("ids") or {}).get(old) or {},
                     "twin": self.twins(al, old)}
                planned[old] = s
                by_key[(al.id, old)] = s
                self.sync.append(s)
            if not al.items:
                self.empty.append((al, sorted(seen)))
            # a folder synced before that is gone: renamed (or moved) by hand, the album follows it
            for old, names in sorted(seen.items()):
                if old in planned or os.path.isdir(old):
                    continue
                new = self.renamed_folder(old, names)
                if new is None:
                    self.left_out.append((al, "its folder %s is gone and no folder holds its photos now "
                                              "(deleted?)" % an.rel(old)))
                    self.forget.append((al.id, old))
                    continue
                if not self.may_follow(al, old, new, names):
                    # it went into another event folder: no rename, its photos belong there now (1.3.2)
                    self.not_followed.append((al, old, new))
                    self.forget.append((al.id, old))
                    continue
                self.follows.setdefault(al.id, {})[old] = new
                self.renamed.append((al, old, new))
                if new in planned:
                    if planned[new] is not None:
                        planned[new].setdefault("renamed_from", []).append(old)   # the album already shows it
                    continue
                files = an.inv.files.get(new, {})
                here = [it for it in al.items if it.path and os.path.dirname(it.path) == new]
                in_album = {ac.stem(it.filename) for it in here}
                # the photos the album held in the old folder (or, from before 1.2.0, all of them), and
                # photos put into the folder since the last sync; the folder's other photos (e.g. when
                # it was merged into a folder that existed already) count as seen and stay out
                before, had = set(names), set(was_in.get(old) or [])
                last = (self.state["albums"].get(str(al.id)) or {}).get("time")
                add = []
                for low, name in sorted(files.items()):
                    if ac.stem(low) in in_album:
                        continue
                    if (ac.stem(low) in had) if had else (low in before):
                        add.append((name, "was in the album; folder renamed from %s" % os.path.basename(old)))
                    elif last and low not in before and changed_after(os.path.join(new, name), last):
                        add.append((name, "new in the folder since the last sync"))
                s = {"album": al.id, "name": al.name, "folder": new, "fid": None, "add": add,
                     "seen": sorted(files), "in_album": sorted(in_album), "renamed_from": [old],
                     "now_ids": album_ids(here), "rec_ids": {}}
                planned[new] = s
                by_key[(al.id, new)] = s
                self.sync.append(s)
            if str(al.id) in self.state["albums"]:
                self.plan_outs(al, entry)
        uses = {}
        for al in an.normal:
            for u in al.uses:
                if u.fid is not None:
                    uses.setdefault(u.folder, (u.fid, u.space))
        self.plan_joins(by_key, uses)

    def find_showing(self, coll_ids):
        """Which albums show each folder whole: albums made from it (event albums, not collections or
        other albums that bring several folders together) and conditional albums. A folder with two of
        them is listed once."""
        for al in self.albums:
            if str(al.id) in coll_ids:
                continue
            if al.conditional:
                folders = set(al.cond_dirs)
            elif al.kind == "folder" and al.main_event:
                folders = {u.folder for u in al.uses if u.whole and u.area in ("photos", "shared")
                           and pc.inside(u.folder, al.main_event)}
            else:
                continue
            for f in folders:
                self.showing.setdefault(f, []).append((al.id, al.name))
        for f, lst in sorted(self.showing.items()):
            if len(lst) > 1:
                self.doubles.append((f, [n for _, n in lst]))

    def twins(self, al, folder):
        """The names of the other albums that show this folder whole."""
        return [n for i, n in self.showing.get(folder, []) if i != al.id]

    def followup(self, entry, folder, files, in_album, lost):
        """For a folder the album was synced with: (photos new since the last sync, photos that may have
        come back, photos new since the last sync in a folder the album lost). \"May have come back\":
        in the album at the last run, not now, in the folder now: (name, put into the folder since the
        last run). Their numbers in Synology Photos decide later (resolve_ids)."""
        before = set((entry.get("folders") or {}).get(folder) or [])
        had = set((entry.get("in_album") or {}).get(folder) or [])
        last = entry.get("time")
        add, maybe, later = [], [], []
        for low, name in sorted(files.items()):
            st = ac.stem(low)
            if st in in_album:
                continue
            if low not in before:
                (later if lost else add).append((name, "new in the folder since the last sync"))
            elif st in had:
                maybe.append((name, bool(last) and changed_after(os.path.join(folder, name), last)))
        return add, maybe, later

    def members(self, spec):
        """Top-level folders in Photos that a collection takes."""
        out = []
        minus = {ac.norm_name(x) for x in spec["minus"]}
        plus = {ac.norm_name(x) for x in spec["plus"]}
        for ev in self.an.events:
            if not pc.inside(ev, self.ctx.photos) or ev == self.ctx.photos:
                continue
            name = os.path.basename(ev)
            if ac.norm_name(name) in minus:
                continue
            words = list(ac.title_words(name))
            if ac.norm_name(name) in plus or any(ac.contains_run(words, list(w)) for _, w in spec["titles"]):
                out.append(ev)
        return sorted(out, key=lambda p: os.path.basename(p))

    def collection_name(self, key, events):
        if YEARS not in key:
            return key
        years = sorted({y for y in (ac.lead_year(os.path.basename(ev)) for ev in events) if y})
        span = "" if not years else (str(years[0]) if years[0] == years[-1] else "%d–%d" % (years[0], years[-1]))
        return " ".join(key.replace(YEARS, span).split())

    def plan_collections(self):
        for key, spec in self.tcfg.collections.items():
            events = self.members(spec)
            files = OrderedDict()
            for folder in sorted(self.an.inv.files):
                if any(pc.inside(folder, ev) for ev in events):
                    files[folder] = sorted(self.an.inv.files[folder])
            st = self.state["collections"].get(key) or {}
            aid = st.get("id")
            al = self.by_id.get(aid) if aid is not None else None
            missing = ""
            if al is None and spec["album"]:
                # album: [16] (the number from names.txt) or album: <its name now>
                m = ALBUM_ID_RE.match(spec["album"])
                if m:
                    hits = [a for a in self.albums if str(a.id) == m.group(1)]
                else:
                    hits = [a for a in self.albums if ac.norm_name(a.name) == ac.norm_name(spec["album"])]
                if len(hits) == 1:
                    al = hits[0]
                    st = {"id": al.id, "name": al.name}
                elif not hits:
                    missing = "album: %s not found among your albums: nothing done" % spec["album"]
                else:
                    missing = ("album: %s: %d albums have that name: write its number instead, e.g. album: [%s]"
                               % (spec["album"], len(hits), hits[0].id))
            c = {"key": key, "spec": spec["text"], "events": events,
                 "files": files, "album": al.id if al else None, "current_name": al.name if al else "",
                 "given_name": st.get("name", ""), "gone": aid is not None and al is None,
                 "near": [], "suggest": [], "place": None}
            if missing:
                c["error"] = c["missing"] = missing      # never make a new album instead
            # +folder / -folder / near: that match no top-level folder in Photos (a typo would go unnoticed)
            tops = {ac.norm_name(os.path.basename(ev)) for ev in self.top_folders()}
            c["unmatched"] = ["%s%s" % (sign, x) for sign, names in (("+", spec["plus"]), ("-", spec["minus"]),
                                                                     ("near: ", spec["near"]))
                              for x in names if ac.norm_name(x) not in tops]
            if (spec["near"] or spec["place"] or spec["bad"]) and not c.get("error"):
                self.plan_place(c, spec, events, files)
                events.sort(key=lambda p: os.path.basename(p))
            c["name"] = self.collection_name(key, events)
            # folders whose photos are leaving right now (the album still lists photos gone from the disk):
            # left for the next run, their notes stay (1.3.0)
            c["unsettled"] = []
            if al is not None:
                listed, gone = Counter(), Counter()
                noted = set((self.state["albums"].get(str(al.id)) or {}).get("folders") or {})
                for it in al.items:
                    d = os.path.dirname(it.path) if it.path else ""
                    if d and (d in noted or any(pc.inside(d, ev) for ev in events)):
                        listed[d] += 1
                        if not self.an.inv.exists(it.path):
                            gone[d] += 1
                c["unsettled"] = sorted(d for d in gone if gone[d] * 2 >= listed[d])
            self.collections.append(c)


def changed_after(path, when):
    """Was the file put where it is (copied, moved in) after this time?"""
    try:
        return os.stat(path).st_ctime > when
    except OSError:
        return False


def folder_ids(api, planner, wanted, notes):
    """{path: folder id} for the folders below Photos that lead to the wanted
    paths or lie inside them (walked from the Photos root in Synology Photos)."""
    known = [u.fid for al in planner.an.normal for u in al.uses if u.fid is not None and u.area == "photos"]
    if not known:
        raise pc.ApiError("no folder of yours is in an album yet, so the folders can't be found")
    root = api.root_from(known[0])
    if api.folder(root)["name"] not in ("/", ""):
        raise pc.ApiError("the Photos root folder was not found (no parent in the folder details)")
    by_path = {}

    def walk(fid, depth=0):
        for c in api.children(fid):
            name = api.folders[c]["name"]
            path = os.path.normpath(os.path.join(planner.ctx.photos, name.lstrip("/")))
            by_path[path] = c
            if depth < 8 and any(pc.inside(path, w) or pc.inside(w, path) for w in wanted):
                walk(c, depth + 1)

    walk(root)
    return by_path


def album_ids(items):
    """{stem: [numbers]} of these album photos in Synology Photos (as text, for the notes)."""
    out = {}
    for it in items:
        if it.id is not None:
            out.setdefault(ac.stem(it.filename), []).append(str(it.id))
    return {k: sorted(v) for k, v in out.items()}


def came_back(s, ids, planner):
    """The photos of s["maybe"] that left the folder and came back: their number in Synology Photos
    is not the one noted (or, with notes from before 1.3.0, the file was put into the folder after
    the last run). Taken out by hand = same number: stays out. Returns [(name, why)]; photos to look
    at again next run go to s["keep_ids"]."""
    rec = s.get("rec_ids") or {}
    keep = s.setdefault("keep_ids", {})
    back = []
    for name, moved in s.get("maybe") or []:
        st = ac.stem(name)
        cur = ids.get(name.lower())
        if cur is None:
            keep[st] = rec.get(st) or [LEFT]           # not in Synology Photos yet: it is arriving
            continue
        old = rec.get(st)
        if (str(cur) not in old) if old else moved:
            back.append((name, BACK_WHY))
    if back and s.get("twin"):
        # another album shows this folder: no second full album; the report asks which one stays
        planner.held.append((s, [n for n, _ in back]))
        for name, _ in back:
            keep[ac.stem(name)] = rec.get(ac.stem(name)) or [LEFT]
        return []
    return back


def resolve_ids(api, planner, notes):
    """Item ids of the photos to add (root, before anything is written)."""
    for s in planner.sync:
        # photos that came into the folder's event folder (1.3.2), whether or not the folder is new to the album
        have = {n.lower() for n, _ in s["add"]}
        s["add"] = s["add"] + [x for x in s.get("join_add") or [] if x[0].lower() not in have]
    wanted = {s["folder"] for s in planner.sync if s.get("fid") is None and (s["add"] or s.get("maybe"))}
    wanted |= {ev for col in planner.collections for ev in col["events"]}
    by_path = {}
    if wanted:
        try:
            by_path = folder_ids(api, planner, wanted, notes)
        except pc.ApiError as e:
            notes.append("Could not list your folders in Synology Photos (%s): renamed folders and collections "
                         "left out." % e)
            for col in planner.collections:
                col["error"] = str(e)
            for s in planner.sync:
                if s.get("fid") is None:
                    s["add"], s["maybe"], s["failed"] = [], [], True
    for s in planner.sync:
        if not (s["add"] or s.get("maybe")) or s.get("failed"):
            continue
        if s.get("fid") is None:
            s["fid"] = by_path.get(s["folder"])
            if s["fid"] is None:
                notes.append("%s is not in Synology Photos yet (still indexing?): left for the next sync."
                             % planner.an.rel(s["folder"]))
                s["add"], s["maybe"], s["failed"] = [], [], True
                continue
        try:
            ids = api.folder_items(s["fid"], s.get("team"))
        except pc.ApiError as e:
            notes.append("Could not list the photos of %s (%s)." % (planner.an.rel(s["folder"]), e))
            s["add"], s["maybe"], s["failed"] = [], [], True
            continue
        back = came_back(s, ids, planner)
        if back:
            # in a folder the album had lost, the photos new since then come along
            s["add"] = s["add"] + back + (s.get("later") or [])
        s["ids"] = [ids[n.lower()] for n, _ in s["add"] if n.lower() in ids]
        s["add_stems"] = sorted({ac.stem(n) for n, _ in s["add"] if n.lower() in ids})
        s["add_ids"] = {}
        for n, _ in s["add"]:
            if n.lower() in ids:
                s["add_ids"].setdefault(ac.stem(n), []).append(str(ids[n.lower()]))
        s["not_indexed"] = [n for n, _ in s["add"] if n.lower() not in ids]
        # not in Synology Photos yet: left out of what this sync has seen, so the next one adds them
        waiting = {n.lower() for n in s["not_indexed"]}
        s["seen"] = [n for n in s["seen"] if n not in waiting]
    for s in planner.sync:
        # the numbers of the album's photos of this folder after the sync, for the next run
        rec = dict(s.get("now_ids") or {})
        for st, nums in (s.get("add_ids") or {}).items():
            rec[st] = sorted(set(rec.get(st, [])) | set(nums))
        for st, nums in (s.get("keep_ids") or {}).items():
            rec.setdefault(st, nums)
        s["rec_out"] = rec
    for col in planner.collections:
        if col.get("error"):
            continue
        col["ids"], col["not_indexed"], col["fids"] = {}, [], {}
        for folder, names in col["files"].items():
            fid = by_path.get(folder)
            if fid is None:
                col["not_indexed"] += names
                continue
            col["fids"][folder] = fid
            ids = api.folder_items(fid)
            for low in names:
                if low in ids:
                    col["ids"][folder + "/" + low] = ids[low]
                else:
                    col["not_indexed"].append(low)
        # what collect has seen: the photos Synology Photos knows (the others come with the next run)
        col["seen"] = OrderedDict()
        for folder, names in col["files"].items():
            col["seen"][folder] = [n for n in names if folder + "/" + n in col["ids"]]


def collection_plan(col, planner, album_ids):
    """What collect would do: (ids to add, rename to or '')."""
    if col.get("error"):
        return [], ""
    seen, rec = set(), {}
    if col["album"] is not None:
        entry = planner.state["albums"].get(str(col["album"])) or {}
        for folder, names in (entry.get("folders") or {}).items():
            seen.update(folder + "/" + n for n in names)
        rec = entry.get("ids") or {}
    unsettled = set(col.get("unsettled") or [])
    # photos of the collection moved into an event folder that isn't one of its folders leave it (1.3.2)
    col["out"], col["out_to"] = [], Counter()
    al = planner.by_id.get(col["album"]) if col["album"] is not None else None
    members = set(col["events"])
    was_in = set(rec.values())
    for it in (al.items if al is not None else []):
        if it.path and it.id is not None and str(it.id) in was_in and it.id in album_ids:
            y = planner.event(os.path.dirname(it.path))
            if y and y not in members and not any(pc.inside(y, m) for m in members):
                col["out"].append(it.id)
                col["out_to"][planner.an.rel(y)] += 1
    add, col["back"] = [], []
    for k, i in sorted(col["ids"].items()):
        if i in album_ids or k.rpartition("/")[0] in unsettled:
            continue
        if k not in seen:
            add.append(i)
        elif k in rec and rec[k] != str(i):
            # in the album at the last run, gone now, back in the folder with a new number (1.3.0)
            add.append(i)
            col["back"].append(k)
    # new years in the name, unless you renamed the album yourself
    rename = ""
    if col["album"] is not None and col["name"] != col["current_name"] and col["current_name"] == col["given_name"]:
        rename = col["name"]
    return add, rename


# --------------------------------------------------------------------------
# Report

def look_lines(planner):
    """Empty albums, photos not added because another album shows their folder, folders shown by two
    albums: one line each, for the report and the log (1.3.0)."""
    rel = planner.an.rel
    out, empty_ids = [], set()
    refilled = {s["album"] for s in planner.sync if s.get("lost") and s.get("ids")}
    for al, folders in planner.empty:
        empty_ids.add(al.id)
        twin = next(((f, planner.twins(al, f)) for f in folders if planner.twins(al, f)), None)
        if twin:
            out.append("The album '%s' is empty. '%s' shows its folder %s: delete one of the two (the photos stay "
                       "in the folder)." % (al.name, "', '".join(twin[1]), rel(twin[0])))
        elif al.id in refilled:
            out.append("The album '%s' was empty: the photos that came back into its folder are added again."
                       % al.name)
        else:
            out.append("The album '%s' is empty%s." % (
                al.name, (" (made from %s)" % ", ".join(rel(f) for f in folders)) if folders else ""))
    for s, names in planner.held:
        if s["album"] in empty_ids:
            continue
        out.append("'%s' lost %s of %s (they left the folder and came back); '%s' shows that folder too: not "
                   "added again. Delete one of the two albums." % (s["name"], ac.plural(len(names), "photo"),
                                                                 rel(s["folder"]), "', '".join(s["twin"])))
    for f, names in planner.doubles:
        out.append("The folder %s is shown by %d albums: '%s'." % (rel(f), len(names), "', '".join(names)))
    for al, old, new in planner.not_followed:
        out.append("'%s' doesn't follow its folder '%s': it went into %s, another event folder." % (
            al.name, os.path.basename(old), rel(planner.event(new) or new)))
    for o in planner.outs:
        out.append("'%s': %s moved to %s: taken out (they belong there now)." % (
            o["name"], ac.plural(len(o["items"]), "photo"), rel(o["to"])))
    for c in planner.collections:
        if c.get("out"):
            for where, n in sorted((c.get("out_to") or {}).items()):
                out.append("'%s': %s moved to %s: taken out (they belong there now)." % (
                    c["name"], ac.plural(n, "photo"), where))
    for name, folder, n, new, known in planner.noted:
        if not n:
            continue
        if known:
            out.append("'%s' shows %s for the first time: %s in it %s not in the album. The Album Tool only adds "
                       "photos that are new from now on: add these by hand if you want them (Synology Photos: open "
                       "the folder, select them, Add to album)."
                       % (name, rel(folder), ac.plural(n, "photo"), "is" if n == 1 else "are"))
        elif new:
            out.append("'%s' is new: %s that came into %s after you made the album %s added." % (
                name, ac.plural(n, "photo"), rel(folder), "is" if n == 1 else "are"))
        else:
            out.append("'%s' is seen for the first time: %s of %s %s not in it (they came into the folder after "
                       "the album was made). The Album Tool only adds photos that are new from now on: add these "
                       "by hand if you want them (Synology Photos: open the folder, select them, Add to album)."
                       % (name, ac.plural(n, "photo"), rel(folder), "is" if n == 1 else "are"))
    return out


def build_report(planner, renames, notes, album_note, seconds, user, tcfg):
    an = planner.an
    e = html.escape
    thumbs = pc.Thumbs(planner.cfg.report_thumbnails)
    p = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1">'
         '<title>Album tool</title><style>%s%s</style></head><body><main>' % (pc.CSS, ac.EXTRA_CSS)]
    p.append("<h1>Albums: names, keeping up to date, collections</h1>")
    p.append('<p class="muted">%s · %s · %s · albumtool %s · %d min. Nothing has been changed yet.</p>' % (
        e(dt.datetime.now().strftime("%Y-%m-%d %H:%M")), e(user), e(album_note), VERSION, round(seconds / 60.0)))
    for n in notes:
        p.append('<div class="warn">%s</div>' % e(n))
    if planner.whole_missing:
        p.append('<div class="warn">whole_albums in the settings: no album named %s (check the spelling, or '
                 'write its number, e.g. [48]).</div>' % e(", ".join(planner.whole_missing)))
    for key, name, folders in planner.gone:
        p.append('<div class="warn">The album %s (made from %s) no longer exists in Synology Photos. If that wasn\'t '
                 'you: make it again from the folder and share it with %s.</div>' % (
                     e(repr(name) if name else "[%s]" % key), e(", ".join(an.rel(f) for f in folders) or "?"),
                     e(", ".join(planner.acfg.shared_with) or "the others")))
    for line in look_lines(planner):
        p.append('<div class="warn">%s</div>' % e(line))

    todo_names = [r for r in renames if r["do"]]
    todo_sync = [s for s in planner.sync if s.get("ids")]
    n_add = sum(len(s["ids"]) for s in todo_sync)
    cols = planner.collections
    conds = [al for al in planner.albums if al.conditional]
    p.append('<div class="wide"><table class="sum"><tr><th>What</th><th>Count</th><th>Command</th></tr>')
    p.append('<tr><td><a href="#names">Albums to rename (names.txt)</a></td><td class="n">%d</td>'
             '<td><code>rename</code></td></tr>' % len(todo_names))
    p.append('<tr><td><a href="#sync">Photos to add to their album</a> (%s)</td><td class="n">%d</td>'
             '<td><code>sync</code></td></tr>' % (ac.plural(len(todo_sync), "album"), n_add))
    if planner.renamed:
        p.append('<tr><td><a href="#sync">… folders renamed: their album follows</a></td><td class="n">%d</td>'
                 '<td><code>sync</code></td></tr>' % len(planner.renamed))
    p.append('<tr><td><a href="#collections">Collections to create or update</a></td><td class="n">%d</td>'
             '<td><code>collect</code></td></tr>' % sum(1 for c in cols if c.get("todo")))
    if conds:
        p.append('<tr><td><a href="#conditional">Conditional albums (fill themselves)</a></td><td class="n">%d</td>'
                 '<td></td></tr>' % len(conds))
    p.append("</table></div>")

    # names
    p.append('<h2 id="names">1. Album names (%d to rename)</h2>' % len(todo_names))
    p.append('<p class="muted">From <code>%s/%s/%s</code>: change a new name there as you like, or delete its line '
             'to leave that album as it is, then run <code>scan</code> again to see it here. The date comes from the '
             'album\'s folder, the title is yours without the month and year. Renaming keeps the album: photos, '
             'cover and sharing stay.</p>' % (e(planner.cfg.work_folder), WORK_SUB, NAMES))
    rows = []
    for r in renames:
        flag = ""
        if len(r["new"]) > ac.LONG_NAME:
            flag = ac.tag("long: %d characters, may be cut off on the phone" % len(r["new"]), "bad")
        status = {"do": "", "done": ac.tag("done", "ok"), "changed": ac.tag("renamed meanwhile: skipped", "info"),
                  "gone": ac.tag("album not found", "bad"), "empty": ac.tag("no new name", "bad"),
                  "collection": ac.tag("a collection: named by the settings", "info")}[r["state"]]
        rows.append("<tr><td class=\"f\">%s</td><td class=\"f\"><b>%s</b> %s%s</td></tr>" % (
            e(r["current"]), e(r["new"]), flag, status))
    if rows:
        p.append('<div class="wide"><table class="list"><tr><th>Now</th><th>New name</th></tr>%s</table></div>'
                 % "".join(rows))
    else:
        p.append("<p>Nothing to rename.</p>")

    # sync
    p.append('<h2 id="sync">2. Keeping albums up to date (%s to add)</h2>' % ac.plural(n_add, "photo"))
    p.append('<p class="muted">For albums made from a folder. The first time: the photos moved into the folder after '
             'the album was made (albums listed in <code>whole_albums</code>: all photos of the folder). After that: '
             'the photos that are new in the folder since the last sync. Photos you left out, or take out of an '
             'album later, are not added again. When you rename a folder, its album follows it: the photos it lost '
             'are added back. Photos that left the folder and came back (Synology Photos had taken them out of the '
             'album) are added again; the reason is shown next to each photo.</p>')
    for al, old, new in planner.renamed:
        p.append('<p>%s <b>%s</b>: folder renamed <code>%s</code> → <code>%s</code>; the album follows it.</p>' % (
            ac.tag("renamed", "info"), e(al.name), e(os.path.basename(old)), e(an.rel(new))))
    for s in planner.sync:
        if not s["add"]:
            continue
        p.append('<details><summary><b>%s</b> · %s · %s</summary><div class="grid" style="margin-top:8px">' % (
            e(s["name"]), e(an.rel(s["folder"])), ac.plural(len(s.get("ids", [])), "photo")))
        for name, why in s["add"][:12]:
            uri = thumbs.src(os.path.join(s["folder"], name))
            img = '<img src="%s" alt="">' % uri if uri else '<div class="noimg">no preview</div>'
            p.append('<div class="card">%s<div style="margin-top:4px">%s</div><span class="muted">%s</span></div>'
                     % (img, e(name), e(why)))
        p.append("</div>")
        if len(s["add"]) > 12:
            p.append('<ul class="files">%s</ul>' % "".join("<li>%s</li>" % e(n) for n, _ in s["add"][12:300]))
        if s.get("not_indexed"):
            p.append('<p class="muted">Not in Synology Photos yet (still indexing?), left for the next sync: %s</p>'
                     % e(", ".join(s["not_indexed"][:20])))
        p.append("</details>")
    if not n_add:
        p.append("<p>All albums made from a folder are up to date.</p>")
    if planner.left_out:
        p.append("<details><summary>Not kept up to date (%d)</summary><ul class=\"files\">%s</ul></details>" % (
            len(planner.left_out), "".join("<li><b>%s</b>: %s</li>" % (e(al.name), e(why))
                                           for al, why in planner.left_out)))

    # collections
    p.append('<h2 id="collections">3. Collections (%d)</h2>' % len(cols))
    p.append('<p class="muted">From the <code>[collections]</code> section of the settings: one album with all '
             'photos of the folders whose names share a title, also of future folders with that title. '
             '<code>{years}</code> in the name becomes the years of the folders. New collections are shared like '
             'your other albums (with %s, as %s). Photos you take out of a collection are not added again.</p>'
             % (e(", ".join(planner.acfg.shared_with) or "nobody"), e(tcfg.share_role)))
    if cols:
        rows = []
        for c in cols:
            near_n = {n["folder"]: n["gps"] + n["during"] for n in c.get("near") or []}
            evs = "<br>".join("%s <span class=\"muted\">(%s)</span>" % (
                e(os.path.basename(ev)), ("%d taken there" % near_n[ev]) if ev in near_n else
                an.events.get(ev, {}).get("files", 0)) for ev in c["events"][:15])
            if len(c["events"]) > 15:
                evs += "<br>… %d more" % (len(c["events"]) - 15)
            clash = [al.name for al in planner.albums if al.name == c["name"] and al.id != c["album"]]
            if c.get("missing"):
                what = ac.tag(c["missing"], "bad")
            elif c.get("error"):
                what = ac.tag("folders not readable", "bad")
            elif clash and c["album"] is None:
                what = ac.tag("an album with this name exists already: not made", "bad")
            elif c["album"] is None:
                what = "make it with %s%s" % (ac.plural(len(c["add"]), "photo"),
                                             " (was deleted: made again)" if c["gone"] else "")
            elif c["add"] or c["rename"]:
                what = "; ".join(filter(None, ["add %s" % ac.plural(len(c["add"]), "photo") if c["add"] else "",
                                               "rename to %s" % e(c["rename"]) if c["rename"] else ""]))
            else:
                what = ac.tag("up to date", "ok")
            if c.get("unmatched"):
                what += "<br>" + ac.tag("not a folder in Photos: %s" % ", ".join(c["unmatched"]), "bad")
            pl = c.get("place")
            if pl:
                where = "%.5f, %.5f" % (pl["lat"], pl["lon"])
                link = "https://www.openstreetmap.org/?mlat=%.5f&amp;mlon=%.5f#map=15/%.5f/%.5f" % (
                    pl["lat"], pl["lon"], pl["lat"], pl["lon"])
                evs += ('<br><br><b>The place</b>: <a href="%s">%s</a> (map) · %s · within %s km.'
                        % (link, where, "from the settings" if pl["from"] == "settings" else
                           "where most photos of these folders were taken",
                           ("%g" % pl["radius"])))
                if pl["gps"]:
                    evs += (' <span class="muted">%d of the %d photos with GPS in these folders were taken there.'
                            '</span>' % (pl["inside"], pl["gps"]))
                for n in c.get("near") or []:
                    got = n["gps"] + n["during"]
                    evs += "<br><b>near:</b> %s: %d of %d photos taken there%s%s" % (
                        e(os.path.basename(n["folder"])), got, n["total"],
                        (" (%s to %s)" % (n["first"], n["last"])) if n["first"] else "",
                        (', <span class="muted">%d of them without GPS, taken during the stay</span>' % n["during"])
                        if n["during"] else "")
                if c.get("suggest"):
                    evs += ('<br><span class="muted">Other folders with photos taken there (from the last '
                            'photocleanup scan; add them with <code>; near: folder</code>):</span> %s'
                            % ", ".join("%s (%d)" % (e(os.path.basename(ev)), k) for ev, k in c["suggest"]))
            rows.append("<tr><td class=\"f\"><b>%s</b><br><span class=\"muted\">%s</span></td><td class=\"n\">%d</td>"
                        "<td class=\"f\">%s</td><td>%s</td></tr>" % (
                            e(c["name"]), e(c["spec"]), len(c["events"]), evs, what))
        p.append('<div class="wide"><table class="list"><tr><th>Album</th><th>Folders</th><th></th><th>collect '
                 'would</th></tr>%s</table></div>' % "".join(rows))
    else:
        p.append("<p>No collections in the settings yet.</p>")
    if an.recurring:
        lines = []
        configured = {w for spec in tcfg.collections.values() for _, w in spec["titles"]}
        for title, members, _, _ in an.recurring[:25]:
            if len(members) >= 3 and tuple(ac.title_words("2000 " + title)) not in configured:
                lines.append("%s %s = %s" % (YEARS, title, title))
        if lines:
            p.append('<h3>Suggestions</h3><p class="muted">Titles that come back in at least three folders. Copy the '
                     'lines you want into the <code>[collections]</code> section; after <code>;</code> you can add '
                     'a folder with <code>+name</code> or leave one out with <code>-name</code>.</p>'
                     '<pre style="background:#fff;padding:10px;border-radius:8px;overflow-x:auto">%s</pre>'
                     % e("\n".join(lines)))

    # conditional albums
    if conds:
        p.append('<h2 id="conditional">4. Conditional albums (%d)</h2>' % len(conds))
        p.append('<p class="muted">They fill themselves by their rules, so this tool leaves them alone. They can be '
                 'shared only as Viewer or Downloader, so %s can\'t add her own photos to them.</p>'
                 % e(" and ".join(planner.acfg.shared_with) or "nobody else"))
        rows = []
        for al in sorted(conds, key=lambda a: a.name.lower()):
            dirs = sorted({an.rel(d) for d in al.cond_dirs})
            missing = [u for u in planner.acfg.shared_with if u not in al.shared_with]
            share = ac.tag("shared with " + ", ".join(al.shared_with), "ok") if al.shared_with else ""
            if missing:
                share += ac.tag("not shared with %s: Share › Invitee List › Viewer" % ", ".join(missing), "bad")
            rows.append("<tr><td class=\"f\"><b>%s</b></td><td class=\"n\">%d</td><td class=\"f\">%s</td>"
                        "<td>%s</td></tr>" % (e(al.name), len(al.items), "<br>".join(e(d) for d in dirs[:6]), share))
        p.append('<div class="wide"><table class="list"><tr><th>Album</th><th>Photos</th><th>Folders</th>'
                 '<th>Sharing</th></tr>%s</table></div>' % "".join(rows))

    p.append('<h2>Next step</h2><p>Check the lists above, then run <code>rename --test</code>, <code>sync --test</code> '
             'or <code>collect --test</code> (one album each) and look at the album in Synology Photos. If it looks '
             'right, run the command without <code>--test</code>. <code>undo</code> reverses the last run.</p>')
    p.append("</main></body></html>")
    return "".join(p)


# --------------------------------------------------------------------------
# Commands

def setup(args, cfg):
    ctx = pc.setup(args, cfg)
    ctx.tool = os.path.join(ctx.work, WORK_SUB)
    return ctx


def analyse(args, ctx, cfg, acfg):
    """albumcheck's analysis (as the user); returns (albums, Analysis, notes, album note)."""
    shared_root = ac.shared_space_root(cfg, acfg, ctx)
    albums, notes, calls, other_roots = ac.load_albums(cfg, acfg, args.user, ctx, shared_root)
    ctx.other_roots = other_roots
    album_note = "%s, %s (%d requests)" % (ac.plural(len(albums), "album"),
                                           ac.plural(sum(len(al.items) for al in albums), "photo"), calls)
    return albums, notes, album_note, shared_root


def run_analysis(ctx, cfg, acfg, albums, shared_root):
    # a conditional album's folders: where its photos are (its rules can't always be read)
    for al in albums:
        if al.conditional and not al.cond_dirs:
            al.cond_dirs = sorted({os.path.dirname(it.path) for it in al.items if it.path})
    inv = ac.Inventory(ctx, shared_root, [n for n in cfg.backup_folders if not n.startswith("/")],
                       [n for n in cfg.sort_folders if not n.startswith("/")], ctx.other_roots)
    hist = ac.History(ctx.work)
    known, twins, _ = ac.read_plans(ctx.work)
    snaps = ac.snapshots(os.path.join(ctx.work, ac.WORK_SUB))
    prev = ac.read_snapshot(snaps[-1]) if snaps else None
    an = ac.Analysis(ctx, acfg, albums, inv, hist, known, twins, prev)
    an.run()
    return an


def rename_rows(names, live, collections=()):
    rows = []
    for aid, old, new in names or []:
        cur = live.get(aid)
        if cur is None:
            state = "gone"
        elif aid in collections:
            state = "collection"
        elif not new:
            state = "empty"
        elif cur == new:
            state = "done"
        elif cur == old:
            state = "do"
        else:
            state = "changed"
        rows.append({"id": aid, "old": old, "new": new, "current": cur if cur is not None else old,
                     "state": state, "do": state == "do"})
    return rows


def cmd_scan(args, cfg, acfg, tcfg):
    ctx = setup(args, cfg)
    t0 = time.time()
    albums, notes, album_note, shared_root = analyse(args, ctx, cfg, acfg)
    with pc.AsUser(ctx.pw):
        os.makedirs(ctx.tool, exist_ok=True)
        lock = pc.Lock(os.path.join(ctx.work, ".lock"))
        lock.__enter__()
    try:
        with pc.AsUser(ctx.pw):
            an = run_analysis(ctx, cfg, acfg, albums, shared_root)
            # the scheduled update adds only what is new since it last looked: an album, folder or collection
            # it has no notes about (the first time, or the AlbumTool folder was emptied) is only noted, as it
            # can't tell which photos you took out on purpose
            scheduled = getattr(args, "scheduled", False)
            state = load_state(ctx.tool)
            planner = Planner(ctx, cfg, acfg, tcfg, an, albums, state)
            planner.plan_collections()
            planner.plan_sync()
            if scheduled:
                held, noted = 0, set()
                last = last_run(state)
                for s in planner.sync:
                    seen = (state["albums"].get(str(s["album"])) or {}).get("folders") or {}
                    if s.get("join") and not s["add"]:
                        continue          # only photos that came into its event folder (1.3.2)
                    if not s.get("forced") and not s.get("renamed_from") and s["folder"] not in seen:
                        # an album made since the last run: nothing of it can have been taken out on purpose
                        # before the tool saw it, so the photos that came into its folder after it was made
                        # are added (1.3.1)
                        known = str(s["album"]) in state["albums"]
                        new = not known and made_after(s.get("created"), last)
                        if known and not s["add"]:
                            continue      # e.g. a new subfolder of its event: what is new in it joins (1.3.2)
                        planner.noted.append((s["name"], s["folder"], len(s["add"]), new, known))
                        if new:
                            continue
                        if not known:
                            held += len(s["add"])
                            noted.add(s["album"])
                        s["add"], s["maybe"] = [], []
                for c in planner.collections:
                    c["noted_only"] = c["album"] is not None and c["key"] not in state["collections"]
                    noted |= {c["album"]} if c["noted_only"] else set()
                    if c["noted_only"]:
                        planner.noted.append((c["name"], "", 0, False, False))
                if noted:
                    pc.log("%s seen for the first time (no notes yet): only noted today, %s not added, nothing "
                           "renamed; from the next run on, new photos are added"
                           % (ac.plural(len(noted), "album"), ac.plural(held, "photo")))
                for name, folder, n, new, known in planner.noted:
                    if not n and not known:          # with photos left out or added: a look line below says so
                        pc.log("  first seen: %r" % name)
            names_path = os.path.join(ctx.tool, NAMES)
            existing = read_names(names_path)
            skip = {(v or {}).get("id") for v in state["collections"].values()} | \
                {c["album"] for c in planner.collections if c["album"] is not None}
            if scheduled and existing is None:
                # no fresh proposals for every album (lines you deleted to keep a name would come back);
                # albums made from now on get proposals as usual
                save_known(ctx.tool, {al.id for al in albums})
                existing = []
                with open(names_path, "w", encoding="utf-8") as f:
                    f.write("# One line per album:  [number] name now => new name\n"
                            "# (started again on %s: only albums made from now on are proposed; delete this "
                            "file to get proposals for all albums)\n" % dt.date.today().isoformat())
            added = write_names(names_path, albums, an, existing, skip, ctx.tool)
            if added:
                pc.log("%s: %d album name%s proposed" % (names_path, added, "" if added == 1 else "s"))
            names = read_names(names_path)
        api = Api(cfg, args.user)
        resolve_ids(api, planner, notes)
        album_ids = {}
        for c in planner.collections:
            if c["album"] is not None and not c.get("error"):
                album_ids[c["album"]] = api.album_item_ids(c["album"])
            c["add"], c["rename"] = collection_plan(c, planner, album_ids.get(c["album"], set()))
            if c.get("noted_only"):
                c["add"], c["rename"] = [], ""         # no notes about it yet: only take notes this time
                c["back"], c["out"] = [], []
            # the numbers of the collection's photos after collect, for the next run (1.3.0); a photo of
            # a folder that is moving right now, or not in Synology Photos yet, keeps its old number
            have, added = album_ids.get(c["album"], set()), set(c["add"])
            old = (state["albums"].get(str(c["album"])) or {}) if c["album"] is not None else {}
            out = set(c.get("out") or [])
            c["in_ids"] = {k: str(i) for k, i in (c.get("ids") or {}).items()
                           if (i in have or i in added) and i not in out}
            for k, v in (old.get("ids") or {}).items():
                folder, _, low = k.rpartition("/")
                # not in Synology Photos now: keeps its old number, unless its file left a folder still there
                if k not in (c.get("ids") or {}) and not (folder in c["files"] and folder not in c["unsettled"]
                                                          and low not in c["files"][folder]):
                    c["in_ids"].setdefault(k, v)
            # what collect notes as seen: the photos Synology Photos knows, plus known names on the disk not
            # in Synology Photos yet; a folder that is empty, gone or moving right now keeps its notes
            oldf = old.get("folders") or {}
            c["note"] = {}
            for f, seen_names in (c.get("seen") or {}).items():
                disk = set(c["files"].get(f, ()))
                c["note"][f] = sorted(set(seen_names) | {n for n in oldf.get(f, []) if n in disk})
            for f, seen_names in oldf.items():
                if f not in c["note"] or f in c["unsettled"]:
                    c["note"][f] = seen_names
            clash = c["album"] is None and any(al.name == c["name"] for al in albums)
            c["todo"] = bool(c["add"] or c["rename"] or c.get("out") or c["album"] is None) and not c.get("error") \
                and not clash
            # nothing to do: collect still notes what the album has seen (a photo you take out stays out)
            c["record"] = c["album"] is not None and not c.get("error")
        with pc.AsUser(ctx.pw):
            coll_ids = sorted(({(v or {}).get("id") for v in state["collections"].values()} |
                               {c["album"] for c in planner.collections}) - {None})
            renames = rename_rows(names, {al.id: al.name for al in albums}, set(coll_ids))
            plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"),
                    "user": args.user, "collection_albums": coll_ids,
                    "sync": [{k: s.get(k) for k in ("album", "name", "folder", "ids", "seen", "failed",
                                                    "in_album", "add_stems", "renamed_from", "rec_out", "keep_ids",
                                                    "lost")}
                             for s in planner.sync],
                    "forget": [[aid, folder] for aid, folder in planner.forget],
                    "collections": [{"key": c["key"], "name": c["name"], "album": c["album"], "add": c["add"],
                                     "rename": c["rename"], "files": c.get("note") or {}, "todo": c.get("todo"),
                                     "record": c.get("record"), "in_ids": c.get("in_ids") or {},
                                     "out": c.get("out") or []}
                                    for c in planner.collections],
                    # 1.3.2: photos moved into another event folder, and where every photo is now (noted by sync
                    # when nothing is moving right now)
                    "outs": planner.outs,
                    "where": None if planner.moving() else planner.where}
            tmp = os.path.join(ctx.tool, PLAN + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False, indent=1)
            os.replace(tmp, os.path.join(ctx.tool, PLAN))
            page = build_report(planner, renames, notes, album_note, time.time() - t0, args.user, tcfg)
            with open(os.path.join(ctx.tool, "report.html"), "w", encoding="utf-8") as f:
                f.write(page)
            pc.log("names: %d to rename; sync: %s in %s; collections: %d to create or update" % (
                sum(1 for r in renames if r["do"]), ac.plural(sum(len(s.get("ids") or []) for s in planner.sync),
                                                              "photo"),
                ac.plural(sum(1 for s in planner.sync if s.get("ids")), "album"),
                sum(1 for c in planner.collections if c.get("todo"))))
            for al, old, new in planner.renamed:
                pc.log("  %s: folder renamed %r -> %r, the album follows it" % (
                    al.name, os.path.basename(old), an.rel(new)))
            for s in planner.sync:
                back = sum(1 for n, why in s["add"] if why == BACK_WHY and n.lower() not in
                           {x.lower() for x in s.get("not_indexed") or []})
                if back:
                    pc.log("  %s: %s back in %s (they had left the album): added again" % (
                        s["name"], ac.plural(back, "photo"), an.rel(s["folder"])))
            for c in planner.collections:
                if c.get("back"):
                    pc.log("  %s: %s back in their folders (they had left the album): added again" % (
                        c["name"], ac.plural(len(c["back"]), "photo")))
            for al, why in planner.left_out:
                if "still moving?" in why:
                    pc.log("  %s: %s" % (al.name, why))
            for name, src, n in planner.moved_in:
                pc.log("  %s: %s %s: added" % (name, ac.plural(n, "photo"),
                                               ("moved in from %s" % src) if src else "new in its event folder"))
            for line in look_lines(planner):
                pc.log("  look: %s" % line)
            for x in planner.whole_missing:
                pc.log("  problem: whole_albums: no album named %r" % x)
            for key, name, folders in planner.gone:
                pc.log("  album %s (%s) no longer exists" % (name or key, ", ".join(an.rel(f) for f in folders)))
            for al in albums:
                if al.conditional:
                    missing = [u for u in acfg.shared_with if u not in al.shared_with]
                    if missing:
                        pc.log("  conditional album %r is not shared with %s" % (al.name, ", ".join(missing)))
            for c in planner.collections:
                if c.get("missing"):
                    pc.log("  problem: %s = %s: %s" % (c["key"], c["spec"], c["missing"]))
                for x in c.get("unmatched") or []:
                    pc.log("  problem: %s: %s is not a folder in Photos (check the spelling)" % (c["key"], x))
                for n in c.get("near") or []:
                    pc.log("  %s: %s of %s photos of %s taken there%s" % (
                        c["name"], n["gps"] + n["during"], n["total"], os.path.basename(n["folder"]),
                        (" (%s to %s)" % (n["first"], n["last"])) if n["first"] else ""))
            pc.log("report: %s" % os.path.join(ctx.tool, "report.html"))
            pc.write_log(ctx)
    finally:
        lock.__exit__()
    return 0


def load_plan(ctx, user):
    try:
        with open(os.path.join(ctx.tool, PLAN), encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        raise pc.ConfigError("no usable plan: run 'scan' first")
    if plan.get("user") != user:
        raise pc.ConfigError("the plan was made for another user: run 'scan' again")
    return plan


def cmd_change(args, cfg, acfg, tcfg):
    """rename, sync and collect: read as the user, change as root, note as the user."""
    ctx = setup(args, cfg)
    with pc.AsUser(ctx.pw):
        if not os.path.isdir(ctx.tool):
            raise pc.ConfigError("run 'scan' first")
        lock = pc.Lock(os.path.join(ctx.work, ".lock"))
        lock.__enter__()
    try:
        with pc.AsUser(ctx.pw):
            plan = load_plan(ctx, args.user)
            state = load_state(ctx.tool)
            names = read_names(os.path.join(ctx.tool, NAMES)) if args.command == "rename" else None
            journal = Journal(ctx.tool)
            backup = os.path.join(ctx.tool, "state-%s.json" % journal.run_id)
            with open(backup, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
        api = Api(cfg, args.user)
        done = Counter()
        problems = []
        try:
            if args.command == "rename":
                apply_rename(api, names, set(plan.get("collection_albums") or []), args.test, journal, done,
                             problems)
            elif args.command == "sync":
                apply_sync(api, plan, state, args.test, journal, done, problems)
            else:
                apply_collect(api, cfg, acfg, tcfg, plan, state, args.test, journal, done, problems)
        finally:
            with pc.AsUser(ctx.pw):
                journal.close()
                if journal.count == 0:
                    os.remove(journal.path)
                    os.remove(backup)
                save_state(ctx.tool, state)
                for pr in problems:
                    pc.log("  problem: %s" % pr)
                pc.log("%s%s done: %s" % (args.command, " --test" if args.test else "",
                                          ", ".join("%d %s" % (n, k) for k, n in sorted(done.items()))
                                          or "nothing to do"))
                if args.test and journal.count:
                    pc.log("test run finished: check it in Synology Photos; 'undo' reverses it")
                pc.write_log(ctx)
    finally:
        lock.__exit__()
    return 1 if problems else 0


def apply_rename(api, names, collections, test, journal, done, problems):
    if names is None:
        raise pc.ConfigError("no names.txt yet: run 'scan' first")
    live = api.album_names()
    for r in rename_rows(names, live, collections):
        if not r["do"]:
            continue
        try:
            api.rename(r["id"], r["new"])
        except pc.ApiError as e:
            problems.append("renaming %r: %s" % (r["old"], e))
            continue
        journal.write(op="rename", id=r["id"], old=r["old"], new=r["new"])
        pc.log("  renamed %r -> %r" % (r["old"], r["new"]))
        done["renamed"] += 1
        if test:
            break


def apply_sync(api, plan, state, test, journal, done, problems):
    try:
        live = api.album_names()    # names now (the plan has the names of the last scan)
    except pc.ApiError:
        live = None
    names = live or {}
    if live:
        # albums synced before that no longer exist: nothing left to keep up to date
        coll = {str((v or {}).get("id")) for v in state["collections"].values()}
        have = {str(k) for k in live}
        for key in sorted(state["albums"]):
            if key not in have and key not in coll:
                pc.log("  album %s no longer exists in Synology Photos: forgotten" % (
                    state["albums"][key].get("name") or key))
                del state["albums"][key]
    if not test:
        state["last_run"] = int(time.time())       # albums made after this are new to the next run (1.3.1)
    for aid, folder in plan.get("forget") or []:
        entry = state["albums"].get(str(aid))
        if entry:
            entry.get("folders", {}).pop(folder, None)
            entry.get("in_album", {}).pop(folder, None)
            entry.get("ids", {}).pop(folder, None)
    for s in plan.get("sync") or []:
        aid, folder = s["album"], s["folder"]
        if s.get("failed"):
            continue
        if live is not None and aid not in live:
            continue
        if s.get("lost") and not s.get("ids"):
            continue          # a folder the album lost, nothing added: its notes stay as they were
        entry = state["albums"].setdefault(str(aid), {"folders": {}})
        entry.setdefault("folders", {})
        entry.setdefault("in_album", {})
        entry.setdefault("ids", {})
        entry["name"] = names.get(aid, s["name"])
        now = int(time.time())
        ids = s.get("ids") or []
        if ids:
            try:
                have = api.album_item_ids(aid)
                ids = [i for i in ids if i not in have]
                if ids:
                    api.add(aid, ids, journal, folder)
                    pc.log("  %s: added %s from %s" % (names.get(aid, s["name"]), ac.plural(len(ids), "photo"),
                                                         os.path.basename(folder)))
                    done["photos added"] += len(ids)
            except pc.ApiError as e:
                problems.append("adding to %r: %s" % (s["name"], e))
                continue
        entry["time"] = now
        entry["folders"][folder] = s.get("seen") or []
        entry["in_album"][folder] = sorted(set(s.get("in_album") or []) | set(s.get("add_stems") or []) |
                                           set(s.get("keep_ids") or {}))
        entry["ids"][folder] = s.get("rec_out") or {}
        for old in s.get("renamed_from") or []:
            entry["folders"].pop(old, None)
            entry["in_album"].pop(old, None)
            entry["ids"].pop(old, None)
            pc.log("  %s: follows its folder, renamed from %r" % (names.get(aid, s["name"]), os.path.basename(old)))
            done["renamed folders followed"] += 1
        if test and ids:
            break
    # photos moved into another event folder leave the album (1.3.2); in a test run only if nothing was added
    for o in plan.get("outs") or []:
        if test and (done.get("photos added") or done.get("photos taken out")):
            break
        aid = o["album"]
        if live is not None and aid not in live:
            continue
        try:
            have = api.album_item_ids(aid)
            ids = [i for i in o["items"] if i in have]
            if ids:
                api.remove(aid, ids, journal, o["to"])
                pc.log("  %s: took out %s, moved to %s" % (names.get(aid, o["name"]), ac.plural(len(ids), "photo"),
                                                         os.path.basename(o["to"])))
                done["photos taken out"] += len(ids)
        except pc.ApiError as e:
            problems.append("taking photos out of %r: %s" % (o["name"], e))
    # where every photo is now, for the next run to see what moved (not after a test run or a problem)
    if not test and not problems and plan.get("where") is not None:
        state["where"] = plan["where"]


def apply_collect(api, cfg, acfg, tcfg, plan, state, test, journal, done, problems):
    members = {}
    live = api.album_names()
    for c in plan.get("collections") or []:
        prev = state["collections"].get(c["key"]) or {}
        if not c.get("todo"):
            if c.get("record") and c["album"] in live:
                note_collection(state, c, c["album"], live, prev, False)
            continue
        aid = c["album"]
        made = prev.get("id")
        if aid is None and made in live:
            aid = made          # made by a run after the scan (e.g. --test): add what's missing, don't make it again
        if aid is None and any(n == c["name"] for n in live.values()):
            problems.append("an album named %r exists already: not made again (rename one of them, or delete the "
                            "old one, and run scan again)" % c["name"])
            continue
        named, created = False, None
        try:
            if aid is None:
                if not c["add"]:
                    problems.append("%r: no photos found (not indexed yet?)" % c["name"])
                    continue
                aid = created = api.create(c["name"], c["add"], rest=False)
                named = True
                journal.write(op="create", id=aid, name=c["name"])
                live[aid] = c["name"]
                pc.log("  created %r with %s" % (c["name"], ac.plural(len(c["add"]), "photo")))
                done["collections created"] += 1
                for other in acfg.shared_with:
                    try:
                        if other not in members:
                            members[other] = api.member_id(other)
                        if members[other] is None:
                            problems.append("%r: user %s not found for sharing: share it by hand" % (c["name"], other))
                            continue
                        api.share(aid, members[other], tcfg.share_role)
                        ok = aid in api.shared_with_ids(cfg, other)
                        journal.write(op="share", id=aid, user=other)
                        pc.log("  shared with %s (%s)%s" % (other, tcfg.share_role,
                                                             "" if ok else ": not confirmed, check it by hand"))
                        if not ok:
                            problems.append("%r: sharing with %s not confirmed: check it in Synology Photos"
                                            % (c["name"], other))
                    except pc.ApiError as e:
                        problems.append("%r: sharing with %s failed (%s): share it by hand" % (c["name"], other, e))
                if c["add"][BATCH:]:
                    api.add(aid, c["add"][BATCH:], journal)     # the rest, after sharing (1.3.0)
            else:
                if c["rename"] and live.get(aid) != c["rename"]:
                    old = live.get(aid, "")
                    api.rename(aid, c["rename"])
                    named = True
                    journal.write(op="rename", id=aid, old=old, new=c["rename"])
                    live[aid] = c["rename"]
                    pc.log("  renamed %r -> %r" % (old, c["rename"]))
                    done["collections renamed"] += 1
                if c["add"]:
                    have = api.album_item_ids(aid)
                    ids = [i for i in c["add"] if i not in have]
                    if ids:
                        api.add(aid, ids, journal)
                        pc.log("  %s: added %s" % (live.get(aid, c["name"]), ac.plural(len(ids), "photo")))
                        done["photos added"] += len(ids)
                if c.get("out"):
                    have = api.album_item_ids(aid)
                    ids = [i for i in c["out"] if i in have]
                    if ids:
                        api.remove(aid, ids, journal)
                        pc.log("  %s: took out %s, moved out of its folders" % (
                            live.get(aid, c["name"]), ac.plural(len(ids), "photo")))
                        done["photos taken out"] += len(ids)
        except pc.ApiError as e:
            problems.append("%r: %s" % (c["name"], e))
            if created is not None:
                # made, but not all its photos are in: noted with nothing seen, the next run adds the rest
                state["collections"][c["key"]] = {"id": created, "name": c["name"]}
                state["albums"][str(created)] = {"folders": {}}
            continue
        note_collection(state, c, aid, live, prev, named)
        if test:
            break


def note_collection(state, c, aid, live, prev, named):
    """What collect has seen, and the name it gave the album. The years in the name follow later only
    while the album still has that name; a name you gave it yourself is never changed."""
    now = live.get(aid, c["name"])
    if named:
        given = now
    elif prev.get("id") == aid and "name" in prev:
        given = prev["name"]
    else:
        given = now if now == c["name"] else ""       # no notes yet: only a name collect would give counts
    state["collections"][c["key"]] = {"id": aid, "name": given}
    state["albums"][str(aid)] = {"folders": {f: n for f, n in (c.get("files") or {}).items()},
                                 "ids": c.get("in_ids") or {}}


def cmd_undo(args, cfg, acfg, tcfg):
    ctx = setup(args, cfg)
    with pc.AsUser(ctx.pw):
        js = journals(ctx.tool) if os.path.isdir(ctx.tool) else []
        if not js:
            pc.log("nothing to undo")
            return 0
        lock = pc.Lock(os.path.join(ctx.work, ".lock"))
        lock.__enter__()
        path = js[-1]
        with open(path, encoding="utf-8") as f:
            ops = [json.loads(line) for line in f if line.strip()]
    try:
        api = Api(cfg, args.user)
        problems = 0
        pc.log("undo %s: %d steps" % (os.path.basename(path), len(ops)))
        created = {op["id"] for op in ops if op.get("op") == "create"}
        for op in reversed(ops):
            try:
                if op["op"] == "rename":
                    if op["id"] in created:
                        continue
                    api.rename(op["id"], op["old"])
                    pc.log("  name back: %r" % op["old"])
                elif op["op"] == "add":
                    if op["id"] in created:
                        continue
                    api.remove(op["id"], op["items"])
                    pc.log("  %s taken out of album %s again" % (ac.plural(len(op["items"]), "photo"), op["id"]))
                elif op["op"] == "out":
                    api.add(op["id"], op["items"])
                    pc.log("  %s put back into album %s" % (ac.plural(len(op["items"]), "photo"), op["id"]))
                elif op["op"] == "create":
                    api.delete_album(op["id"])
                    pc.log("  album %r deleted again (the photos stay in their folders)" % op["name"])
            except pc.ApiError as e:
                problems += 1
                pc.log("  problem with %s: %s" % (op, e))
        with pc.AsUser(ctx.pw):
            run_id = os.path.basename(path)[len("journal-"):-len(".jsonl")]
            backup = os.path.join(ctx.tool, "state-%s.json" % run_id)
            if os.path.exists(backup):
                os.replace(backup, os.path.join(ctx.tool, STATE))
            os.replace(path, path[:-len(".jsonl")] + ".undone")
            pc.log("undo finished%s" % ("" if not problems else " with %d problems (see above)" % problems))
            pc.write_log(ctx)
    finally:
        lock.__exit__()
    return 1 if problems else 0


def version_tuple(text):
    return tuple(int(x) for x in re.findall(r"\d+", text)[:3])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Names, keeps up to date and brings together your albums")
    ap.add_argument("command", choices=("scan", "rename", "sync", "collect", "update", "undo"))
    ap.add_argument("--user", required=True, help="DSM user name, e.g. alice")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (default: photocleanup.conf)")
    ap.add_argument("--test", action="store_true", help="rename/sync/collect: one album only")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("albumtool %s %s --user %s%s" % (VERSION, args.command, args.user, " --test" if args.test else ""))
    try:
        if version_tuple(ac.VERSION) < NEEDS_ALBUMCHECK:
            raise pc.ConfigError("albumcheck.py %s is too old, %d.%d.%d or later is needed" % (
                (ac.VERSION,) + NEEDS_ALBUMCHECK))
        cfg = pc.Config(args.config)
        acfg = ac.AlbumConfig(args.config)
        tcfg = ToolConfig(args.config)
        if args.command == "scan":
            return cmd_scan(args, cfg, acfg, tcfg)
        if args.command == "update":
            # for a scheduled task: scan, then sync and collect (never rename)
            if args.test:
                raise pc.ConfigError("update has no --test: use sync --test and collect --test")
            args.scheduled = True
            rc = cmd_scan(args, cfg, acfg, tcfg)
            for step in ("sync", "collect"):
                args.command = step
                rc = cmd_change(args, cfg, acfg, tcfg) or rc
            return rc
        if args.command == "undo":
            return cmd_undo(args, cfg, acfg, tcfg)
        return cmd_change(args, cfg, acfg, tcfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
