#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
handover.py 1.2.1 - hand over one camera's photos from one user's folders to
another user's (e.g. the photos of alice's camera in bob's Photos to
alice's Photos), keeping them in his albums.

For each photo, in this order, so an album never loses it:
  1. A copy goes into her Photos, into a folder of the same name as his
     (Photos/2019-04 Lake Cabin/Olympus/P4190001.JPG). A camera date
     before wrong_before (the camera's reset date) gets the date of its event
     folder: the earliest real date in that event and month (re-saved copies
     without a camera name don't count), else the 1st of the month; as the
     camera's time is meaningless then, the photos get times one minute
     apart in file-number order (from 09:00), so they show in the order taken.
     [handover dates] shifts a folder's dates by years (+1y, time kept) or
     sets its day (YYYY-MM-DD, times in file-number order); the key is an
     event folder or a subfolder ("2013-10 Cruise/Olympus").
  2. If his copy is in his albums: her copy is added to the same albums (as
     her, once Synology Photos has indexed it; his album shared with her is
     named by its share code; its sharing must let her add photos).
  3. Only then does his copy go to his holding folder
     (PhotoCleanup/Handover/holding/<run>/), and with that out of his albums.
A photo whose step 1 or 2 isn't done keeps his copy; run apply again later.
Nothing is deleted.

  handover.py scan  --user alice --config <settings>      read-only: report.html
  handover.py apply --user alice --config <settings> --test   one album photo, all steps
  handover.py apply --user alice --config <settings>      all photos
  handover.py undo  --user alice --config <settings>      reverses the last apply or handback

Handback (back_before = YYYY-MM-DD in [handover]): photos handed over by mistake,
those of events before that day, go back to where they were in his folders,
as her copies are now (with their corrected dates); her copies to her holding
folder. Taken from the journals of the earlier applies.
  handover.py handback --user alice --config <settings> --check  read-only: handback.html
  handover.py handback --user alice --config <settings> --test   one photo
  handover.py handback --user alice --config <settings>          all photos of the check

Redate: photos whose date a [handover dates] line got wrong (a year shift
for a camera whose clock was right) go back to the camera's date and into
the folder of the event they belong to. Settings, [redate]:
  <her folder> = -1y -> <her folder they go to>
Per photo, so an album never loses it: a copy with the date set back goes
into the new folder (written with her rights, checked: same picture, new
date); it is put into the albums the photo was in, except the album of the
folder it leaves (named like it, or made for it by albumpairs); only then
does the old copy go to her holding folder. A photo already in the new
folder (the same picture) is not copied again. Photos of another camera, a
new date outside the new folder's month, or another photo of that name
there: listed, left as they are.
  handover.py redate --user alice --config <settings> --check   read-only: redate.html
  handover.py redate --user alice --config <settings> --test    one photo
  handover.py redate --user alice --config <settings>           all photos of the check
  handover.py undo   --user alice --config <settings>           reverses the last redate

--user is the one who receives the photos. Settings: [handover] and
[handover dates] in the settings file. Report, plan, journal and holding
folder: PhotoCleanup/Handover/ in the giving user's home. Run it from DSM's
Task Scheduler as root (it works in both homes, each with that user's rights).

Needs photocleanup.py (1.7.4 or later) and crosscheck.py in the same folder.
Egbert H. Schroeer. MIT license, see LICENSE.
"""

import argparse
import calendar
import configparser
import datetime as dt
import fnmatch
import html
import json
import os
import re
import shutil
import sys
import time
from collections import OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import crosscheck as xc
except ImportError:
    sys.stderr.write("handover.py needs crosscheck.py and photocleanup.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)
pc = xc.pc

VERSION = "1.2.1"
NEEDS_PHOTOCLEANUP = (1, 7, 4)
WORK_SUB = "Handover"
PLAN = "plan.json"
SHIFT_RE = re.compile(r"^([+-]\d+)\s*y$", re.I)
DAY_RE = re.compile(r"^((?:18|19|20)\d{2})-(\d{2})-(\d{2})$")
REDATE_RE = re.compile(r"^([+-]\d+)\s*y\s*->\s*(\S.*)$", re.I)
REDATE_PLAN = "redate.json"


class HandoverConfig(object):
    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                cp.read_file(f)
        g = cp["handover"] if cp.has_section("handover") else {}
        self.giver = (g.get("from") or "").strip()
        self.model = " ".join((g.get("model") or "").lower().split())
        self.names = pc.split_list(g.get("names") or "")
        self.skip = pc.split_list(g.get("skip") or "")
        wb = (g.get("wrong_before") or "").strip()
        try:
            self.wrong_before = dt.datetime.strptime(wb, "%Y-%m-%d") if wb else None
        except ValueError:
            raise pc.ConfigError("[handover] wrong_before must be YYYY-MM-DD")
        try:
            self.wait = max(0, int(g.get("wait_minutes") or "10"))
        except ValueError:
            raise pc.ConfigError("[handover] wait_minutes must be a number")
        if not self.giver or not self.model:
            raise pc.ConfigError("[handover] needs from = <user> and model = <camera name inside the photos>")
        self.dates = {}
        if cp.has_section("handover dates"):
            for key, value in cp.items("handover dates"):
                v = value.strip()
                if not (v.lower() == "keep" or SHIFT_RE.match(v) or DAY_RE.match(v)):
                    raise pc.ConfigError("[handover dates] %s = %s: use +1y, -1y, YYYY-MM-DD or keep" % (key, v))
                self.dates[pc.norm_name(key)] = v
        self.redate = []
        if cp.has_section("redate"):
            for key, value in cp.items("redate"):
                m = REDATE_RE.match(value.strip())
                if not m or not int(m.group(1)):
                    raise pc.ConfigError("[redate] %s = %s: use <her folder> = -1y -> <her folder they go to>"
                                         % (key, value))
                self.redate.append((key.strip().strip("/"), int(m.group(1)), m.group(2).strip().strip("/")))
        bb = (g.get("back_before") or "").strip()
        try:
            self.back_before = dt.datetime.strptime(bb, "%Y-%m-%d").date() if bb else None
        except ValueError:
            raise pc.ConfigError("[handover] back_before must be YYYY-MM-DD")


# --------------------------------------------------------------------------
# Synology Photos

class Photos(object):
    """The calls handover needs, for one user."""

    def __init__(self, cfg, user):
        self.api = pc.PhotosApi(cfg.synowebapi, user)
        self.user = user
        self._folders = {}      # path ("/a/b") -> id
        self._root = None

    def me(self):
        return self.api.call("SYNO.Foto.UserInfo", "me", 1).get("id")

    def folder(self, fid):
        data = self.api.call("SYNO.Foto.Browse.Folder", "get", 1, id=fid).get("folder") or {}
        return data.get("name") or "/", data.get("parent")

    def root(self):
        """Id of the Photos root folder (name "/"): up from the folder of one of
        the user's photos; else 0, which the folder list takes as the root."""
        if self._root is None:
            try:
                items = self.api.call("SYNO.Foto.Browse.Item", "list", 1, offset=0, limit=1).get("list") or []
                fid = items[0]["folder_id"] if items and items[0].get("folder_id") is not None else None
            except pc.ApiError:
                fid = None
            if fid is None:
                self._root = 0
            else:
                for _ in range(60):
                    name, parent = self.folder(fid)
                    if name in ("/", "") or parent in (None, 0, fid):
                        break
                    fid = parent
                self._root = fid
            self._folders["/"] = self._root
        return self._root

    def subfolders(self, fid):
        err = None
        for version in (1, 2):
            try:
                return self.api.pages("SYNO.Foto.Browse.Folder", "list", version, 1000, id=fid)
            except pc.ApiError as e:
                err = e
        raise err

    def folder_id(self, rel):
        """Id of the folder rel ("2019-04 X/Olympus") inside Photos, None if not indexed yet."""
        path = "/" + rel.strip("/")
        if path in self._folders:
            return self._folders[path]
        parent = self.root() if path.count("/") == 1 else self.folder_id(os.path.dirname(path).lstrip("/"))
        if parent is None:
            return None
        for f in self.subfolders(parent):
            self._folders["/" + (f.get("name") or "").strip("/")] = f.get("id")
        return self._folders.get(path)

    def item_id(self, rel_file):
        """Id of the photo rel_file inside Photos, None if not indexed yet."""
        fid = self.folder_id(os.path.dirname(rel_file))
        if fid is None:
            return None
        name = os.path.basename(rel_file).lower()
        for it in self.api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, folder_id=fid):
            if str(it.get("filename") or "").lower() == name:
                return it.get("id")
        return None

    def album_items(self, aid):
        return {it.get("id") for it in self.api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, album_id=aid)}

    def add(self, aid, iid, code=None):
        """Add one photo to an album. An album shared with the user is named by its
        share code instead of its id (both together: error 120); each refusal is reported."""
        tries = [("by share code", {"passphrase": code}), ("by id", {"id": aid})] if code else [("by id", {"id": aid})]
        errs = []
        for how, key in tries:
            try:
                self.api.call("SYNO.Foto.Browse.NormalAlbum", "add_item", 1, item=[iid], **key)
                return how
            except pc.ApiError as e:
                errs.append("%s: %s" % (how, str(e).split("failed: ")[-1]))
        raise pc.ApiError("; ".join(errs))

    def remove(self, aid, iid):
        self.api.call("SYNO.Foto.Browse.NormalAlbum", "delete_item", 1, id=aid, item=[iid])

    def take_out(self, aid, iid, code=None):
        """Take one photo out of an album: one shared with the user by its share code, an own one by its id."""
        if code:
            self.api.call("SYNO.Foto.Browse.NormalAlbum", "delete_item", 1, passphrase=code, item=[iid])
        else:
            self.remove(aid, iid)

    def items_of(self, aid, code=None):
        """Item ids in an album: one shared with the user read by its share code, an own one by its id."""
        key = {"passphrase": code} if code else {"album_id": aid}
        return {it.get("id") for it in self.api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, **key)}


