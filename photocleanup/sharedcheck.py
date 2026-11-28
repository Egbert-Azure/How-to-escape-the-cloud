#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sharedcheck.py 1.1.4 - Shared Space folders and their twins in your own Photos.

Some folders exist twice: in the Shared Space (shared folder "photo", which
everyone sees) and in your own Photos (e.g. "Lake Trip 2018" and
"Photos/2018-07 Summer at the Lake"). The Shared Space folder wins: it is
the one place for those photos.

  scan    read-only: PhotoCleanup/SharedCheck/report.html. Finds each
          Shared Space folder's twin in your Photos (a folder of yours whose
          photos are mostly in the Shared Space folder already; a Shared Space
          folder that holds only a part of a folder of yours, e.g. photos
          picked for an eBay listing, is a selection and stays as it is) and
          shows what merging them would do:
            - photos only in your twin move into the Shared Space folder
              (subfolders kept), with their sidecar files; other files of
              your twin (e.g. a PDF) come along too;
            - where your twin has the larger original of a smaller copy
              (e.g. an export), the original replaces that copy;
            - your albums made from the twin are pointed to the Shared Space
              photos, so they keep their name, sharing and photos;
            - then your twin (only duplicates left) goes to the holding folder;
            - the Shared Space folder gets your date first, e.g.
              "2018-07 Lake Trip" (rename = no in [shared] to switch off).
  apply   does it. --test: one folder only, to check first.
  undo    reverses the last apply (the photos back where they were, the
          album pointed back to your twin's photos).

Nothing is deleted: what goes lands in PhotoCleanup/SharedCheck/holding/,
which you empty yourself later. Every step goes into an undo journal. Your
own twin goes only once its album holds the Shared Space photos; if Synology
Photos hasn't indexed them yet, apply stops there and the next scan + apply
carries on. Until then your twin stays complete: its photos are copied into
the Shared Space folder, and the twin itself only goes once the albums hold
the Shared Space photos.

  sharedcheck.py scan  --user alice
  sharedcheck.py apply --user alice --test
  sharedcheck.py apply --user alice
  sharedcheck.py undo  --user alice

Needs albumtool.py (1.2+), albumcheck.py (1.1.2+) and photocleanup.py (1.6+)
in the same folder and uses their settings file ([albums] shared_with,
[shared]). Run it from DSM's Task Scheduler as root, like the others: root is
only used to talk to Synology Photos; files are read and moved with the
user's own rights. Only the Python 3.8 standard library is used. MIT license,
see LICENSE.
"""

import argparse
import configparser
import csv
import datetime as dt
import glob
import html
import json
import os
import re
import shutil
import sys
import time
from collections import Counter, OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import albumtool as at
except ImportError:
    sys.stderr.write("sharedcheck.py needs albumtool.py, albumcheck.py and photocleanup.py in the same folder (%s)\n"
                     % SCRIPT_DIR)
    sys.exit(1)
ac = at.ac
pc = ac.pc

VERSION = "1.1.4"
WORK_SUB = "SharedCheck"
PLAN = "plan.json"
RUN_RE = re.compile(r"^journal-(\d{8}-\d{6})(?:-(\d+))?\.jsonl$")
TWIN_SHARE = 0.5         # your folder is a twin when at least half of its photos are in the Shared Space folder
POLL_S = 20              # while waiting for Synology Photos to index moved photos

VERDICTS = OrderedDict([
    ("merge", ("merges into the Shared Space folder", "ok")),
    ("blocked", ("has a twin, but can't be merged by the script", "bad")),
    ("several", ("twin of more than one Shared Space folder: merge by hand", "bad")),
    ("selection", ("a selection from one of your folders (most of your folder isn't in it): left alone", "")),
    ("keep", ("listed under keep in the settings: left alone", "")),
    ("none", ("no twin in your Photos: nothing to do", "")),
])


# --------------------------------------------------------------------------
# Settings

class SharedConfig(object):
    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        cp.read_dict({"shared": {"keep": "", "rename": "yes", "wait_minutes": "10"}})
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    cp.read_file(f)
            except configparser.Error as e:
                raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
        s = cp["shared"]
        self.keep = {ac.norm_name(x) for x in pc.split_list(s["keep"])}
        try:
            self.rename = s.getboolean("rename")
            self.wait = max(0.0, float(s["wait_minutes"]))
        except ValueError:
            raise pc.ConfigError("[shared] rename must be yes or no, wait_minutes a number")


# --------------------------------------------------------------------------
# Synology Photos: albums, and where photos are as items

def album_info(cfg, acfg, user, ctx, shared_root):
    """(your albums, {path: [(album, conditional)]}, {path: [other user's album names]}, notes).
    Runs as root."""
    albums, notes, _, other_roots = ac.load_albums(cfg, acfg, user, ctx, shared_root)
    ctx.other_roots = other_roots
    mine = defaultdict(list)
    for al in albums:
        for it in al.items:
            if it.path:
                mine[it.path].append(al)
    theirs = defaultdict(list)
    me_id = None
    try:
        me_id = pc.PhotosApi(cfg.synowebapi, user).call("SYNO.Foto.UserInfo", "me", 1).get("id")
    except pc.ApiError:
        pass
    for other in acfg.shared_with:
        if other.lower() == user.lower():
            continue
        api = pc.PhotosApi(cfg.synowebapi, other)
        mine_api = pc.PhotosApi(cfg.synowebapi, user)
        try:
            raw = None
            for version in (2, 1):
                try:
                    raw = api.pages("SYNO.Foto.Browse.Album", "list", version, 100)
                    break
                except pc.ApiError:
                    continue
            them = api.call("SYNO.Foto.UserInfo", "me", 1).get("id")
            folders = {}
            for a in raw or []:
                if them is not None and a.get("owner_user_id") not in (None, them):
                    continue
                for it in api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, album_id=a.get("id")):
                    owner, fid, fn = it.get("owner_user_id"), it.get("folder_id"), it.get("filename")
                    if fid is None or not fn:
                        continue
                    if owner == 0 and shared_root:          # a Shared Space photo
                        key, root, get = ("t", fid), shared_root, (api, "SYNO.FotoTeam.Browse.Folder")
                    elif me_id is not None and owner == me_id:   # one of your photos
                        key, root, get = ("p", fid), ctx.photos, (mine_api, "SYNO.Foto.Browse.Folder")
                    else:
                        continue
                    if key not in folders:
                        folders[key] = (get[0].call(get[1], "get", 1, id=fid).get("folder") or {}).get("name") or "/"
                    p = os.path.normpath(os.path.join(root, folders[key].lstrip("/"), fn))
                    label = "%s's album %s" % (other, a.get("name") or a.get("id"))
                    if label not in theirs[p]:
                        theirs[p].append(label)
        except pc.ApiError as e:
            notes.append("Could not look into %s's own albums (%s): a photo in one of them would not be "
                         "noticed." % (other, e))
    return albums, mine, theirs, notes


def team_items(cfg, user, shared_root):
    """{path: item id} of every photo Synology Photos has indexed in the Shared Space."""
    api = pc.PhotosApi(cfg.synowebapi, user)
    folders, out = {}, {}
    for it in api.pages("SYNO.FotoTeam.Browse.Item", "list", 1, 500):
        fid, fn = it.get("folder_id"), it.get("filename")
        if fid is None or not fn:
            continue
        if fid not in folders:
            folders[fid] = (api.call("SYNO.FotoTeam.Browse.Folder", "get", 1, id=fid).get("folder") or {}).get(
                "name") or "/"
        out[os.path.normpath(os.path.join(shared_root, folders[fid].lstrip("/"), fn))] = it.get("id")
    return out


def personal_items(cfg, user, photos, folders, root_fid=None):
    """{path: item id} of the photos Synology Photos has indexed in these folders of your Photos."""
    api = at.Api(cfg, user)
    if root_fid is None:
        first = api.call("SYNO.Foto.Browse.Item", "list", 1, offset=0, limit=1).get("list") or []
        if not first:
            return {}
        root_fid = api.root_from(first[0]["folder_id"])
    by_path = {photos: root_fid}

    def walk(fid, path, depth=0):
        for c in api.children(fid):
            p = os.path.normpath(os.path.join(photos, api.folders[c]["name"].lstrip("/")))
            if any(pc.inside(w, p) for w in folders):
                by_path[p] = c
                if depth < 8:
                    walk(c, p, depth + 1)

    walk(root_fid, photos)
    out = {}
    for folder in folders:
        fid = by_path.get(folder)
        if fid is None:
            continue
        for low, iid in api.folder_items(fid).items():
            out[os.path.join(folder, low)] = iid
    return out


def wait_for(paths, lookup, minutes, what):
    """{path: id} once Synology Photos has indexed all these paths, else None (after minutes)."""
    deadline = time.time() + minutes * 60
    while True:
        idx = lookup()
        low = {k.lower(): v for k, v in idx.items()}
        missing = [p for p in paths if p.lower() not in low]
        if not missing:
            return {p: low[p.lower()] for p in paths}
        if time.time() >= deadline:
            pc.log("  %d of %d photos of %s not in Synology Photos yet (e.g. %s)" % (
                len(missing), len(paths), what, os.path.basename(missing[0])))
            return None
        time.sleep(POLL_S)


# --------------------------------------------------------------------------
# Matching photos: identical, the same photo, or the same photo in better quality

class Index(object):
    def __init__(self, files):
        """files: {path: (stat, record)}"""
        self.files = files
        self.by_size = defaultdict(list)
        self.by_shot = defaultdict(list)
        self.sha = {}
        for path, (st, rec) in files.items():
            self.by_size[st.st_size].append(path)
            key = pc.shot_key(rec)
            if key:
                self.by_shot[key].append(path)

    def sha1(self, path):
        if path not in self.sha:
            try:
                self.sha[path] = pc.file_sha1(path)
            except OSError:
                self.sha[path] = ""
        return self.sha[path]

    def match(self, path, st, rec, sha):
        """How this file compares with its copy here: ('identical' | 'larger' (the copy
        here is clearly larger) | 'smaller' (the copy here is clearly smaller, same shape)
        | 'differs' (the same moment, but not clearly a copy: e.g. an edit) | None, the copy)."""
        for other in sorted(self.by_size.get(st.st_size, [])):
            if sha(path) and self.sha1(other) == sha(path):
                return "identical", other
        key = pc.shot_key(rec)
        if not key:
            return None, None
        cands = []
        for other in self.by_shot.get(key, []):
            o = self.files[other][1]
            if pc.ext_family(other) != pc.ext_family(path):
                continue            # a RAW and a JPEG of the same shot are two files, not copies
            if rec.get("model") and o.get("model") and rec["model"] != o["model"]:
                continue
            if rec.get("subsec") and o.get("subsec") and rec["subsec"] != o["subsec"]:
                continue
            if not (rec.get("model") and o.get("model")):
                a, b = ac.stem(os.path.basename(other)), ac.stem(os.path.basename(path))
                if a not in b and b not in a:
                    continue        # without the camera, the names have to agree too
            cands.append(other)
        if not cands:
            return None, None
        best = max(sorted(cands), key=lambda o: pc.pixels(self.files[o][1]))
        orec = self.files[best][1]
        if in_edits(path) or in_edits(best):
            return "differs", best
        mine, theirs = pc.pixels(rec), pc.pixels(orec)
        if mine and theirs >= 1.05 * mine:
            return "larger", best
        if theirs and mine >= 1.05 * theirs and abs(pc.aspect(rec) - pc.aspect(orec)) <= 0.02 * pc.aspect(orec):
            return "smaller", best
        return "differs", best      # same size but other bytes (an edit?), or cropped: keep both


def in_edits(path):
    return "edits" in [x.lower() for x in path.split("/")[:-1]]


def media_files(root, cache):
    out = OrderedDict()
    for path, st in pc.walk_files(root):
        if pc.kind_of(ac.ext_of(path)):
            out[path] = (st, cache.lookup(path, st))
    return out


def unique_path(path, taken):
    if path.lower() not in taken and not os.path.lexists(path):
        return path
    stem, ext = os.path.splitext(path)
    k = 2
    while True:
        cand = "%s (%d)%s" % (stem, k, ext)
        if cand.lower() not in taken and not os.path.lexists(cand):
            return cand
        k += 1


def new_name(shared_name, twin_name):
    """'Lake Trip 2018' + twin '2018-07 Summer at the Lake' -> '2018-07 Lake Trip'."""
    if ac.LEAD_DATE_RE.match(shared_name):
        return ""
    date = at.folder_date(os.path.basename(twin_name))
    title = at.clean_title(shared_name)
    if not date or not title:
        return ""
    return "%s %s" % (date, title)


# --------------------------------------------------------------------------
# scan

class Pair(object):
    def __init__(self, s_path):
        self.s = s_path
        self.name = os.path.basename(s_path)
        self.h = None
        self.overlap = 0
        self.best, self.best_n, self.best_total = None, 0, 0   # the folder of yours with most of its photos
        self.s_files = OrderedDict()
        self.h_files = OrderedDict()
        self.verdict = "none"
        self.why = []
        self.notes = []
        self.dups, self.extras, self.better = [], [], []   # (home file, Shared Space file or target)
        self.others = []                                     # (home file, target): not photos or videos
        self.albums = OrderedDict()                          # album id -> {"name", "items": [home files]}
        self.rename = ""
        self.target = s_path
        self.where = {}


def plan_pairs(ctx, shared_root, inv, cache, mine, theirs, acfg, scfg):
    home = OrderedDict()
    for folder, names in sorted(inv.files.items()):
        if inv.area(folder) == "photos":
            for name in names.values():
                p = os.path.join(folder, name)
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                home[p] = (st, cache.lookup(p, st))
    home_idx = Index(home)
    pairs = []
    for name in sorted(os.listdir(shared_root)):
        s = os.path.join(shared_root, name)
        if not os.path.isdir(s) or os.path.islink(s) or pc.skip_dir(name):
            continue
        pr = Pair(s)
        pr.s_files = media_files(s, cache)
        s_idx = Index(pr.s_files)
        count = Counter()
        for path, (st, rec) in pr.s_files.items():
            kind, other = home_idx.match(path, st, rec, s_idx.sha1)
            if other:
                ev = inv.event_of(os.path.dirname(other))
                if ev and ev != ctx.photos:
                    count[ev] += 1
        if count:
            h, n = count.most_common(1)[0]
            h_n = sum(1 for p in home if pc.inside(p, h))
            pr.best, pr.best_n, pr.best_total = h, n, h_n
            if n >= TWIN_SHARE * h_n:
                pr.h, pr.overlap = h, n         # most of your folder is here already: the same event
            elif n >= TWIN_SHARE * len(pr.s_files):
                pr.verdict = "selection"        # picked from your folder (e.g. for a listing): not a twin
        pairs.append(pr)
    twins = Counter(pr.h for pr in pairs if pr.h)
    for pr in pairs:
        if not pr.h:
            continue
        if ac.norm_name(pr.name) in scfg.keep:
            pr.verdict = "keep"
            continue
        if twins[pr.h] > 1:
            pr.verdict = "several"
            continue
        pr.h_files = OrderedDict((p, v) for p, v in home.items() if pc.inside(p, pr.h))
        plan_merge(pr, home_idx, mine, theirs, scfg)
    return pairs


def plan_merge(pr, home_idx, mine, theirs, scfg):
    s_idx = Index(pr.s_files)
    pr.verdict = "merge"
    target = pr.s
    if scfg.rename:
        nn = new_name(pr.name, pr.h)
        if nn and nn != pr.name:
            in_albums = sorted({al.name for p in pr.s_files for al in mine.get(p, [])} |
                               {x for p in pr.s_files for x in theirs.get(p, [])})
            if os.path.lexists(os.path.join(os.path.dirname(pr.s), nn)):
                pr.notes.append("not renamed to %s: a folder with that name exists" % nn)
            elif in_albums:
                pr.notes.append("not renamed to %s: some of its photos are in %s, which could lose them "
                                "(rename it in Synology Photos instead)" % (nn, ", ".join(in_albums[:3])))
            else:
                pr.rename = nn
                target = os.path.join(os.path.dirname(pr.s), nn)
    taken = {p.lower() for p in pr.s_files}
    differs = 0
    for h, (st, rec) in pr.h_files.items():
        kind, other = s_idx.match(h, st, rec, home_idx.sha1)
        if kind in ("identical", "larger"):
            pr.dups.append((h, other))
        elif kind == "smaller" and not mine.get(other) and not theirs.get(other):
            dst = unique_path(os.path.join(os.path.dirname(other), os.path.basename(h)), taken - {other.lower()})
            taken.add(dst.lower())
            pr.better.append((h, other, dst))
        else:
            if kind == "smaller":
                pr.notes.append("%s: the larger original goes in next to the smaller copy, which stays (it is "
                                "in an album)" % os.path.basename(h))
            elif kind == "differs":
                differs += 1
            dst = unique_path(os.path.join(pr.s, os.path.relpath(h, pr.h)), taken)
            taken.add(dst.lower())
            pr.extras.append((h, dst))
    if differs:
        pr.notes.append("%s the same moment as a Shared Space photo, but not clearly a copy (an edit, or cropped): "
                        "moves in too, next to it" % ac.plural(differs, "photo is", "photos are"))
    # other files in your twin (sidecars of duplicates, PDFs, ...): they come along, never overwriting
    going = {sc for h in [x[0] for x in pr.extras] + [x[0] for x in pr.better] for sc in sidecars(h)}
    for path, st in pc.walk_files(pr.h):
        name = os.path.basename(path)
        if pc.kind_of(ac.ext_of(path)) or path in going or name.lower() in pc.JUNK_NAMES:
            continue
        dst = os.path.join(pr.s, os.path.relpath(path, pr.h))
        if dst.lower() in taken or os.path.lexists(dst):
            pr.notes.append("%s stays with your twin (a file of that name is in the Shared Space folder)"
                            % os.path.relpath(path, pr.h))
            continue
        taken.add(dst.lower())
        pr.others.append((path, dst))
    # where each of your twin's photos will be in the Shared Space (after the rename)
    where = {}
    for h, other in pr.dups:
        where[h] = other
    for h, _, dst in pr.better:
        where[h] = dst
    for h, dst in pr.extras:
        where[h] = dst
    if target != pr.s:
        where = {h: os.path.join(target, os.path.relpath(p, pr.s)) for h, p in where.items()}
        pr.target = target
    else:
        pr.target = pr.s
    pr.where = where
    for h in pr.h_files:
        for al in mine.get(h, []):
            if al.conditional:
                pr.why.append("its photos are in the conditional album %s: make that album take the Shared Space "
                              "folder first" % al.name)
                continue
            a = pr.albums.setdefault(al.id, {"name": al.name, "items": []})
            if h not in a["items"]:
                a["items"].append(h)
        for x in theirs.get(h, []):
            pr.why.append("%s is in %s" % (os.path.basename(h), x))
    pr.why = list(OrderedDict.fromkeys(pr.why))
    if pr.why:
        pr.verdict = "blocked"


def build_report(ctx, shared_root, pairs, notes, acfg, cfg, seconds, user):
    e = html.escape
    rel = lambda p: ac.rel(ctx, shared_root, p)
    who = " and ".join(acfg.shared_with) or "the others"
    thumbs = pc.Thumbs(cfg.report_thumbnails)
    p = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1">'
         '<title>Shared Space check</title><style>%s%s</style></head><body><main>' % (pc.CSS, ac.EXTRA_CSS)]
    p.append("<h1>Shared Space folders and their twins in your Photos</h1>")
    p.append('<p class="muted">%s · %s · sharedcheck %s · %d min. Read-only: nothing has been changed yet.</p>' % (
        e(dt.datetime.now().strftime("%Y-%m-%d %H:%M")), e(user), VERSION, round(seconds / 60.0)))
    for n in notes:
        p.append('<div class="warn">%s</div>' % e(n))
    counts = Counter(pr.verdict for pr in pairs)
    p.append('<div class="wide"><table class="sum"><tr><th>Shared Space folders</th><th>Count</th></tr>')
    for v, (text, _) in VERDICTS.items():
        if counts[v]:
            p.append('<tr><td><a href="#%s">%s</a></td><td class="n">%d</td></tr>' % (v, e(text), counts[v]))
    p.append("</table></div>")
    p.append('<p class="muted">The Shared Space folder wins: photos only in your twin move into it, larger '
             'originals replace smaller copies, your albums made from the twin are pointed to the Shared Space '
             'photos (name and sharing stay), and your twin then goes to <code>%s/%s/holding/</code>. %s sees the '
             'Shared Space folder directly. <b>Shared by link?</b> A rename may break a link you shared with '
             'friends: list such folders under <code>keep</code>.</p>'
             % (e(cfg.work_folder), WORK_SUB, e(who)))
    for v, (text, cls) in VERDICTS.items():
        group = [pr for pr in pairs if pr.verdict == v]
        if not group:
            continue
        p.append('<h2 id="%s">%s (%d)</h2>' % (v, e(text[:1].upper() + text[1:]), len(group)))
        rows = []
        for pr in group:
            name = "<b>%s</b>" % e(pr.name)
            if pr.rename:
                name += "<br>→ <b>%s</b>" % e(pr.rename)
            twin = ""
            if pr.best:
                twin = ('%s <span class="muted">(%d of this folder\'s %d photos; your folder has %d)</span>'
                        % (e(rel(pr.best)), pr.best_n, len(pr.s_files), pr.best_total))
            what = []
            if v in ("merge", "blocked"):
                what.append("%s only in your twin → move in" % ac.plural(len(pr.extras), "photo"))
                if pr.better:
                    what.append("%s → replace%s smaller copies" % (
                        ac.plural(len(pr.better), "larger original"), "s" if len(pr.better) == 1 else ""))
                if pr.others:
                    what.append("%s (not photos, e.g. sidecars or PDFs) → come along"
                                % ac.plural(len(pr.others), "other file"))
                what.append("%s → your twin goes to holding" % ac.plural(len(pr.dups), "duplicate"))
                for a in pr.albums.values():
                    what.append("<b>album %s</b>: %s pointed to the Shared Space" % (
                        e(a["name"]), ac.plural(len(a["items"]), "photo")))
            for w in pr.why:
                what.append(ac.tag(w, "bad"))
            for n in pr.notes:
                what.append('<span class="muted">%s</span>' % e(n))
            rows.append('<tr><td class="f">%s</td><td class="n">%d</td><td class="f">%s</td><td class="f">%s</td>'
                        '</tr>' % (name, len(pr.s_files), twin, "<br>".join(what)))
        p.append('<div class="wide"><table class="list"><tr><th>Shared Space folder</th><th>Photos</th>'
                 '<th>Most of its photos also in</th><th>Merging does</th></tr>%s</table></div>' % "".join(rows))
        for pr in group:
            moving = [(h, "only in your twin") for h, _ in pr.extras] + \
                     [(h, "larger than the Shared Space copy") for h, _, _ in pr.better]
            if v in ("merge", "blocked") and moving:
                p.append('<details><summary><b>%s</b>: %s into the Shared Space</summary>'
                         '<div class="grid" style="margin-top:8px">' % (
                             e(pr.name), ac.plural(len(moving), "photo moves", "photos move")))
                for h, why in moving[:12]:
                    uri = thumbs.src(h)
                    img = '<img src="%s" alt="">' % uri if uri else '<div class="noimg">no preview</div>'
                    p.append('<div class="card">%s<div style="margin-top:4px">%s</div><span class="muted">%s</span>'
                             '</div>' % (img, e(os.path.relpath(h, pr.h)), e(why)))
                p.append("</div></details>")
    p.append('<h2>Next step</h2><p><code>apply --test</code> merges one folder: check it in Synology Photos (the '
             'Shared Space folder, and the album on %s\'s phone), then <code>apply</code> merges the others. '
             '<code>undo</code> reverses the last run. Full list: <code>%s/%s/files.csv</code>.</p>' % (
                 e(who), e(cfg.work_folder), WORK_SUB))
    p.append("</main></body></html>")
    return "".join(p)


def snapshot(files):
    return [[p, st.st_size, int(st.st_mtime)] for p, (st, _) in files.items()]


def cmd_scan(args, cfg, acfg, scfg):
    ctx = pc.setup(args, cfg)
    t0 = time.time()
    shared_root = ac.shared_space_root(cfg, acfg, ctx)
    if not shared_root:
        raise pc.ConfigError("the Shared Space folder was not found (compare_also = /volume1/photo in the settings)")
    albums, mine, theirs, notes = album_info(cfg, acfg, args.user, ctx, shared_root)
    pc.log("%s; Shared Space: %s" % (ac.plural(len(albums), "album"), shared_root))
    work = os.path.join(ctx.work, WORK_SUB)
    with pc.AsUser(ctx.pw):
        os.makedirs(work, exist_ok=True)
        try:
            with pc.Lock(os.path.join(ctx.work, ".lock")):
                inv = ac.Inventory(ctx, shared_root, [n for n in cfg.backup_folders if not n.startswith("/")],
                                   [n for n in cfg.sort_folders if not n.startswith("/")], ctx.other_roots)
                cache = pc.Cache(os.path.join(ctx.work, "cache.json"))   # read only, never saved
                pairs = plan_pairs(ctx, shared_root, inv, cache, mine, theirs, acfg, scfg)
                plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"),
                        "user": args.user, "shared_root": shared_root, "photos": ctx.photos,
                        "pairs": [{"name": pr.name, "s": pr.s, "h": pr.h, "target": pr.target,
                                   "rename": pr.rename, "extras": pr.extras, "better": pr.better,
                                   "dups": pr.dups, "others": pr.others, "where": pr.where,
                                   "albums": {str(k): v for k, v in pr.albums.items()},
                                   "s_files": snapshot(pr.s_files), "h_files": snapshot(pr.h_files)}
                                  for pr in pairs if pr.verdict == "merge"]}
                tmp = os.path.join(work, PLAN + ".tmp")
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(plan, fh, ensure_ascii=False, indent=1)
                os.replace(tmp, os.path.join(work, PLAN))
                with open(os.path.join(work, "files.csv"), "w", encoding="utf-8", newline="") as fh:
                    w = csv.writer(fh)
                    w.writerow(["Shared Space folder", "verdict", "your photo", "what happens", "in the Shared Space"])
                    for pr in pairs:
                        for h, other in pr.dups:
                            w.writerow([pr.name, pr.verdict, ac.rel(ctx, shared_root, h), "duplicate: to holding",
                                        os.path.relpath(other, pr.s)])
                        for h, other, dst in pr.better:
                            w.writerow([pr.name, pr.verdict, ac.rel(ctx, shared_root, h),
                                        "larger original: replaces the copy", os.path.relpath(dst, pr.s)])
                        for h, dst in pr.extras:
                            w.writerow([pr.name, pr.verdict, ac.rel(ctx, shared_root, h), "only in your twin: moves in",
                                        os.path.relpath(dst, pr.s)])
                        for h, dst in pr.others:
                            w.writerow([pr.name, pr.verdict, ac.rel(ctx, shared_root, h), "other file: comes along",
                                        os.path.relpath(dst, pr.s)])
                page = build_report(ctx, shared_root, pairs, notes, acfg, cfg, time.time() - t0, args.user)
                with open(os.path.join(work, "report.html"), "w", encoding="utf-8") as fh:
                    fh.write(page)
                counts = Counter(pr.verdict for pr in pairs)
                pc.log("Shared Space: %s; %s" % (ac.plural(len(pairs), "folder"), ", ".join(
                    "%s %d" % (v, counts[v]) for v in VERDICTS if counts[v])))
                for pr in pairs:
                    found = ("%d of its %d photos also in %s (%d photos there)" % (
                        pr.best_n, len(pr.s_files), os.path.basename(pr.best), pr.best_total)
                        if pr.best else "none of its %d photos in your Photos" % len(pr.s_files))
                    if pr.verdict in ("merge", "blocked"):
                        pc.log("  %-9s %s: %s; %d move in, %d larger originals, %d duplicates%s%s%s%s" % (
                            pr.verdict, pr.name, found, len(pr.extras), len(pr.better),
                            len(pr.dups), ", %d other files" % len(pr.others) if pr.others else "",
                            "; rename to %r" % pr.rename if pr.rename else "",
                            "".join("; album %r follows" % a["name"] for a in pr.albums.values()),
                            "".join("; %s" % w for w in pr.why)))
                    else:
                        pc.log("  %-9s %s: %s" % (pr.verdict, pr.name, found))
                pc.log("report: %s" % os.path.join(work, "report.html"))
        finally:
            pc.write_log(ctx)
    return 0


# --------------------------------------------------------------------------
# apply / undo

class Journal(object):
    def __init__(self, work):
        base = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        for k in range(1, 100):
            self.run_id = base if k == 1 else "%s-%d" % (base, k)
            self.path = os.path.join(work, "journal-%s.jsonl" % self.run_id)
            if os.path.lexists(os.path.join(work, "holding", self.run_id)):
                continue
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


def unchanged(root, snap):
    now = {}
    for path, st in pc.walk_files(root):
        if pc.kind_of(ac.ext_of(path)):
            now[path] = [st.st_size, int(st.st_mtime)]
    then = {p: [s, m] for p, s, m in snap}
    if set(now) != set(then):
        return "photos were added or removed since the scan"
    if any(now[p] != then[p] for p in now):
        return "photos changed since the scan"
    return None


def move_logged(src, dst, journal):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    pc.move(src, dst)
    journal.write(op="move", src=src, dst=dst)


def copy_logged(src, dst, journal, root):
    """Copy into the Shared Space folder (folders it creates are noted too, for undo)."""
    pc.makedirs_logged(os.path.dirname(dst), journal, root)
    shutil.copy2(src, dst)
    journal.write(op="copy", src=src, dst=dst)


def copy_sidecars(h, dst, journal, root):
    """The photo's sidecars go along, named after the photo's new name; an existing file is never overwritten
    (that sidecar then stays with your twin and goes to the holding folder with it)."""
    new_stem = os.path.splitext(os.path.basename(dst))[0]
    for sc in sidecars(h):
        d = os.path.join(os.path.dirname(dst), new_stem + os.path.splitext(sc)[1])
        if os.path.lexists(d):
            pc.log("  %s stays with your twin: %s exists" % (os.path.basename(sc), d))
            continue
        copy_logged(sc, d, journal, root)


def sidecars(path):
    """Non-photo files next to a photo with the same name (e.g. IMG_1.xmp, IMG_1.aae)."""
    folder, stem = os.path.dirname(path), ac.stem(os.path.basename(path))
    out = []
    try:
        for n in os.listdir(folder):
            p = os.path.join(folder, n)
            if ac.stem(n) == stem and p != path and os.path.isfile(p) and not pc.kind_of(ac.ext_of(n)):
                out.append(p)
    except OSError:
        pass
    return out


def merge_one(pr, ctx, cfg, args, scfg, holding, journal, api):
    """Returns 'done', 'already' (done by an earlier run), 'waiting' or a reason it was skipped."""
    if not os.path.isdir(pr["s"]) and os.path.isdir(pr["target"]) and not os.path.isdir(pr["h"]):
        return "already"
    for root, snap, what in ((pr["s"], pr["s_files"], "the Shared Space folder"), (pr["h"], pr["h_files"], "your twin")):
        if not os.path.isdir(root):
            return "%s is gone" % what
        with pc.AsUser(ctx.pw):
            why = unchanged(root, snap)
        if why:
            return "%s: %s (run scan again)" % (what, why)
    with pc.AsUser(ctx.pw):
        target = pr["target"]
        if pr["rename"] and target != pr["s"]:
            if os.path.lexists(target):
                return "%s exists already (run scan again)" % target
            os.rename(pr["s"], target)
            journal.write(op="move", src=pr["s"], dst=target)
            pc.log("  renamed %r -> %r" % (pr["name"], os.path.basename(target)))

        def moved(p):
            return os.path.join(target, os.path.relpath(p, pr["s"])) if target != pr["s"] else p

        # copied, not moved: your twin stays complete (and your albums keep its photos) until the albums
        # hold the Shared Space photos; if Synology Photos is slow to index them, nothing is lost
        for h, other, dst in pr["better"]:
            move_logged(moved(other), os.path.join(holding, "shared", pr["name"], os.path.relpath(other, pr["s"])),
                        journal)
            copy_logged(h, moved(dst), journal, target)
            copy_sidecars(h, moved(dst), journal, target)
        for h, dst in pr["extras"]:
            copy_logged(h, moved(dst), journal, target)
            copy_sidecars(h, moved(dst), journal, target)
        n_other = 0
        for src, dst in pr.get("others") or []:
            if os.path.isfile(src) and not os.path.lexists(moved(dst)):
                copy_logged(src, moved(dst), journal, target)
                n_other += 1
        pc.log("  %s: %d photos copied in, %d larger originals%s" % (
            os.path.basename(target), len(pr["extras"]), len(pr["better"]),
            (", %d other files" % n_other) if n_other else ""))
    # your albums: the Shared Space photos in, before your twin's copies go
    if pr["albums"]:
        wanted = sorted({pr["where"][h] for a in pr["albums"].values() for h in a["items"]})
        found = wait_for(wanted, lambda: team_items(cfg, args.user, os.path.dirname(pr["s"])), scfg.wait,
                         os.path.basename(target))
        if found is None:
            return "waiting"
        for aid, a in pr["albums"].items():
            aid = int(aid)
            ids = [found[pr["where"][h]] for h in a["items"]]
            have = api.album_item_ids(aid)
            new = [i for i in ids if i not in have]
            journal.write(op="album_had", id=aid, name=a["name"], paths=a["items"])
            if new:
                api.add(aid, new)
                journal.write(op="add", id=aid, items=new)
            pc.log("  album %r: %d Shared Space photos added" % (a["name"], len(new)))
    with pc.AsUser(ctx.pw):
        dups = {h for h, _ in pr["dups"]}
        copied = {h for h, _ in pr["extras"]} | {h for h, _, _ in pr["better"]}
        left = [p for p, _, _ in pr["h_files"] if os.path.lexists(p)]
        if any(p not in dups and p not in copied for p in left):
            return "your twin still holds photos that aren't in the Shared Space (run scan again)"
        move_logged(pr["h"], os.path.join(holding, "home", os.path.relpath(pr["h"], ctx.photos)), journal)
        pc.log("  your twin %r moved to the holding folder (all its photos are in the Shared Space folder now)"
               % os.path.basename(pr["h"]))
    return "done"


def cmd_apply(args, cfg, acfg, scfg):
    ctx = pc.setup(args, cfg)
    work = os.path.join(ctx.work, WORK_SUB)
    lock = None
    try:
        with pc.AsUser(ctx.pw):
            lock = pc.Lock(os.path.join(ctx.work, ".lock"))
            lock.__enter__()
            try:
                with open(os.path.join(work, PLAN), encoding="utf-8") as fh:
                    plan = json.load(fh)
            except (OSError, ValueError):
                raise pc.ConfigError("no usable plan: run 'scan' first")
            if plan.get("user") != args.user or plan.get("version") != VERSION:
                raise pc.ConfigError("the plan was made for another user or version: run 'scan' again")
            todo = plan.get("pairs") or []
            if args.test:
                todo = todo[:1]
            if not todo:
                pc.log("nothing to do: no Shared Space folder to merge (see the report)")
                return 0
            for d in (plan["shared_root"],):
                if not os.access(d, os.W_OK | os.X_OK):
                    raise pc.ConfigError("no write access to %s for %s: give yourself Read/Write on the shared "
                                         "folder (Control Panel > Shared Folder > photo > Edit > Permissions)"
                                         % (d, args.user))
            journal = Journal(work)
            holding = os.path.join(work, "holding", journal.run_id)
        api = at.Api(cfg, args.user)
        started = 0
        try:
            root_fid = None
            known = [x for x in (api.call("SYNO.Foto.Browse.Item", "list", 1, offset=0, limit=1).get("list") or [])]
            if known:
                root_fid = api.root_from(known[0]["folder_id"])
            journal.write(op="start", root_fid=root_fid)
            started = 1
        except pc.ApiError:
            pass
        pc.log("apply%s: %s from the scan of %s" % (" --test" if args.test else "", ac.plural(len(todo), "folder"),
                                                    plan["created"]))
        results = Counter()
        try:
            for pr in todo:
                pc.log("%s (twin: %s)" % (pr["name"], os.path.basename(pr["h"])))
                try:
                    r = merge_one(pr, ctx, cfg, args, scfg, holding, journal, api)
                except (OSError, pc.ApiError) as err:
                    r = "problem: %s" % err
                if r == "waiting":
                    pc.log("  stopped before your twin goes: Synology Photos hasn't indexed the copied photos yet. "
                           "Your twin and your albums are unchanged; run scan and apply again later")
                elif r == "already":
                    pc.log("  already merged by an earlier run")
                elif r != "done":
                    pc.log("  skipped: %s" % r)
                results[r if r in ("done", "waiting", "already") else "skipped"] += 1
        finally:
            with pc.AsUser(ctx.pw):
                journal.close()
                if journal.count - started <= 0:
                    os.remove(journal.path)
        pc.log("done: %s" % ", ".join("%d %s" % (n, k) for k, n in sorted(results.items())))
        if args.test and results["done"]:
            pc.log("test run finished: check Synology Photos (and with %s); 'undo' reverses it"
                   % (" and ".join(acfg.shared_with) or "the others"))
        return 0 if not results["skipped"] else 1
    finally:
        if lock is not None:
            lock.__exit__()
        with pc.AsUser(ctx.pw):
            pc.write_log(ctx)


def cmd_undo(args, cfg, acfg, scfg):
    ctx = pc.setup(args, cfg)
    work = os.path.join(ctx.work, WORK_SUB)
    lock = None
    try:
        with pc.AsUser(ctx.pw):
            lock = pc.Lock(os.path.join(ctx.work, ".lock"))
            lock.__enter__()
            js = []
            for p in glob.glob(os.path.join(work, "journal-*.jsonl")):
                m = RUN_RE.match(os.path.basename(p))
                if m:
                    js.append(((m.group(1), int(m.group(2) or 1)), p))
            if not js:
                pc.log("nothing to undo")
                return 0
            path = sorted(js)[-1][1]
            with open(path, encoding="utf-8") as fh:
                ops = [json.loads(line) for line in fh if line.strip()]
        pc.log("undo %s: %d steps" % (os.path.basename(path), len(ops)))
        api = at.Api(cfg, args.user)
        problems = 0
        root_fid = next((op.get("root_fid") for op in ops if op.get("op") == "start"), None)
        had = []
        for op in reversed(ops):
            try:
                if op["op"] == "move":
                    with pc.AsUser(ctx.pw):
                        if os.path.lexists(op["dst"]) and not os.path.lexists(op["src"]):
                            os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
                            pc.move(op["dst"], op["src"])
                        else:
                            problems += 1
                            pc.log("  can't put back %s" % op["src"])
                elif op["op"] == "copy":
                    with pc.AsUser(ctx.pw):
                        if os.path.isfile(op["dst"]) and os.path.isfile(op["src"]) and \
                                os.path.getsize(op["dst"]) == os.path.getsize(op["src"]):
                            os.remove(op["dst"])          # only the copy: the original is back in your twin
                        elif os.path.lexists(op["dst"]):
                            problems += 1
                            pc.log("  kept %s: its original is not back in your twin" % op["dst"])
                elif op["op"] == "mkdir":
                    with pc.AsUser(ctx.pw):
                        d = op["path"]
                        if os.path.isdir(d):
                            if os.listdir(d) == ["@eaDir"]:
                                shutil.rmtree(os.path.join(d, "@eaDir"), ignore_errors=True)
                            if not os.listdir(d):
                                os.rmdir(d)
                elif op["op"] == "add":
                    api.remove(op["id"], op["items"])
                    pc.log("  %s taken out of album %s again" % (ac.plural(len(op["items"]), "photo"), op["id"]))
                elif op["op"] == "album_had":
                    had.append(op)
            except (OSError, pc.ApiError) as err:
                problems += 1
                pc.log("  problem with %s: %s" % (op.get("op"), err))
        # the albums get your twin's photos back once Synology Photos has indexed them again
        for op in had:
            folders = sorted({os.path.dirname(p) for p in op["paths"]})
            try:
                found = wait_for(op["paths"], lambda: personal_items(cfg, args.user, ctx.photos, folders, root_fid),
                                 scfg.wait, "your twin")
                if found is None:
                    problems += 1
                    pc.log("  album %r: your photos are back in their folder, but not indexed yet; add them to the "
                           "album again by hand (or run undo later)" % op["name"])
                    continue
                have = api.album_item_ids(op["id"])
                ids = [i for i in found.values() if i not in have]
                if ids:
                    api.add(op["id"], ids)
                pc.log("  album %r: %d of your photos back in it" % (op["name"], len(ids)))
            except pc.ApiError as err:
                problems += 1
                pc.log("  problem with album %r: %s" % (op["name"], err))
        with pc.AsUser(ctx.pw):
            os.replace(path, path[:-len(".jsonl")] + ".undone")
            holding = os.path.join(work, "holding", os.path.basename(path)[len("journal-"):-len(".jsonl")])
            if not problems and os.path.isdir(holding):
                for dirpath, dirnames, filenames in os.walk(holding, topdown=False):
                    if not os.listdir(dirpath):
                        os.rmdir(dirpath)
        pc.log("undo finished%s" % ("" if not problems else " with %d problems (see above)" % problems))
        return 1 if problems else 0
    finally:
        if lock is not None:
            lock.__exit__()
        with pc.AsUser(ctx.pw):
            pc.write_log(ctx)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Shared Space folders and their twins in your own Photos")
    ap.add_argument("command", choices=("scan", "apply", "undo"))
    ap.add_argument("--user", required=True, help="DSM user name, e.g. alice")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (default: photocleanup.conf)")
    ap.add_argument("--test", action="store_true", help="apply: one folder only")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("sharedcheck %s %s --user %s%s" % (VERSION, args.command, args.user, " --test" if args.test else ""))
    try:
        cfg = pc.Config(args.config)
        acfg = ac.AlbumConfig(args.config)
        scfg = SharedConfig(args.config)
        return {"scan": cmd_scan, "apply": cmd_apply, "undo": cmd_undo}[args.command](args, cfg, acfg, scfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