def album_map(cfg, user, photos_root):
    """{path: [(album id, name)]} for the photos in the user's own normal albums,
    and {album id: item ids}."""
    p = Photos(cfg, user)
    me = p.me()
    raw, err = None, None
    for version in (2, 1):
        try:
            raw = p.api.pages("SYNO.Foto.Browse.Album", "list", version, 100)
            break
        except pc.ApiError as e:
            err = e
    if raw is None:
        raise err
    folders, out = {}, defaultdict(list)
    for a in raw:
        if a.get("owner_user_id") not in (None, me) or str(a.get("type") or "").lower() == "condition":
            continue
        for it in p.api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, album_id=a.get("id")):
            if it.get("owner_user_id") not in (None, me):
                continue
            fid, fn = it.get("folder_id"), it.get("filename")
            if fid is None or not fn:
                continue
            if fid not in folders:
                folders[fid] = p.folder(fid)[0]
            path = os.path.normpath(os.path.join(photos_root, folders[fid].lstrip("/"), fn))
            out[path].append((a.get("id"), str(a.get("name") or a.get("id"))))
    return out


# --------------------------------------------------------------------------
# Dates

def shift_years(d, n):
    try:
        return d.replace(year=d.year + n)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year + n, day=28)


def rule_for(it, hcfg):
    """The [handover dates] line for the photo: its folder (or a folder above) first, then its event."""
    rel = os.path.dirname(it["rel"])
    while rel:
        r = hcfg.dates.get(pc.norm_name(rel))
        if r:
            return r
        rel = os.path.dirname(rel)
    return None


def file_order_times(items, day_of_item):
    """Times one minute apart from 09:00, in file-number order per folder and day."""
    groups = defaultdict(list)
    for it in items:
        groups[(os.path.dirname(it["rel"]), day_of_item[id(it)])].append(it)
    for (_folder, day), its in groups.items():
        for k, it in enumerate(sorted(its, key=lambda x: os.path.basename(x["rel"]).lower())):
            t = dt.datetime.combine(day, dt.time(9, 0)) + dt.timedelta(minutes=k)
            if t.date() != day:            # more than 900 photos that day: seconds instead
                t = dt.datetime.combine(day, dt.time(9, 0)) + dt.timedelta(seconds=k)
            it["date_new"] = t.strftime("%Y-%m-%d %H:%M:%S")


def plan_dates(items, events, hcfg, cfg):
    """New date (or None) and why, for each photo to hand over."""
    ordered, day_of_item = [], {}
    for it in items:
        it["date_new"], it["date_why"] = None, ""
        old = xc.when(it["date"])
        rule = rule_for(it, hcfg)
        if rule and rule.lower() == "keep":
            continue
        if rule:
            m = SHIFT_RE.match(rule)
            if m and old:
                it["date_new"] = shift_years(old, int(m.group(1))).strftime("%Y-%m-%d %H:%M:%S")
                it["date_why"] = "[handover dates] %s" % rule
            elif not m:
                y, mo, d = (int(x) for x in DAY_RE.match(rule).groups())
                day_of_item[id(it)] = dt.date(y, mo, d)
                ordered.append(it)
                it["date_why"] = "[handover dates] %s, times in file-number order" % rule
            continue
        if not hcfg.wrong_before or (old and old >= hcfg.wrong_before):
            continue
        fd = pc.folder_date(it["event"])
        if not fd or fd[0] == "years":
            it["date_why"] = "camera date wrong, but the folder name has no single date: left as it is"
            continue
        kind, y, _, mo, d = fd
        known = sorted(x for x in events.get(it["event"], [])
                       if x.year == y and (kind != "month" or x.month == mo) and (kind != "day" or x.day == d))
        if kind == "day":
            day = dt.date(y, mo, d)
        elif known:
            day = known[0]
        elif kind == "month":
            day = dt.date(y, mo, 1)
        elif cfg.year_only_date:
            day = dt.date(y, cfg.year_only_date[0], cfg.year_only_date[1])
        else:
            it["date_why"] = "camera date wrong; the folder has only a year (year_only_date = skip): left"
            continue
        day_of_item[id(it)] = day
        ordered.append(it)
        it["date_why"] = "camera date before %s: %s, times in file-number order" % (
            hcfg.wrong_before.date().isoformat(),
            "earliest real date in the folder" if known and kind != "day" else "date of the folder")
    file_order_times(ordered, day_of_item)


# --------------------------------------------------------------------------
# Context

class Side(object):
    pass


def sides(args, cfg, hcfg):
    rec = Side()
    ctx = pc.setup(args, cfg)
    rec.user, rec.pw, rec.home, rec.photos = args.user, ctx.pw, ctx.home, ctx.photos
    giv = Side()
    giv.user = hcfg.giver
    giv.pw, giv.home, giv.photos = xc.home_of(hcfg.giver)
    if giv.home == rec.home:
        raise pc.ConfigError("from = %s is the same user" % hcfg.giver)
    giv.work = os.path.join(giv.home, cfg.work_folder, WORK_SUB)
    rec.work = os.path.join(rec.home, cfg.work_folder, WORK_SUB)
    return rec, giv


# --------------------------------------------------------------------------
# scan

def cmd_scan(args, cfg, hcfg):
    t0 = time.time()
    rec, giv = sides(args, cfg, hcfg)
    skip = [os.path.join(giv.photos, s) for s in hcfg.skip]
    cache = pc.Cache(os.path.join(giv.home, cfg.work_folder, "cache.json"))   # read only, never saved
    files = []
    for path, st in pc.walk_files(giv.photos, skip):
        if pc.kind_of(os.path.splitext(path)[1][1:].lower()) == "photo":
            files.append((path, cache.lookup(path, st)))
    by_dir = defaultdict(list)
    for path, r in files:
        by_dir[os.path.dirname(path)].append((path, r))
    camera_dirs = {d for d, fs in by_dir.items() if any(r.get("model") == hcfg.model for _, r in fs)}
    items, events, others = [], defaultdict(list), defaultdict(list)
    for path, r in files:
        rel = os.path.relpath(path, giv.photos)
        event = rel.split("/")[0] if "/" in rel else ""
        mine = r.get("model") == hcfg.model or (
            not r.get("model") and os.path.dirname(path) in camera_dirs
            and any(fnmatch.fnmatch(os.path.basename(path).lower(), n.lower()) for n in hcfg.names))
        d = xc.when(r.get("d"))
        reliable = d and r.get("ds") in ("exif", "meta") and not (
            mine and hcfg.wrong_before and d < hcfg.wrong_before) and not (mine and not r.get("model"))
        if event and reliable:
            events[event].append(d.date())
            if not mine:
                others[event].append(d.date())
        if mine and event:
            items.append({"src": path, "rel": rel, "event": event, "size": r["s"], "mtime": r["m"],
                          "date": r.get("d", ""), "named": not r.get("model"),
                          "dest": os.path.join(rec.photos, rel)})
    plan_dates(items, events, hcfg, cfg)
    pc.log("%s: %d photos read, %d from the camera (%s) in %d events" % (
        giv.user, len(files), len(items), hcfg.model, len({i["event"] for i in items})))
    # albums: his own; which of them her copies can go into
    album_note = ""
    try:
        amap = album_map(cfg, giv.user, giv.photos)
        every, _, _ = pc.load_albums(cfg, giv.user, giv.photos)
        shared = {a.get("id"): a.get("passphrase") for a in pc.PhotosApi(cfg.synowebapi, rec.user).pages(
            "SYNO.Foto.Sharing.Misc", "list_shared_with_me_album", 1, 100)}
        albums_ok = True
    except pc.ApiError as e:
        amap, every, shared, albums_ok = {}, {}, {}, False
        album_note = "albums could NOT be read (%s): apply will refuse to run" % e
        pc.log(album_note)
    for it in items:
        it["albums"] = [{"id": aid, "name": name, "shared": aid in shared, "code": shared.get(aid) or ""}
                        for aid, name in amap.get(it["src"], [])]
        own = {a["name"] for a in it["albums"]}
        it["foreign"] = [n for n in every.get(it["src"], []) if n not in own]
        if os.path.lexists(it["dest"]):
            it["exists"] = True
    plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"),
            "receiver": rec.user, "giver": giv.user, "model": hcfg.model, "albums_ok": albums_ok,
            "items": items}
    report = build_report(plan, others, giv, rec, album_note, time.time() - t0)
    with pc.AsUser(giv.pw):
        os.makedirs(giv.work, exist_ok=True)
        with open(os.path.join(giv.work, PLAN), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
        with open(os.path.join(giv.work, "report.html"), "w", encoding="utf-8") as f:
            f.write(report)
        n_alb = sum(1 for i in items if i["albums"])
        n_date = sum(1 for i in items if i["date_new"])
        pc.log("to hand over: %d photos (%d with a new date, %d in %s's albums)" % (
            len(items), n_date, n_alb, giv.user))
        for name, its in sorted(album_groups(items).items()):
            ok = all(a["shared"] for i in its for a in i["albums"] if a["name"] == name)
            pc.log("  album %s: %d photos%s" % (name, len(its), "" if ok else " - NOT shared with %s" % rec.user))
        pc.log("report: %s" % os.path.join(giv.work, "report.html"))
        write_log(giv)
    return 0


def album_groups(items):
    out = defaultdict(list)
    for it in items:
        for a in it["albums"]:
            out[a["name"]].append(it)
    return out


def write_log(giv):
    try:
        with open(os.path.join(giv.work, "handover.log"), "a", encoding="utf-8") as f:
            f.write("\n".join(pc.LOG_LINES) + "\n")
    except OSError:
        pass


def year_shift(cam, other, slack=7):
    """Whole years by which the camera's dates are off from his other photos in
    the same folder: only if the two date ranges don't meet as they are, and do
    meet (give or take slack days) after shifting by that many years."""
    a0, a1 = dt.date.fromisoformat(min(cam)), dt.date.fromisoformat(max(cam))
    b0, b1 = dt.date.fromisoformat(min(other)), dt.date.fromisoformat(max(other))
    pad = dt.timedelta(days=slack)

    def meets(lo, hi):
        return lo <= b1 + pad and hi >= b0 - pad
    if meets(a0, a1):
        return 0
    for n in sorted(range(-15, 16), key=abs):
        if n and meets(shift_years(dt.datetime.combine(a0, dt.time()), n).date(),
                       shift_years(dt.datetime.combine(a1, dt.time()), n).date()):
            return n
    return 0


def span(days):
    days = sorted(days)
    if not days:
        return ""
    return days[0] if days[0] == days[-1] else "%s to %s" % (days[0], days[-1])


def build_report(plan, others, giv, rec, album_note, seconds):
    e = html.escape
    items = plan["items"]
    parts = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             '<title>Handover</title><style>%s</style></head><body><main>' % pc.CSS]
    parts.append("<h1>Handover: %s's camera photos from %s's folders</h1>" % (e(rec.user), e(giv.user)))
    parts.append('<p class="muted">%s · camera: %s · %d min · read-only, nothing was changed.</p>' % (
        e(plan["created"].replace("T", " ")), e(plan["model"]), round(seconds / 60.0)))
    if album_note:
        parts.append('<div class="warn">%s</div>' % e(album_note))
    n_date = sum(1 for i in items if i["date_new"])
    parts.append("<p><b>%d photos</b> in %d folders go to %s's Photos, into folders of the same names. "
                 "<b>%d</b> get a new date. %d are in your albums.</p>" % (
                     len(items), len({os.path.dirname(i["rel"]) for i in items}), e(rec.user), n_date,
                     sum(1 for i in items if i["albums"])))
    groups = album_groups(items)
    if groups:
        parts.append("<h2>Albums</h2><p class=\"muted\">Her copy is added to these albums before your copy leaves. "
                     "She must be allowed to add photos to the album (as on an album she already adds to).</p>"
                     '<div class="wide"><table class="vids"><tr><th>Album</th><th>Photos</th><th>Shared with %s</th>'
                     '</tr>' % e(rec.user))
        for name, its in sorted(groups.items()):
            ok = all(a["shared"] for i in its for a in i["albums"] if a["name"] == name)
            parts.append('<tr><td class="f">%s</td><td class="n">%d</td><td>%s</td></tr>' % (
                e(name), len(its), "yes" if ok else "<b>no: your copies stay</b>"))
        parts.append("</table></div>")
    foreign = [i for i in items if i.get("foreign")]
    if foreign:
        parts.append("<p><b>%d photos</b> are also in albums others shared with you (%s): your copies of those "
                     "stay where they are.</p>" % (len(foreign), e(", ".join(sorted({n for i in foreign
                                                                                    for n in i["foreign"]})))))
    parts.append("<h2>Folders</h2>")
    parts.append('<div class="wide"><table class="vids"><tr><th>Folder (yours and hers)</th><th>Photos</th>'
                 '<th>Camera dates</th><th>Your other photos there</th><th>Date change</th></tr>')
    folders = OrderedDict()
    for it in sorted(items, key=lambda x: x["rel"]):
        folders.setdefault(os.path.dirname(it["rel"]), []).append(it)
    hints = []
    for folder, its in folders.items():
        cam = [i["date"][:10] for i in its if i["date"]]
        other = sorted(d.isoformat() for d in others.get(its[0]["event"], []))
        changes = OrderedDict()
        for i in its:
            if i["date_new"]:
                changes.setdefault("%s → %s (%s)" % (i["date"][:10], i["date_new"][:10], i["date_why"]), 0)
                changes["%s → %s (%s)" % (i["date"][:10], i["date_new"][:10], i["date_why"])] += 1
            elif i["date_why"]:
                changes.setdefault(i["date_why"], 0)
                changes[i["date_why"]] += 1
        text = "; ".join("%d × %s" % (n, c) for c, n in changes.items())
        if cam and other and not any(i["date_new"] for i in its):
            n = year_shift(cam, other)
            if n:
                hints.append("%s = %+dy" % (folder if folder != its[0]["event"] else its[0]["event"], n))
        parts.append('<tr><td class="f">%s</td><td class="n">%d</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
            e(folder), len(its), e(span(cam)), e(span(other)), e(text)))
    parts.append("</table></div>")
    if hints:
        parts.append("<h2>Camera dates a year or more off</h2><p>In these folders the camera's dates and your other "
                     "photos' dates are a year or more apart (the camera's clock set wrong). To correct them, add "
                     "under <code>[handover dates]</code> in the settings and run scan again:</p><pre>%s</pre>"
                     % e("\n".join(hints)))
    parts.append("<h2>Next step</h2><p><code>apply --test</code> takes one photo that is in an album through all "
                 "steps: check it in %s's Photos, in the album, and that your copy is in "
                 "<code>PhotoCleanup/Handover/holding</code>. Then <code>apply</code>. <code>undo</code> reverses "
                 "the last apply.</p>" % e(rec.user))
    parts.append("</main></body></html>")
    return "".join(parts)


# --------------------------------------------------------------------------
# apply

def copy_photo(it, rec, journal):
    """Step 1: her copy, with the new date if there is one. True when it is there and right."""
    src, dest = it["src"], it["dest"]
    if os.path.lexists(dest):
        h = xc.image_hash(src)
        same = (xc.image_hash(dest) == h) if h else (pc.file_sha1(dest) == pc.file_sha1(src))
        if not same:
            raise OSError("a different file named %s is already in %s's folder" % (os.path.basename(dest), rec.user))
        if it["date_new"] and pc.written_date(dest)[0] != it["date_new"]:
            raise OSError("her copy is there, but without the new date")
        return False    # done by an earlier run
    h = xc.image_hash(src)                # read as root, written with her rights
    sha = pc.file_sha1(src) if not h and not it["date_new"] else None
    with open(src, "rb") as fi:
        with pc.AsUser(rec.pw):
            pc.makedirs_logged(os.path.dirname(dest), journal, rec.photos)
            tmp = os.path.join(os.path.dirname(dest), ".handover-%s" % os.path.basename(dest))
            with open(tmp, "wb") as fo:
                shutil.copyfileobj(fi, fo, 1 << 20)
                fo.flush()
                os.fsync(fo.fileno())
            try:
                if it["date_new"]:
                    write_date(tmp, it["date_new"])
                os.utime(tmp, (it["mtime"], it["mtime"]))     # the file's own time stays as his
                if h and xc.image_hash(tmp) != h:
                    raise OSError("the copy's picture differs from the original")
                if sha and pc.file_sha1(tmp) != sha:
                    raise OSError("the copy differs from the original")
                os.rename(tmp, dest)
            except Exception:
                os.remove(tmp)
                raise
            journal.write(op="copy", dest=dest, src=src)
    return True


def write_date(path, new_date):
    how, what = pc.plan_file_change(path, new_date)
    with open(path, "r+b") as f:
        if how == "patch":
            for off, _old, new in what:
                f.seek(off)
                f.write(new)
        elif how == "append":
            blob, new_ifd0, e = what
            f.seek(0, 2)
            f.write(blob)
            f.seek(4)
            f.write(pc.struct.pack(e + "I", new_ifd0))
        else:
            f.write(what)
            f.truncate()
        f.flush()
        os.fsync(f.fileno())
    if pc.written_date(path)[0] != new_date:
        raise OSError("the new date could not be written")


def cmd_apply(args, cfg, hcfg):
    rec, giv = sides(args, cfg, hcfg)
    with pc.AsUser(giv.pw):
        try:
            with open(os.path.join(giv.work, PLAN), encoding="utf-8") as f:
                plan = json.load(f)
        except (OSError, ValueError):
            raise pc.ConfigError("no plan: run scan first")
        lock = pc.Lock(os.path.join(giv.work, ".lock"))
        lock.__enter__()
        journal = pc.Journal(giv.work)
    try:
        return apply_inner(args, cfg, hcfg, plan, rec, giv, journal)
    finally:
        journal.close()
        with pc.AsUser(giv.pw):
            if journal.count == 0:
                os.remove(journal.path)
            write_log(giv)
            lock.__exit__()


def apply_inner(args, cfg, hcfg, plan, rec, giv, journal):
    if plan.get("receiver") != rec.user or plan.get("giver") != giv.user:
        raise pc.ConfigError("the plan was made for other users: run scan again")
    if plan.get("version") != VERSION:
        raise pc.ConfigError("the plan was made by handover %s, this is %s: run scan again" % (
            plan.get("version"), VERSION))
    if not plan.get("albums_ok"):
        raise pc.ConfigError("the scan could not read the albums: run scan again")
    items = plan["items"]
    if args.test:
        # one photo of the album with the most photos (the one she most likely adds to already)
        size = defaultdict(int)
        for i in items:
            for a in i["albums"]:
                size[a["id"]] += 1
        cand = [i for i in items if i["albums"] and all(a["shared"] for a in i["albums"]) and not i.get("foreign")]
        cand.sort(key=lambda i: (-max(size[a["id"]] for a in i["albums"]), i["rel"]))
        items = cand[:1] or items[:1]
    holding = os.path.join(giv.work, "holding", journal.run_id)
    pc.log("apply%s: %d photos from the scan of %s" % (" --test" if args.test else "", len(items), plan["created"]))
    done = defaultdict(int)
    left = []
    # step 1: her copies
    ready = []
    for it in items:
        if not pc.unchanged(it["src"], it["size"], it["mtime"]):
            if not os.path.lexists(it["src"]) and os.path.lexists(it["dest"]):
                done["already handed over"] += 1
            else:
                left.append((it, "your copy changed or is gone since the scan"))
            continue
        if it.get("foreign"):
            left.append((it, "also in an album shared with you (%s): left as it is" % ", ".join(it["foreign"])))
            continue
        closed = [a["name"] for a in it["albums"] if not a["shared"]]
        if closed:
            left.append((it, "album %s is not shared with %s: left as it is" % (", ".join(closed), rec.user)))
            continue
        try:
            if copy_photo(it, rec, journal):
                done["copied"] += 1
                if it["date_new"]:
                    done["with a new date"] += 1
            ready.append(it)
        except OSError as err:
            left.append((it, "copy: %s" % err))
    # step 2: her copies into his albums
    album_items = [it for it in ready if it["albums"]]
    in_albums = set()
    if album_items:
        her = Photos(cfg, rec.user)
        his = Photos(cfg, giv.user)
        deadline = time.time() + hcfg.wait * 60
        pending = list(album_items)
        found = {}
        while pending:
            still = []
            for it in pending:
                try:
                    iid = her.item_id(os.path.relpath(it["dest"], rec.photos))
                except pc.ApiError as err:
                    iid = None
                    pc.log("  lookup %s: %s" % (it["rel"], err))
                if iid is None:
                    still.append(it)
                else:
                    found[it["src"]] = iid
            pending = still
            if not pending or time.time() > deadline:
                break
            her._folders = {"/": her._root} if her._root else {}
            time.sleep(15)
        for it in pending:
            left.append((it, "not indexed by Synology Photos yet (waited %d min): run apply again later" % hcfg.wait))
        present, failed, worked = {}, {}, {}
        for it in album_items:
            for a in it["albums"]:
                if a["shared"] and a["id"] not in present:
                    present[a["id"]] = his.album_items(a["id"])
        for it in album_items:
            iid = found.get(it["src"])
            if iid is None:
                continue
            for a in it["albums"]:
                if not a["shared"] or iid in present[a["id"]] or a["id"] in failed:
                    continue
                try:
                    how = her.add(a["id"], iid, a.get("code"))
                    journal.write(op="album", album=a["id"], name=a["name"], item=iid, src=it["src"])
                    done["added to albums"] += 1
                    if a["id"] not in worked:
                        worked[a["id"]] = how
                        pc.log("  album %s: %s adds to it %s" % (a["name"], rec.user, how))
                except pc.ApiError as err:
                    failed[a["id"]] = str(err)
                    pc.log("  album %s: add_item refused (%s)" % (a["name"], err))
        for aid in present:
            present[aid] = his.album_items(aid)
        for it in album_items:
            iid = found.get(it["src"])
            if iid is None:
                continue
            ok = True
            for a in it["albums"]:
                if not a["shared"]:
                    ok = False
                    left.append((it, "album %s is not shared with %s" % (a["name"], rec.user)))
                elif iid not in present[a["id"]]:
                    ok = False
                    left.append((it, "album %s: %s can't add to it (%s); in Synology Photos, the album's "
                                 "sharing must let %s add photos" % (
                                     a["name"], rec.user, failed.get(a["id"], "not in the album after adding"),
                                     rec.user)))
            if ok:
                in_albums.add(it["src"])
    # step 3: his copies to his holding folder
    with pc.AsUser(giv.pw):
        for it in ready:
            if it["albums"] and it["src"] not in in_albums:
                continue
            dst = os.path.join(holding, "removed", os.path.relpath(it["src"], giv.home))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                pc.move(it["src"], dst)
                journal.write(op="move", src=it["src"], dst=dst)
                done["handed over"] += 1
            except OSError as err:
                left.append((it, "moving your copy: %s" % err))
        # his folders that are empty now (e.g. an Olympus subfolder, or a whole event): to the holding
        # folder as well, the topmost empty one in one go
        tops = set()
        for d in {os.path.dirname(o["src"]) for o in journal_moves(journal)}:
            if not (pc.inside(d, giv.photos) and d != giv.photos and empty_tree(d)):
                continue
            while os.path.dirname(d) != giv.photos and empty_tree(os.path.dirname(d)):
                d = os.path.dirname(d)
            tops.add(d)
        for d in sorted(tops):
            if any(t != d and pc.inside(d, t) for t in tops):
                continue
            dst = os.path.join(holding, "emptied", os.path.relpath(d, giv.home))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                pc.move(d, dst)
                journal.write(op="move", src=d, dst=dst)
                done["empty folders"] += 1
            except OSError as err:
                pc.log("  note: %s is empty, but could not be moved (%s)" % (d, err))
    pc.log("done: %s" % (", ".join("%d %s" % (n, k) for k, n in done.items()) or "nothing changed"))
    reasons = defaultdict(int)
    for it, why in left:
        reasons[why] += 1
    for why, n in sorted(reasons.items()):
        pc.log("  kept (your copy stays): %d × %s" % (n, why))
    for it, why in left[:30]:
        pc.log("    %s: %s" % (it["rel"], why))
    if args.test:
        for it in items:
            pc.log("test: %s -> %s%s" % (it["rel"], os.path.relpath(it["dest"], rec.home),
                                         (" (albums: %s)" % ", ".join(a["name"] for a in it["albums"]))
                                         if it["albums"] else ""))
    return 0


def empty_tree(d):
    """True if no file is left in d or below (Synology's @eaDir thumbnails don't count)."""
    if not os.path.isdir(d):
        return False
    for _root, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if x != "@eaDir"]
        if files:
            return False
    return True


def journal_moves(journal):
    """The moves this run wrote to its journal so far."""
    try:
        with open(journal.path, encoding="utf-8") as f:
            return [o for o in (json.loads(x) for x in f if x.strip()) if o.get("op") == "move"]
    except (OSError, ValueError):
        return []


# --------------------------------------------------------------------------
# undo

def cmd_undo(args, cfg, hcfg):
    """Reverses the last apply. A photo that left Synology Photos lost its albums,
    so after his copy is back it is added to its albums again (once indexed),
    and only then is her copy taken out of them."""
    rec, giv = sides(args, cfg, hcfg)
    with pc.AsUser(giv.pw):
        journals = sorted(pc.glob.glob(os.path.join(giv.work, "journal-*.jsonl")), key=pc.journal_order)
        if not journals:
            pc.log("nothing to undo")
            return 0
        path = journals[-1]
        with open(path, encoding="utf-8") as f:
            ops = [json.loads(line) for line in f if line.strip()]
    run_id = os.path.basename(path)[len("journal-"):-len(".jsonl")]
    if ops and ops[0].get("op") == "handback":
        return undo_handback(path, ops, run_id, rec, giv)
    if ops and ops[0].get("op") == "redate":
        return undo_redate(path, ops, run_id, cfg, hcfg, rec, giv)
    pc.log("undo %s: %d steps" % (os.path.basename(path), len(ops)))
    problems = []
    moved_back = set()
    # 1. his copies back into his folders
    with pc.AsUser(giv.pw):
        for op in reversed([o for o in ops if o["op"] == "move"]):
            try:
                if os.path.lexists(op["dst"]) and not os.path.lexists(op["src"]):
                    os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
                    pc.move(op["dst"], op["src"])
                    moved_back.add(op["src"])
                else:
                    problems.append("can't move back %s" % op["dst"])
            except OSError as err:
                problems.append("moving back %s: %s" % (op["src"], err))
    # 2. his copies into their albums again, then her copies out of them
    albums = [o for o in ops if o["op"] == "album"]
    keep_hers = set()
    if albums:
        his = Photos(cfg, giv.user)
        deadline = time.time() + hcfg.wait * 60
        want = {o["src"] for o in albums if o["src"] in moved_back}
        ids = {}
        while True:
            for src in sorted(want - set(ids)):
                try:
                    iid = his.item_id(os.path.relpath(src, giv.photos))
                except pc.ApiError:
                    iid = None
                if iid is not None:
                    ids[src] = iid
            if not (want - set(ids)) or time.time() > deadline:
                break
            his._folders = {"/": his._root} if his._root else {}
            time.sleep(15)
        for o in albums:
            src = o["src"]
            try:
                if src in moved_back:
                    if src not in ids:
                        raise pc.ApiError("your copy is back but not indexed yet")
                    if ids[src] not in his.album_items(o["album"]):
                        his.add(o["album"], ids[src])
                his.remove(o["album"], o["item"])
            except pc.ApiError as err:
                keep_hers.add(o["item"])
                problems.append("album %s, %s: %s; her copy stays in the album" % (
                    o.get("name"), os.path.basename(src), err))
    # 3. her copies to her holding folder (not those still needed in an album), her new folders
    keep_paths = {o["src"] for o in albums if o["item"] in keep_hers}
    with pc.AsUser(rec.pw):
        for op in reversed(ops):
            try:
                if op["op"] == "copy":
                    src = next((o["src"] for o in albums if o.get("dest") == op["dest"]), None)
                    if op.get("src") in keep_paths or src in keep_paths:
                        continue
                    dst = os.path.join(rec.work, "holding", run_id, os.path.relpath(op["dest"], rec.home))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    pc.move(op["dest"], dst)
                elif op["op"] == "mkdir":
                    d = op["path"]
                    if os.path.isdir(d):
                        rest = os.listdir(d)
                        if rest == ["@eaDir"]:
                            shutil.rmtree(os.path.join(d, "@eaDir"), ignore_errors=True)
                            rest = os.listdir(d)
                        if not rest:
                            os.rmdir(d)
            except OSError as err:
                problems.append("%s: %s" % (op["op"], err))
    for p in problems:
        pc.log("  problem: %s" % p)
    with pc.AsUser(giv.pw):
        if not problems:
            os.replace(path, path[:-len(".jsonl")] + ".undone")
            run_holding = os.path.join(giv.work, "holding", run_id)
            for d, _dirs, _files in os.walk(run_holding, topdown=False) if os.path.isdir(run_holding) else ():
                if not os.listdir(d):
                    os.rmdir(d)
        write_log(giv)
    pc.log("undo finished%s" % ("" if not problems else " with %d problems (see above); the journal is kept, "
                                "run undo again later" % len(problems)))
    return 1 if problems else 0


# --------------------------------------------------------------------------
# handback: photos of events before back_before go back to the giver's folders

BACKPLAN = "handback.json"


def folder_bounds(name):
    """(first day, last day) the folder's name stands for, or None."""
    fd = pc.folder_date(name)
    if not fd:
        return None
    kind, y, y2, mo, d = fd
    if kind == "years":
        return dt.date(y, 1, 1), dt.date(y2, 12, 31)
    if kind == "year":
        return dt.date(y, 1, 1), dt.date(y, 12, 31)
    if kind == "month":
        return dt.date(y, mo, 1), dt.date(y, mo, calendar.monthrange(y, mo)[1])
    return dt.date(y, mo, d), dt.date(y, mo, d)


def handed_over(giv):
    """{her copy: his original path} from the journals of the applies (not undone, not handbacks)."""
    out = {}
    with pc.AsUser(giv.pw):
        for path in sorted(pc.glob.glob(os.path.join(giv.work, "journal-*.jsonl")), key=pc.journal_order):
            with open(path, encoding="utf-8") as f:
                ops = [json.loads(line) for line in f if line.strip()]
            if ops and ops[0].get("op") in ("handback", "redate"):
                continue
            for op in ops:
                if op.get("op") == "copy":
                    out[op["dest"]] = op["src"]
    return out


def cmd_handback(args, cfg, hcfg):
    if not hcfg.back_before:
        raise pc.ConfigError("[handover] back_before = YYYY-MM-DD is missing in the settings")
    rec, giv = sides(args, cfg, hcfg)
    if args.check:
        return handback_check(args, cfg, hcfg, rec, giv)
    with pc.AsUser(giv.pw):
        try:
            with open(os.path.join(giv.work, BACKPLAN), encoding="utf-8") as f:
                plan = json.load(f)
        except (OSError, ValueError):
            raise pc.ConfigError("no check yet: run handback --check first")
        lock = pc.Lock(os.path.join(giv.work, ".lock"))
        lock.__enter__()
        journal = pc.Journal(giv.work)
        journal.write(op="handback", before=hcfg.back_before.isoformat())
    try:
        return handback_apply(args, plan, hcfg, rec, giv, journal)
    finally:
        journal.close()
        with pc.AsUser(giv.pw):
            if journal.count <= 1:                       # only the header: nothing to undo
                os.remove(journal.path)
            write_log(giv)
            lock.__exit__()


def handback_check(args, cfg, hcfg, rec, giv):
    t0 = time.time()
    cut = hcfg.back_before
    pairs = handed_over(giv)
    pc.log("handed over earlier (journals): %d photos" % len(pairs))
    albums, album_note = {}, ""
    try:
        albums, n_albums, _ = pc.load_albums(cfg, rec.user, rec.photos)
        albums_ok = True
        pc.log("%d albums of %s checked, %d of her photos in them" % (n_albums, rec.user, len(albums)))
    except pc.ApiError as e:
        albums_ok = False
        album_note = "albums of %s could NOT be checked (%s): handback will refuse to run" % (rec.user, e)
        pc.log(album_note)
    cache = pc.Cache(os.path.join(rec.home, cfg.work_folder, "cache.json"))      # read only, never saved
    items = []
    for hers, his in sorted(pairs.items(), key=lambda x: x[1]):
        rel = os.path.relpath(his, giv.photos)
        event = rel.split("/")[0]
        b = folder_bounds(event)
        if b is None:
            side, why = "decide", "the folder name has no date"
        elif b[1] < cut:
            side, why = "back", ""
        elif b[0] >= cut:
            side, why = "stays", ""
        else:
            side, why = "decide", "the folder's dates (%s to %s) span %s" % (b[0], b[1], cut)
        it = {"hers": hers, "his": his, "rel": rel, "event": event, "side": side, "why": why, "date": ""}
        try:
            st = os.lstat(hers)
            it["size"], it["mtime"] = st.st_size, int(st.st_mtime)
            it["date"] = cache.lookup(hers, st).get("d") or ""
        except OSError:
            it["gone"] = True
        if side == "back":
            if it.get("gone"):
                it["side"], it["why"] = ("done", "already back") if os.path.lexists(his) else \
                    ("decide", "her copy is gone")
            elif albums.get(hers):
                it["side"], it["why"] = "decide", "her copy is in album %s" % ", ".join(albums[hers][:3])
            elif os.path.lexists(his):
                it["side"], it["why"] = "decide", "a file of that name is in your folder again"
        d = xc.when(it["date"])
        if d and it["side"] == "back" and d.date() >= cut:
            it["side"], it["why"] = "decide", "photo dated %s, its folder before %s" % (d.date().isoformat(), cut)
        elif d and it["side"] == "stays" and d.date() < cut:
            it["note"] = "photo dated %s, its folder from %s on: stays" % (d.date().isoformat(), cut)
        items.append(it)
    plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"),
            "receiver": rec.user, "giver": giv.user, "before": cut.isoformat(), "albums_ok": albums_ok,
            "items": items}
    n = defaultdict(int)
    for it in items:
        n[it["side"]] += 1
    with pc.AsUser(giv.pw):
        os.makedirs(giv.work, exist_ok=True)
        with open(os.path.join(giv.work, BACKPLAN), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
        with open(os.path.join(giv.work, "handback.html"), "w", encoding="utf-8") as f:
            f.write(handback_report(plan, rec, giv, album_note, time.time() - t0))
        pc.log("events before %s: %d photos back to %s's folders; %d stay with %s; %d to decide by hand%s" % (
            cut, n["back"], giv.user, n["stays"], rec.user, n["decide"],
            "; %d already back" % n["done"] if n["done"] else ""))
        per = OrderedDict()
        for it in sorted(items, key=lambda x: (x["event"], x["side"], x["why"])):
            per.setdefault((it["event"], it["side"], it["why"]), []).append(it)
        for (event, side, why), its in per.items():
            if side in ("back", "decide"):
                pc.log("  %-6s %4d  %s%s" % (side, len(its), event, (" (%s)" % why) if why else ""))
        flagged = [it for it in items if it.get("note")]
        if flagged:
            pc.log("  staying with %s, but dated before %s: %d (see the report)" % (rec.user, cut, len(flagged)))
        pc.log("report: %s" % os.path.join(giv.work, "handback.html"))
        write_log(giv)
    return 0


def handback_report(plan, rec, giv, album_note, seconds):
    e = html.escape
    items = plan["items"]
    parts = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             '<title>Handback</title><style>%s</style></head><body><main>' % pc.CSS]
    parts.append("<h1>Handback: photos of events before %s</h1>" % e(plan["before"]))
    parts.append('<p class="muted">%s · %d s · read-only, nothing was changed.</p>' % (
        e(plan["created"].replace("T", " ")), round(seconds)))
    if album_note:
        parts.append('<div class="warn">%s</div>' % e(album_note))
    text = {"back": "back to %s's folder" % giv.user, "stays": "stays with %s" % rec.user,
            "decide": "decide by hand", "done": "already back"}
    parts.append('<div class="wide"><table class="vids"><tr><th>Event folder</th><th>Photos</th><th>What happens</th>'
                 '<th>Photo dates now</th><th>Notes</th></tr>')
    per = OrderedDict()
    for it in sorted(items, key=lambda x: (x["event"], x["side"], x["why"])):
        per.setdefault((it["event"], it["side"], it["why"]), []).append(it)
    for (event, side, _why), its in per.items():
        dates = sorted(x["date"][:10] for x in its if x["date"])
        notes = sorted({x["why"] for x in its if x["why"]} | {"%d × dated before" % sum(1 for y in its if y.get("note"))
                                                            for x in its if x.get("note")})
        parts.append('<tr><td class="f">%s</td><td class="n">%d</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
            e(event), len(its), e(text[side]), e("%s – %s" % (dates[0], dates[-1]) if dates else ""),
            e("; ".join(notes))))
    parts.append("</table></div>")
    flagged = [it for it in items if it.get("note")]
    if flagged:
        parts.append("<h2>Staying, but dated before (%d)</h2><p class=\"muted\">Their folder is dated from %s on, "
                     "so they stay; the photo's own date is earlier.</p><ul class=\"files\">%s</ul>" % (
                         len(flagged), e(plan["before"]), "".join("<li>%s: %s</li>" % (e(it["rel"]), e(it["note"]))
                                                                 for it in flagged[:300])))
    parts.append("<h2>Next step</h2><p><code>handback --test</code> moves one photo back: check it in your folder "
                 "and that %s's copy is in her <code>PhotoCleanup/Handover/holding</code>. Then "
                 "<code>handback</code>. <code>undo</code> reverses the last handback.</p>" % e(rec.user))
    parts.append("</main></body></html>")
    return "".join(parts)


def handback_apply(args, plan, hcfg, rec, giv, journal):
    if plan.get("receiver") != rec.user or plan.get("giver") != giv.user:
        raise pc.ConfigError("the check was made for other users: run handback --check again")
    if plan.get("version") != VERSION or plan.get("before") != hcfg.back_before.isoformat():
        raise pc.ConfigError("the check was made by another version or for another day: run handback --check again")
    if not plan.get("albums_ok"):
        raise pc.ConfigError("the check could not read the albums: run handback --check again")
    items = [it for it in plan["items"] if it["side"] == "back"]
    if args.test:
        items = items[:1]
    run_id = journal.run_id
    pc.log("handback%s: %d photos from the check of %s" % (" --test" if args.test else "", len(items), plan["created"]))
    done, problems = defaultdict(int), []
    for it in items:
        hers, his = it["hers"], it["his"]
        try:
            if not pc.unchanged(hers, it["size"], it["mtime"]):
                if not os.path.lexists(hers) and os.path.lexists(his):
                    done["already back"] += 1
                else:
                    problems.append((it, "her copy changed or is gone since the check"))
                continue
            if os.path.lexists(his):
                problems.append((it, "a file of that name is in your folder again"))
                continue
            sha = pc.file_sha1(hers)                   # read as root
            st = os.stat(hers)
            with open(hers, "rb") as fi:
                with pc.AsUser(giv.pw):
                    pc.makedirs_logged(os.path.dirname(his), journal, giv.photos)
                    tmp = os.path.join(os.path.dirname(his), ".handback-%s" % os.path.basename(his))
                    try:
                        with open(tmp, "wb") as fo:
                            shutil.copyfileobj(fi, fo, 1 << 20)
                            fo.flush()
                            os.fsync(fo.fileno())
                        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
                        if pc.file_sha1(tmp) != sha:
                            raise OSError("the copy differs from hers")
                        os.rename(tmp, his)
                    except Exception:
                        if os.path.lexists(tmp):
                            os.remove(tmp)
                        raise
            journal.write(op="backcopy", src=hers, dest=his)
            dst = os.path.join(rec.work, "holding", run_id, "returned", os.path.relpath(hers, rec.home))
            with pc.AsUser(rec.pw):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                pc.move(hers, dst)
            journal.write(op="backmove", src=hers, dst=dst)
            done["back in your folders"] += 1
            if args.test:
                pc.log("  test: %s -> %s" % (os.path.relpath(hers, rec.home), os.path.relpath(his, giv.home)))
        except OSError as err:
            problems.append((it, str(err)))
    # her folders left without files: the topmost one to her holding folder as well
    if not args.test:
        tops = set()
        for d in {os.path.dirname(it["hers"]) for it in items if not os.path.lexists(it["hers"])}:
            if not (pc.inside(d, rec.photos) and d != rec.photos and empty_tree(d)):
                continue
            while os.path.dirname(d) != rec.photos and empty_tree(os.path.dirname(d)):
                d = os.path.dirname(d)
            tops.add(d)
        for d in sorted(tops):
            if any(t != d and pc.inside(d, t) for t in tops):
                continue
            dst = os.path.join(rec.work, "holding", run_id, "emptied", os.path.relpath(d, rec.home))
            try:
                with pc.AsUser(rec.pw):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    pc.move(d, dst)
                journal.write(op="backmove", src=d, dst=dst)
                done["empty folders of hers"] += 1
            except OSError as err:
                pc.log("  note: %s is empty, but could not be moved (%s)" % (d, err))
    pc.log("done: %s" % (", ".join("%d %s" % (n, k) for k, n in done.items()) or "nothing changed"))
    for it, why in problems[:50]:
        pc.log("  not done: %s: %s" % (it["rel"], why))
    if len(problems) > 50:
        pc.log("  ... and %d more" % (len(problems) - 50))
    decide = sum(1 for it in plan["items"] if it["side"] == "decide")
    if decide and not args.test:
        pc.log("left to decide by hand (see handback.html): %d" % decide)
    if args.test and done:
        pc.log("test run finished: check it in your folder; 'undo' reverses it")
    return 1 if problems else 0


def undo_handback(path, ops, run_id, rec, giv):
    pc.log("undo %s (handback): %d steps" % (os.path.basename(path), len(ops)))
    problems = []
    for op in reversed(ops):
        try:
            if op["op"] == "backmove":                   # her copies (and folders) back
                with pc.AsUser(rec.pw):
                    if os.path.lexists(op["dst"]) and not os.path.lexists(op["src"]):
                        os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
                        pc.move(op["dst"], op["src"])
                    else:
                        problems.append("can't move back %s" % op["dst"])
            elif op["op"] == "backcopy":                 # his copy to his holding folder
                with pc.AsUser(giv.pw):
                    if os.path.lexists(op["dest"]):
                        dst = os.path.join(giv.work, "holding", run_id, "undone", os.path.relpath(op["dest"], giv.home))
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        pc.move(op["dest"], dst)
            elif op["op"] == "mkdir":                    # his folders made again
                with pc.AsUser(giv.pw):
                    d = op["path"]
                    if os.path.isdir(d):
                        rest = os.listdir(d)
                        if rest == ["@eaDir"]:
                            shutil.rmtree(os.path.join(d, "@eaDir"), ignore_errors=True)
                            rest = os.listdir(d)
                        if not rest:
                            os.rmdir(d)
        except OSError as err:
            problems.append("%s: %s" % (op["op"], err))
    for p in problems:
        pc.log("  problem: %s" % p)
    with pc.AsUser(giv.pw):
        if not problems:
            os.replace(path, path[:-len(".jsonl")] + ".undone")
        write_log(giv)
    base = os.path.join(rec.work, "holding", run_id)
    with pc.AsUser(rec.pw):
        for d, _dirs, _files in os.walk(base, topdown=False) if os.path.isdir(base) else ():
            if not os.listdir(d):
                os.rmdir(d)
    pc.log("undo finished%s" % ("" if not problems else " with %d problems (see above); the journal is kept"
                                % len(problems)))
    return 1 if problems else 0


# --------------------------------------------------------------------------
# redate: a year shift that was wrong, set back; the photos into their event

def find_dir(root, rel):
    """The folder rel inside root, each part matched without regard to case or extra spaces; None if missing."""
    cur = root
    for part in [x for x in rel.split("/") if x.strip()]:
        want = pc.norm_name(part)
        try:
            names = sorted(os.listdir(cur))
        except OSError:
            return None
        hit = next((n for n in names if pc.norm_name(n) == want and not pc.skip_dir(n)
                    and os.path.isdir(os.path.join(cur, n)) and not os.path.islink(os.path.join(cur, n))), None)
        if hit is None:
            return None
        cur = os.path.join(cur, hit)
    return cur


def target_dir(root, rel):
    """The folder rel inside root: existing parts as they are spelled on disk, missing ones as written."""
    cur = root
    for part in [x.strip() for x in rel.split("/") if x.strip()]:
        found = find_dir(cur, part) if os.path.isdir(cur) else None
        cur = found or os.path.join(cur, part)
    return cur


def loose(name):
    """'2018-10 Buehler and Cologne' and '2018-10 – Buehler & Cologne' alike: letters and digits only."""
    return re.sub(r"[^0-9a-z]+", "", name.lower().replace("&", "and"))


def pair_album_ids(cfg, giv, event):
    """Ids of the albums albumpairs made for the event folder (its journals in the giver's home, not undone)."""
    ids = set()
    work = os.path.join(giv.home, cfg.work_folder, "AlbumPairs")
    for path in sorted(pc.glob.glob(os.path.join(work, "journal-*.jsonl"))):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    op = json.loads(line) if line.strip() else {}
                    if op.get("op") == "create" and pc.norm_name(op.get("event") or "") == pc.norm_name(event):
                        ids.add(op.get("id"))
        except (OSError, ValueError):
            continue
    return ids


def user_albums(cfg, user, photos_root):
    """{path: [{id, name, code}]} for the user's photos in normal albums: her own albums (code ""),
    and albums shared with her (read and changed by their share code)."""
    p = Photos(cfg, user)
    me = p.me()
    raw, err = None, None
    for version in (2, 1):
        try:
            raw = p.api.pages("SYNO.Foto.Browse.Album", "list", version, 100)
            break
        except pc.ApiError as e:
            err = e
    if raw is None:
        raise err
    todo = [(a, "") for a in raw if a.get("owner_user_id") in (None, me)]
    todo += [(a, a["passphrase"]) for a in p.api.pages("SYNO.Foto.Sharing.Misc", "list_shared_with_me_album", 1, 100)
             if a.get("passphrase")]
    out, seen, folders = defaultdict(list), set(), {}
    for a, code in todo:
        if str(a.get("type") or "normal").lower() == "condition" or a.get("id") in seen:
            continue
        seen.add(a.get("id"))
        key = {"passphrase": code} if code else {"album_id": a.get("id")}
        for it in p.api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, **key):
            if it.get("owner_user_id") not in (None, me):
                continue
            fid, fn = it.get("folder_id"), it.get("filename")
            if fid is None or not fn:
                continue
            if fid not in folders:
                folders[fid] = p.folder(fid)[0]
            path = os.path.normpath(os.path.join(photos_root, folders[fid].lstrip("/"), fn))
            out[path].append({"id": a.get("id"), "name": str(a.get("name") or a.get("id")), "code": code})
    return out


def cmd_redate(args, cfg, hcfg):
    if not hcfg.redate:
        raise pc.ConfigError("[redate] in the settings has no lines")
    rec, giv = sides(args, cfg, hcfg)
    if args.check:
        return redate_check(args, cfg, hcfg, rec, giv)
    with pc.AsUser(giv.pw):
        try:
            with open(os.path.join(giv.work, REDATE_PLAN), encoding="utf-8") as f:
                plan = json.load(f)
        except (OSError, ValueError):
            raise pc.ConfigError("no check yet: run redate --check first")
        lock = pc.Lock(os.path.join(giv.work, ".lock"))
        lock.__enter__()
        journal = pc.Journal(giv.work)
        journal.write(op="redate")
    try:
        return redate_apply(args, cfg, hcfg, plan, rec, giv, journal)
    finally:
        journal.close()
        with pc.AsUser(giv.pw):
            if journal.count <= 1:                       # only the header: nothing to undo
                os.remove(journal.path)
            write_log(giv)
            lock.__exit__()


def redate_check(args, cfg, hcfg, rec, giv):
    t0 = time.time()
    cache = pc.Cache(os.path.join(rec.home, cfg.work_folder, "cache.json"))      # read only, never saved
    album_note = ""
    try:
        amap = user_albums(cfg, rec.user, rec.photos)
        albums_ok = True
    except pc.ApiError as e:
        amap, albums_ok = {}, False
        album_note = "albums of %s could NOT be read (%s): redate will refuse to run" % (rec.user, e)
        pc.log(album_note)
    lines, items = [], []
    for idx, (key, years, target) in enumerate(hcfg.redate):
        line = {"key": key, "years": years, "target": target, "note": ""}
        lines.append(line)
        src_dir = find_dir(rec.photos, key)
        if src_dir is None:
            line["note"] = "not found in %s's Photos" % rec.user
            continue
        dst_dir = target_dir(rec.photos, target)
        if pc.inside(dst_dir, src_dir) or pc.inside(src_dir, dst_dir):
            line["note"] = "the two folders lie inside each other: left"
            continue
        line.update(src=os.path.relpath(src_dir, rec.photos), dst=os.path.relpath(dst_dir, rec.photos),
                    dst_new=not os.path.isdir(dst_dir))
        bounds = folder_bounds(line["dst"].split("/")[0])
        event = line["src"].split("/")[0]
        drop_ids = pair_album_ids(cfg, giv, event)
        there = {}
        if os.path.isdir(dst_dir):
            for path, _st in pc.walk_files(dst_dir):
                h = xc.image_hash(path)
                if h:
                    there.setdefault(h, path)
        for path, st in pc.walk_files(src_dir):
            sub = os.path.relpath(path, src_dir)
            it = {"line": idx, "src": path, "rel": os.path.relpath(path, rec.photos),
                  "dest": os.path.join(dst_dir, sub), "size": st.st_size, "mtime": int(st.st_mtime),
                  "date": "", "date_new": "", "outcome": "left", "why": "", "keep": [], "drop": []}
            items.append(it)
            if pc.kind_of(os.path.splitext(path)[1][1:].lower()) != "photo":
                it["why"] = "not a photo"
                continue
            r = cache.lookup(path, st)
            if r.get("model") != hcfg.model:
                it["why"] = "another camera (%s)" % (r.get("model") or "none named inside")
                continue
            written = pc.written_date(path)[0]
            old = xc.when(written)
            if not old:
                it["why"] = "no date inside"
                continue
            new = shift_years(old, years)
            it["date"], it["date_new"] = old.strftime("%Y-%m-%d %H:%M:%S"), new.strftime("%Y-%m-%d %H:%M:%S")
            if bounds and not bounds[0] <= new.date() <= bounds[1]:
                it["why"] = "the new date %s is outside “%s” (%s to %s)" % (
                    new.date().isoformat(), line["dst"].split("/")[0], bounds[0], bounds[1])
                continue
            h = xc.image_hash(path)
            same = there.get(h) if h else None
            if same:
                it["outcome"], it["dest"] = "have", same
                d2 = pc.written_date(same)[0] or ""
                it["why"] = "the same picture is there already (%s, dated %s)" % (
                    os.path.relpath(same, rec.photos), d2[:16] or "without a date")
            elif os.path.lexists(it["dest"]):
                it["why"] = "another photo named %s is in “%s”" % (os.path.basename(path), line["dst"])
                continue
            else:
                it["outcome"] = "move"
            for a in amap.get(path, []):
                (it["drop"] if a["id"] in drop_ids or loose(a["name"]) == loose(event) else it["keep"]).append(a)
    plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"),
            "receiver": rec.user, "giver": giv.user, "albums_ok": albums_ok, "lines": lines, "items": items}
    with pc.AsUser(giv.pw):
        os.makedirs(giv.work, exist_ok=True)
        with open(os.path.join(giv.work, REDATE_PLAN), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
        with open(os.path.join(giv.work, "redate.html"), "w", encoding="utf-8") as f:
            f.write(redate_report(plan, rec, album_note, time.time() - t0))
        for i, line in enumerate(lines):
            its = [x for x in items if x["line"] == i]
            if line["note"]:
                pc.log("%s: %s" % (line["key"], line["note"]))
                continue
            n = defaultdict(int)
            for x in its:
                n[x["outcome"]] += 1
            pc.log("%s (%+dy) -> %s%s: %d move with the date set back, %d there already, %d left as they are" % (
                line["src"], line["years"], line["dst"], " (new folder)" if line["dst_new"] else "",
                n["move"], n["have"], n["left"]))
            dates = sorted(x["date"][:10] for x in its if x["outcome"] != "left")
            news = sorted(x["date_new"][:10] for x in its if x["outcome"] != "left")
            if dates:
                pc.log("  dates now %s, then %s" % (span(dates), span(news)))
            for kind, text in (("keep", "stay in"), ("drop", "leave")):
                names = defaultdict(int)
                for x in its:
                    if x["outcome"] != "left":
                        for a in x[kind]:
                            names[a["name"]] += 1
                for name, k in sorted(names.items()):
                    pc.log("  %d %s album %s" % (k, text, name))
            for x in its:
                if x["outcome"] == "left":
                    pc.log("  left: %s: %s" % (x["rel"], x["why"]))
        pc.log("report: %s" % os.path.join(giv.work, "redate.html"))
        write_log(giv)
    return 0


def redate_report(plan, rec, album_note, seconds):
    e = html.escape
    items = plan["items"]
    parts = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             '<title>Redate</title><style>%s</style></head><body><main>' % pc.CSS]
    parts.append("<h1>Redate: %s's photos back to the camera's date</h1>" % e(rec.user))
    parts.append('<p class="muted">%s · %d s · read-only, nothing was changed.</p>' % (
        e(plan["created"].replace("T", " ")), round(seconds)))
    if album_note:
        parts.append('<div class="warn">%s</div>' % e(album_note))
    parts.append('<p class="muted">A copy with the date set back goes into the new folder, into the albums the '
                 'photo was in (not the album of the folder it leaves); then the old copy goes to her holding '
                 'folder. The picture itself is not changed, only the date inside.</p>')
    for i, line in enumerate(plan["lines"]):
        its = [x for x in items if x["line"] == i]
        parts.append("<h2>%s → %s</h2>" % (e(line.get("src") or line["key"]), e(line.get("dst") or line["target"])))
        if line["note"]:
            parts.append('<div class="warn">%s</div>' % e(line["note"]))
            continue
        go = [x for x in its if x["outcome"] != "left"]
        parts.append("<p>%+d year%s · <b>%d</b> photos%s · dates now %s, then <b>%s</b>%s</p>" % (
            line["years"], "" if abs(line["years"]) == 1 else "s", len(go),
            (" (%d of them there already)" % sum(1 for x in go if x["outcome"] == "have"))
            if any(x["outcome"] == "have" for x in go) else "",
            e(span(sorted(x["date"][:10] for x in go)) or "–"), e(span(sorted(x["date_new"][:10] for x in go)) or "–"),
            " · new folder" if line.get("dst_new") else ""))
        rows = []
        for x in its:
            albums = "; ".join(["stays in %s" % a["name"] for a in x["keep"]] +
                               ["leaves %s" % a["name"] for a in x["drop"]])
            what = {"move": "moves, date set back", "have": "there already: the old copy goes",
                    "left": "left as it is"}[x["outcome"]]
            rows.append('<tr><td class="f">%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                e(os.path.relpath(x["src"], os.path.join(rec.photos, line["src"]))), e(x["date"][:16]),
                e(x["date_new"][:16]), e(what + (": " + x["why"] if x["why"] else "")), e(albums)))
        parts.append('<div class="wide"><table class="vids"><tr><th>Photo</th><th>Date now</th><th>Date then</th>'
                     '<th>What happens</th><th>Albums</th></tr>%s</table></div>' % "".join(rows))
    parts.append("<h2>Next step</h2><p><code>redate --test</code> does one photo: check it in her new folder (date "
                 "and albums) and that the old copy is in her <code>PhotoCleanup/Handover/holding</code>. Then "
                 "<code>redate</code>. <code>undo</code> reverses the last redate.</p>")
    parts.append("</main></body></html>")
    return "".join(parts)


def redate_apply(args, cfg, hcfg, plan, rec, giv, journal):
    if plan.get("receiver") != rec.user or plan.get("giver") != giv.user:
        raise pc.ConfigError("the check was made for other users: run redate --check again")
    if plan.get("version") != VERSION:
        raise pc.ConfigError("the check was made by handover %s: run redate --check again" % plan.get("version"))
    if not plan.get("albums_ok"):
        raise pc.ConfigError("the check could not read the albums: run redate --check again")
    items = [x for x in plan["items"] if x["outcome"] in ("move", "have")]
    if args.test:
        items.sort(key=lambda x: (not x["keep"], x["outcome"] != "move", x["rel"]))
        items = items[:1]
    pc.log("redate%s: %d photos from the check of %s" % (" --test" if args.test else "", len(items), plan["created"]))
    done, problems, ready = defaultdict(int), [], []
    # 1. the copy with the date set back, in the new folder
    for x in items:
        src, dest = x["src"], x["dest"]
        try:
            if not pc.unchanged(src, x["size"], x["mtime"]):
                if not os.path.lexists(src) and os.path.lexists(dest):
                    done["done by an earlier run"] += 1
                else:
                    problems.append((x, "the photo changed or is gone since the check"))
                continue
            h = xc.image_hash(src)
            if not h:
                problems.append((x, "its picture data can't be read"))
                continue
            if x["outcome"] == "have":
                if xc.image_hash(dest) != h:
                    problems.append((x, "the photo in the new folder is not the same picture any more"))
                    continue
            elif os.path.lexists(dest):
                if xc.image_hash(dest) != h or pc.written_date(dest)[0] != x["date_new"]:
                    problems.append((x, "another file of that name is in the new folder now"))
                    continue
                done["copied by an earlier run"] += 1
            else:
                with open(src, "rb") as fi:
                    with pc.AsUser(rec.pw):
                        pc.makedirs_logged(os.path.dirname(dest), journal, rec.photos)
                        tmp = os.path.join(os.path.dirname(dest), ".redate-%s" % os.path.basename(dest))
                        try:
                            with open(tmp, "wb") as fo:
                                shutil.copyfileobj(fi, fo, 1 << 20)
                                fo.flush()
                                os.fsync(fo.fileno())
                            write_date(tmp, x["date_new"])
                            os.utime(tmp, (x["mtime"], x["mtime"]))
                            if xc.image_hash(tmp) != h:
                                raise OSError("the copy's picture differs from the original")
                            os.rename(tmp, dest)
                        except Exception:
                            if os.path.lexists(tmp):
                                os.remove(tmp)
                            raise
                journal.write(op="recopy", src=src, dest=dest, date=x["date"], date_new=x["date_new"])
                done["copied with the date set back"] += 1
            ready.append(x)
        except (OSError, ValueError) as err:
            problems.append((x, str(err)))
    # 2. into the albums the photo was in (not the album of the folder it leaves)
    placed = set()
    need = [x for x in ready if x["keep"]]
    if need:
        her = Photos(cfg, rec.user)
        deadline = time.time() + hcfg.wait * 60
        ids, pending = {}, list(need)
        while pending:
            still = []
            for x in pending:
                try:
                    iid = her.item_id(os.path.relpath(x["dest"], rec.photos))
                except pc.ApiError as err:
                    iid = None
                    pc.log("  lookup %s: %s" % (x["rel"], err))
                if iid is None:
                    still.append(x)
                else:
                    ids[x["src"]] = iid
            pending = still
            if not pending or time.time() > deadline:
                break
            her._folders = {"/": her._root} if her._root else {}
            time.sleep(15)
        for x in pending:
            problems.append((x, "not indexed by Synology Photos yet (waited %d min): run redate again later"
                             % hcfg.wait))
        for x in need:
            iid = ids.get(x["src"])
            if iid is None:
                continue
            ok = True
            for a in x["keep"]:
                try:
                    if iid not in her.items_of(a["id"], a["code"]):
                        her.add(a["id"], iid, a["code"] or None)
                        journal.write(op="album", album=a["id"], code=a["code"], name=a["name"], item=iid,
                                      dest=x["dest"])
                        done["put into albums"] += 1
                    if iid not in her.items_of(a["id"], a["code"]):
                        raise pc.ApiError("not in the album after adding")
                except pc.ApiError as err:
                    ok = False
                    problems.append((x, "album %s: %s (her copy stays where it was)" % (a["name"], err)))
            if ok:
                placed.add(x["src"])
    # 3. the old copy to her holding folder (it leaves its albums with that)
    holding = os.path.join(rec.work, "holding", journal.run_id)
    moved = []
    with pc.AsUser(rec.pw):
        for x in ready:
            if x["keep"] and x["src"] not in placed:
                continue
            dst = os.path.join(holding, "redated", os.path.relpath(x["src"], rec.home))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                pc.move(x["src"], dst)
                journal.write(op="move", src=x["src"], dst=dst, albums=x["keep"] + x["drop"])
                moved.append(x["src"])
                done["old copies to her holding folder"] += 1
            except OSError as err:
                problems.append((x, "moving the old copy: %s" % err))
        # her folders left without files: the topmost one to her holding folder as well
        if not args.test:
            tops = set()
            for d in {os.path.dirname(p) for p in moved}:
                if not (pc.inside(d, rec.photos) and d != rec.photos and empty_tree(d)):
                    continue
                while os.path.dirname(d) != rec.photos and empty_tree(os.path.dirname(d)):
                    d = os.path.dirname(d)
                tops.add(d)
            for d in sorted(tops):
                if any(t != d and pc.inside(d, t) for t in tops):
                    continue
                dst = os.path.join(holding, "emptied", os.path.relpath(d, rec.home))
                try:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    pc.move(d, dst)
                    journal.write(op="move", src=d, dst=dst, albums=[])
                    done["empty folders to her holding folder"] += 1
                except OSError as err:
                    pc.log("  note: %s is empty, but could not be moved (%s)" % (d, err))
    pc.log("done: %s" % (", ".join("%d %s" % (n, k) for k, n in done.items()) or "nothing changed"))
    for x, why in problems[:50]:
        pc.log("  not done: %s: %s" % (x["rel"], why))
    if len(problems) > 50:
        pc.log("  ... and %d more" % (len(problems) - 50))
    if args.test:
        for x in items:
            pc.log("test: %s -> %s, %s -> %s%s" % (
                x["rel"], os.path.relpath(x["dest"], rec.home), x["date"][:16], x["date_new"][:16],
                (" (albums: %s)" % ", ".join(a["name"] for a in x["keep"])) if x["keep"] else ""))
        if done:
            pc.log("test run finished: check it in %s's new folder; 'undo' reverses it, 'redate' does the rest"
                   % rec.user)
    return 1 if problems else 0


def undo_redate(path, ops, run_id, cfg, hcfg, rec, giv):
    """The old copies back where they were and into their albums again, then the new copies out of the
    albums they were put into, and to her holding folder."""
    pc.log("undo %s (redate): %d steps" % (os.path.basename(path), len(ops)))
    problems = []
    back = []
    with pc.AsUser(rec.pw):
        for op in reversed([o for o in ops if o["op"] == "move"]):
            try:
                if os.path.lexists(op["dst"]) and not os.path.lexists(op["src"]):
                    os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
                    pc.move(op["dst"], op["src"])
                    if op.get("albums"):
                        back.append(op)
                else:
                    problems.append("can't move back %s" % op["dst"])
            except OSError as err:
                problems.append("moving back %s: %s" % (op["src"], err))
    keep_new = set()
    albums = [o for o in ops if o["op"] == "album"]
    if back or albums:
        her = Photos(cfg, rec.user)
        deadline = time.time() + hcfg.wait * 60
        ids = {}
        while True:
            for op in back:
                if op["src"] not in ids:
                    try:
                        iid = her.item_id(os.path.relpath(op["src"], rec.photos))
                    except pc.ApiError:
                        iid = None
                    if iid is not None:
                        ids[op["src"]] = iid
            if len(ids) == len(back) or time.time() > deadline:
                break
            her._folders = {"/": her._root} if her._root else {}
            time.sleep(15)
        for op in back:
            for a in op["albums"]:
                try:
                    if op["src"] not in ids:
                        raise pc.ApiError("back, but not indexed yet")
                    if ids[op["src"]] not in her.items_of(a["id"], a["code"]):
                        her.add(a["id"], ids[op["src"]], a["code"] or None)
                except pc.ApiError as err:
                    problems.append("album %s, %s: %s" % (a["name"], os.path.basename(op["src"]), err))
        for o in albums:
            try:
                her.take_out(o["album"], o["item"], o.get("code") or None)
            except pc.ApiError as err:
                keep_new.add(o["dest"])
                problems.append("album %s: the new copy could not be taken out (%s): it stays" % (o["name"], err))
    with pc.AsUser(rec.pw):
        for op in reversed(ops):
            try:
                if op["op"] == "recopy" and op["dest"] not in keep_new and os.path.lexists(op["dest"]):
                    dst = os.path.join(rec.work, "holding", run_id, "undone", os.path.relpath(op["dest"], rec.home))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    pc.move(op["dest"], dst)
                elif op["op"] == "mkdir":
                    d = op["path"]
                    if os.path.isdir(d):
                        rest = os.listdir(d)
                        if rest == ["@eaDir"]:
                            shutil.rmtree(os.path.join(d, "@eaDir"), ignore_errors=True)
                            rest = os.listdir(d)
                        if not rest:
                            os.rmdir(d)
            except OSError as err:
                problems.append("%s: %s" % (op["op"], err))
    for p in problems:
        pc.log("  problem: %s" % p)
    with pc.AsUser(giv.pw):
        if not problems:
            os.replace(path, path[:-len(".jsonl")] + ".undone")
        write_log(giv)
    pc.log("undo finished%s" % ("" if not problems else " with %d problems (see above); the journal is kept"
                                % len(problems)))
    return 1 if problems else 0


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Hand over one camera's photos from one user's folders to another's")
    ap.add_argument("command", choices=("scan", "apply", "undo", "handback", "redate"))
    ap.add_argument("--user", required=True, help="DSM user who receives the photos")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file with a [handover] section")
    ap.add_argument("--test", action="store_true", help="apply: one photo that is in an album, all steps; "
                                                         "handback, redate: one photo")
    ap.add_argument("--check", action="store_true", help="handback, redate: read-only, writes handback.html "
                                                          "or redate.html")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("handover %s %s --user %s%s (photocleanup %s)" % (
        VERSION, args.command, args.user, " --check" if args.check else (" --test" if args.test else ""), pc.VERSION))
    try:
        if xc.version_tuple(pc.VERSION) < NEEDS_PHOTOCLEANUP:
            raise pc.ConfigError("photocleanup.py %s is too old" % pc.VERSION)
        if os.geteuid() != 0:
            raise pc.ConfigError("run it as root (Task Scheduler, user root): it works in both homes")
        cfg = pc.Config(args.config)
        hcfg = HandoverConfig(args.config)
        if args.command == "scan":
            return cmd_scan(args, cfg, hcfg)
        if args.command == "apply":
            return cmd_apply(args, cfg, hcfg)
        if args.command == "handback":
            return cmd_handback(args, cfg, hcfg)
        if args.command == "redate":
            return cmd_redate(args, cfg, hcfg)
        return cmd_undo(args, cfg, hcfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
