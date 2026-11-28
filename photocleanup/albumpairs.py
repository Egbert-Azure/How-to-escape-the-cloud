#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
albumpairs.py 1.1.2 - one album per event that is in both Photos: yours and
another user's (e.g. alice's, from the handover). The album is yours, shared
with her, and she adds her photos to it.

  scan   read-only: the events (top folders with the same name in both
         Photos), the albums that hold them, and what apply would do.
         PhotoCleanup/AlbumPairs/report.html, pairs.csv and plan.json.
  apply  does what the scan planned:
           * new album, named after your folder (tidied), with all your
             photos of the event, shared with her so she can add, then her
             photos added as her (by the album's share code);
           * or her missing photos added to the event's album of yours.
         --test: one event only (the smallest new album).
  undo   reverses the last apply: albums it made are deleted, photos it
         added are taken out again. The photos stay in their folders.

A plan is used once: apply refuses a plan that an apply (not --test) has
used already, or one made before such an apply: run scan again (1.1.1).
An album an earlier apply made and you deleted since is never made again:
the scan lists it to decide, apply leaves it deleted (1.1.1).

What the scan plans, per event:
  * no album of yours holds it -> new album;
  * one album of yours holds it (at least 80 % of its photos are in the two
    folders, or a collection holding at least 80 % of your folder, like
    "2015-2025 Lake Cabin") and she can add to it -> her missing
    photos into it, or nothing if it has both sides already;
  * decide (left alone): several such albums, an album that is a selection
    of your folder, only her album, a conditional album, an album not
    shared with her or shared for viewing only, your folder empty.
  Her photos that are copies of yours in the same event (identical, or
  clearly the same photo, as photocleanup decides) stay out of the album,
  so it shows each photo once. They are counted in the report.
  Home months ("2014-04 Springfield", home_name in the settings) are left alone.

Her role on a new album: read from one of your albums she already adds
photos to (sharing_info); if it can't be read, "upload" (Synology Photos'
role for adding photos). The test run shows whether she can add.

  albumpairs.py scan  --user bob
  albumpairs.py apply --user bob --test
  albumpairs.py apply --user bob
  albumpairs.py undo  --user bob

The other user comes from shared_with in the [albums] settings. Run it from
DSM's Task Scheduler as root (it reads both Photos folders and works in
Synology Photos as each user; no password stored). Every change goes into an
undo journal in PhotoCleanup/AlbumPairs/.

Needs photocleanup.py (1.7.6+), albumcheck.py (1.1.2+), albumtool.py (1.2.2+),
handover.py (1.0.2+) and crosscheck.py in the same folder.
Egbert H. Schroeer. MIT license, see LICENSE.
"""

import argparse
import csv
import datetime as dt
import html
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import albumcheck as ac
    import albumtool as at
    import crosscheck as xc
    import handover as ho
except ImportError:
    sys.stderr.write("albumpairs.py needs albumcheck.py, albumtool.py, crosscheck.py, handover.py and "
                     "photocleanup.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)
pc = ac.pc

__author__ = "Egbert H. Schroeer"
VERSION = "1.1.2"
NEEDS = {"photocleanup": (pc.VERSION, (1, 7, 6)), "albumcheck": (ac.VERSION, (1, 1, 2)),
         "albumtool": (at.VERSION, (1, 2, 2)), "handover": (ho.VERSION, (1, 0, 2))}
WORK_SUB = "AlbumPairs"
PLAN = "plan.json"
BATCH = 100
EVENT_SHARE = 0.8          # album with this share of its photos in the two folders = the event's album;
                           # a collection holding this share of your folder counts as well
SKIP_NAMES = ("mobilebackup", "photolibrary")
HOME_MONTH_RE = re.compile(r"^((?:19|20)\d{2})-(\d{2})\s+(.+)$")
ADD_ROLE = "upload"        # Synology Photos' role for adding photos, if none can be read
VIEW_ROLES = ("view", "download")


def version_tuple(text):
    return tuple(int(x) for x in re.findall(r"\d+", text)[:3])


class Side(object):
    pass


def side_of(user, cfg):
    s = Side()
    s.user = user
    s.pw, s.home, s.photos = xc.home_of(user)
    s.work = os.path.join(s.home, cfg.work_folder, WORK_SUB)
    return s


def other_user(args, config):
    acfg = ac.AlbumConfig(config)
    others = [u for u in acfg.shared_with if u.lower() != args.user.lower()]
    if len(others) != 1:
        raise pc.ConfigError("[albums] shared_with must name exactly one other user (it names: %s)"
                             % (", ".join(others) or "nobody"))
    return others[0]


def top_folders(side, skip):
    """{normalized name: path} of the folders directly in the user's Photos."""
    out = {}
    for n in sorted(os.listdir(side.photos)):
        p = os.path.join(side.photos, n)
        if pc.skip_dir(n) or not os.path.isdir(p) or os.path.islink(p):
            continue
        key = ac.norm_name(n)
        if key in skip or n.lower().startswith("undated from"):
            continue
        out[key] = p
    return out


def media(folder):
    """Paths of the photos and videos in the folder and below (read as root)."""
    return {path for path, _st in pc.walk_files(folder) if pc.kind_of(os.path.splitext(path)[1][1:].lower())}


def load(cfg, path, user, others, side, shared_root):
    acfg = ac.AlbumConfig(path)
    acfg.shared_with = [o for o in others if o.lower() != user.lower()]
    albums, notes, _calls, _roots = ac.load_albums(cfg, acfg, user, side, shared_root)
    for al in albums:
        al.owner_name = user
    return albums, notes


# --------------------------------------------------------------------------
# Her copies of your photos (so the album shows each photo once)

def entry(path, cache):
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return pc.Entry(path, cache.lookup(path, st), True)


def copies_of_mine(my_files, her_files, my_cache, her_cache):
    """{her path: your path} for her photos that are copies of yours in the same event:
    identical (size and SHA-1), or clearly the same photo (photocleanup's clearly_same)."""
    by_size, by_shot = defaultdict(list), defaultdict(list)
    for path in sorted(my_files):
        e = entry(path, my_cache)
        if e is None:
            continue
        by_size[e.rec.get("s")].append(e)
        key = pc.shot_key(e.rec)
        if key:
            by_shot[key].append(e)
    out = {}
    for path in sorted(her_files):
        e = entry(path, her_cache)
        if e is None:
            continue
        hit = None
        for m in by_size.get(e.rec.get("s"), []):
            if m.sha1() and m.sha1() == e.sha1():
                hit = m
                break
        if hit is None:
            key = pc.shot_key(e.rec)
            for m in by_shot.get(key, []) if key else []:
                if pc.clearly_same(e, m):
                    hit = m
                    break
        if hit is not None:
            out[path] = hit.file
    return out


# --------------------------------------------------------------------------
# Her role on an album (sharing_info of Browse.Album get)

def masked(value):
    """The sharing details without share codes and links (they open the album)."""
    if isinstance(value, dict):
        return {k: ("…" if k in ("passphrase", "sharing_link", "password") else masked(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [masked(v) for v in value]
    return value


def find_all(obj, key):
    """Every value of key anywhere in a reply."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key:
                out.append(v)
            out.extend(find_all(v, key))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(find_all(v, key))
    return out


def is_for(perm, member, name):
    """True if a permission entry names the user: a user {id} inside it, or her name."""
    def walk(o, top):
        if isinstance(o, dict):
            if not top and o.get("type", "user") == "user" and member is not None and o.get("id") == member:
                return True
            if str(o.get("name") or o.get("user_name") or "").lower() == name.lower():
                return True
            return any(walk(v, False) for v in o.values())
        if isinstance(o, list):
            return any(walk(v, False) for v in o)
        return False
    return walk(perm, True)


def read_role(api, aid, member, name):
    """(her role on album aid or None, what the replies showed, for the log)."""
    seen = []
    for version in (4, 2, 1):
        try:
            data = api.call("SYNO.Foto.Browse.Album", "get", version, id=[aid],
                            additional=["sharing_info", "provider_count"])
        except pc.ApiError as e:
            seen.append("v%d: %s" % (version, str(e).split("failed: ")[-1]))
            continue
        infos = [v for v in find_all(data, "sharing_info") if isinstance(v, dict)]
        if not infos:
            lst = data.get("list") or [{}]
            first = lst[0] if isinstance(lst[0], dict) else {}
            seen.append("v%d: no sharing_info (fields: %s; additional: %s)" % (
                version, ", ".join(sorted(first)) or "-",
                json.dumps(masked(first.get("additional")), ensure_ascii=False)[:300]))
            continue
        perms = infos[0].get("permission") or []
        seen.append("v%d: %s" % (version, json.dumps(masked(perms), ensure_ascii=False)[:600]))
        for perm in perms:
            if isinstance(perm, dict) and perm.get("role") and is_for(perm, member, name):
                return str(perm["role"]), "; ".join(seen)
        return None, "; ".join(seen)
    return None, "; ".join(seen)


def learn_role(api, albums, member, her):
    """Her role on your albums she already adds to (her photos in them): (role, album name)."""
    cands = []
    for al in albums:
        if al.conditional or her.user not in al.shared_with:
            continue
        n = sum(1 for it in al.items if it.path and pc.inside(it.path, her.photos))
        if n:
            cands.append((-n, al.name, al))
    if not cands:
        pc.log("her role: no album of yours with %s's photos in it" % her.user)
        return "", ""
    view_only = []
    for _n, _name, al in sorted(cands, key=lambda c: (c[0], c[1]))[:3]:
        role, seen = read_role(api, al.id, member, her.user)
        pc.log("her role on %r: %s (%s)" % (al.name, role or "not found", seen))
        if role and role not in VIEW_ROLES:
            return role, al.name
        if role:
            view_only.append(al.name)
    if view_only:
        pc.log("her role: only view roles found although her photos are in %s" % ", ".join(view_only))
    return "", ""


# --------------------------------------------------------------------------
# Scan

def scan(args, cfg):
    t0 = time.time()
    me, her = side_of(args.user, cfg), side_of(other_user(args, args.config), cfg)
    acfg = ac.AlbumConfig(args.config)
    ctx = pc.setup(args, cfg)
    shared_root = ac.shared_space_root(cfg, acfg, ctx)
    skip = {ac.norm_name(x) for x in SKIP_NAMES} | {ac.norm_name(os.path.basename(x.rstrip("/")))
                                                     for x in cfg.backup_folders + cfg.sort_folders + cfg.keep_as_is}
    mine, hers = top_folders(me, skip), top_folders(her, skip)
    both = [k for k in mine if k in hers]
    pc.log("folders: %d in %s's Photos, %d in %s's, %d with the same name in both" % (
        len(mine), me.user, len(hers), her.user, len(both)))
    albums, notes = load(cfg, args.config, me.user, [her.user], me, shared_root)
    her_albums, her_notes = load(cfg, args.config, her.user, [me.user], her, shared_root)
    # each user's album list also has the other's shared albums: expected, not worth a note
    notes = [n for n in notes + her_notes if not n.endswith("of other users left out.")
             and not n.startswith("No album is shared with %s " % me.user)]
    pc.log("albums: %d of %s's, %d of %s's" % (len(albums), me.user, len(her_albums), her.user))
    api = at.Api(cfg, me.user)
    try:
        member = api.member_id(her.user)
    except pc.ApiError as e:
        member = None
        pc.log("user list of Synology Photos: %s" % e)
    if member is None:
        notes.append("%s was not found in Synology Photos' user list: apply can't share with her." % her.user)
    role, role_from = learn_role(api, albums, member, her)
    my_cache = pc.Cache(os.path.join(me.home, cfg.work_folder, "cache.json"))      # read only, never saved
    her_cache = pc.Cache(os.path.join(her.home, cfg.work_folder, "cache.json"))
    home = ac.norm_name(cfg.home_name) if cfg.home_name else ""
    made = made_before(me.work) if os.path.isdir(me.work) else {}
    live_ids = {al.id for al in albums}
    pairs = []
    for key in sorted(both, key=lambda k: os.path.basename(mine[k])):
        mf, hf = mine[key], hers[key]
        name = os.path.basename(mf)
        m = HOME_MONTH_RE.match(name)
        is_home = bool(home and m and ac.norm_name(m.group(3)) == home)
        my_files, her_files = media(mf), media(hf)
        copies = {} if is_home else copies_of_mine(my_files, her_files, my_cache, her_cache)
        her_own = her_files - set(copies)
        touching = []
        for al in albums + her_albums:
            if al.conditional:
                mine_in = sum(1 for it in al.items if it.path and pc.inside(it.path, mf))
                if mine_in:
                    touching.append({"al": al, "mine": mine_in, "hers": 0, "event": False, "cond": True})
                continue
            in_mine = {it.path for it in al.items if it.path and pc.inside(it.path, mf)}
            in_hers = {it.path for it in al.items if it.path and pc.inside(it.path, hf)}
            if not in_mine and not in_hers:
                continue
            total = len(al.items) or 1
            touching.append({"al": al, "mine": len(in_mine & my_files), "hers": len(in_hers & her_files),
                             "event": (len(in_mine) + len(in_hers)) >= EVENT_SHARE * total, "cond": False,
                             "missing_hers": len(her_own - in_hers)})
        p = {"name": name, "mine": mf, "hers": hf, "n_mine": len(my_files), "n_hers": len(her_files),
             "n_copies": len(copies), "n_own": len(her_own), "home": is_home, "albums": touching,
             "copies": sorted(os.path.relpath(x, her.photos) for x in copies)}
        p["what"], p["decide"], p["act"] = proposal(p, me, her)
        if p["act"] and p["act"]["kind"] == "new" and made.get(name) is not None \
                and made[name] not in live_ids:
            p["what"], p["decide"], p["act"] = (
                "an earlier apply made an album for this event, and it was deleted since: not made again "
                "(make one by hand in Synology Photos if you want it back)"), True, None
        if p["act"] and p["act"]["kind"] == "new":
            clash = [al.name for al in albums if ac.norm_name(al.name) == ac.norm_name(p["act"]["album_name"])]
            if clash:
                p["what"], p["decide"], p["act"] = (
                    "an album named '%s' exists already (it holds none of these photos): rename or delete it, "
                    "or another name for the new one?" % clash[0]), True, None
        if p["act"] and p["act"]["kind"] == "add":
            # she adds as herself: her role on that album has to allow it
            r, seen = read_role(api, p["act"]["album"], member, her.user)
            if r in VIEW_ROLES:
                p["what"], p["decide"], p["act"] = (
                    "'%s' is shared with %s for viewing only (%s): she can't add her %d; give her the add role?"
                    % (p["act"]["album_name"], her.user, r, p["act"]["n_add"])), True, None
            elif not r:
                pc.log("  her role on %r not readable (%s): apply tries it" % (p["act"]["album_name"], seen))
        pairs.append(p)
    actions = []
    for p in pairs:
        if p["act"] and not p["decide"]:
            a = dict(p["act"], event=p["name"], mine=os.path.relpath(p["mine"], me.photos),
                     hers=os.path.relpath(p["hers"], her.photos), skip_hers=p["copies"],
                     n_mine=p["n_mine"], n_own=p["n_own"])
            actions.append(a)
    plan = {"version": VERSION, "made": dt.datetime.now().isoformat(timespec="seconds"), "user": me.user,
            "her": her.user, "member": member, "role": role, "role_from": role_from, "actions": actions}
    with pc.AsUser(me.pw):
        os.makedirs(me.work, exist_ok=True)
        with open(os.path.join(me.work, PLAN), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
        with open(os.path.join(me.work, "report.html"), "w", encoding="utf-8") as f:
            f.write(report(pairs, me, her, notes, plan, time.time() - t0))
        with open(os.path.join(me.work, "pairs.csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["folder", "home month", "%s photos" % me.user, "%s photos" % her.user,
                        "%s's copies of yours" % her.user, "albums", "proposal", "decide"])
            for p in pairs:
                w.writerow([p["name"], "yes" if p["home"] else "", p["n_mine"], p["n_hers"], p["n_copies"],
                            "; ".join(album_text(a, me, her) for a in p["albums"]), p["what"],
                            "yes" if p["decide"] else ""])
        ev = [p for p in pairs if not p["home"]]
        pc.log("events on both sides: %d (new album %d, add to an album %d, nothing to do %d, decide %d); "
               "home months: %d" % (
                   len(ev), sum(1 for a in actions if a["kind"] == "new"),
                   sum(1 for a in actions if a["kind"] == "add"),
                   sum(1 for p in ev if not p["decide"] and not p["act"]),
                   sum(1 for p in ev if p["decide"]), len(pairs) - len(ev)))
        for p in ev:
            pc.log("  %s: you %d, %s %d%s -> %s%s" % (
                p["name"], p["n_mine"], her.user, p["n_hers"],
                " (%d copies of yours)" % p["n_copies"] if p["n_copies"] else "",
                "DECIDE: " if p["decide"] else "", p["what"]))
        if actions:
            pc.log("her role on new albums: %s" % (
                "%s (as on %r)" % (role, role_from) if role else
                "%s (none could be read; the test run shows whether she can add)" % ADD_ROLE))
        pc.log("report: %s" % os.path.join(me.work, "report.html"))
        write_log(me)
    return 0


def album_text(a, me, her):
    al = a["al"]
    owner = "yours" if al.owner_name == me.user else "%s's" % al.owner_name
    if a["cond"]:
        return "%s (conditional, %s; %d of your photos)" % (al.name, owner, a["mine"])
    shared = (", shared with %s" % ", ".join(al.shared_with)) if al.shared_with else ", not shared"
    kind = "" if a["event"] else ", also other folders"
    return "%s (%s%s%s: %d of yours, %d of %s's)" % (al.name, owner, shared, kind, a["mine"], a["hers"], her.user)


def proposal(p, me, her):
    """(what would happen, True if it's yours to decide, the action for apply or None)."""
    if p["home"]:
        return "home month: the same name, not one event", True, None
    mine = [a for a in p["albums"] if a["al"].owner_name == me.user]
    events = [a for a in mine if a["event"] and not a["cond"]]
    conds = [a for a in mine if a["cond"]]
    others = [a for a in mine if not a["event"] and not a["cond"]]
    hers = [a for a in p["albums"] if a["al"].owner_name != me.user and a["event"]]
    copies = (" (%d of hers are copies of yours: left out)" % p["n_copies"]) if p["n_copies"] else ""
    if conds:
        return ("conditional album %s: it can't hold %s's photos; a normal album instead?"
                % (", ".join(a["al"].name for a in conds), her.user)), True, None
    if len(events) > 1:
        return ("several albums of yours for this event (%s): which one?"
                % ", ".join(a["al"].name for a in events)), True, None
    if not p["n_mine"]:
        return "your folder has no photos: a new album of hers?", True, None
    collection = False
    if not events:
        if hers:
            return ("%s's album %s holds this event: use it, or a new one of yours?"
                    % (her.user, ", ".join(a["al"].name for a in hers))), True, None
        # a collection holding (nearly) all of your folder is the event's album
        colls = [a for a in others if a["mine"] >= EVENT_SHARE * p["n_mine"]]
        if len(colls) == 1:
            events, collection = colls, True
        elif others:
            return ("only in %s: a new album for the event too, or %s's missing ones into it?" % (
                ", ".join("%s (also other folders; it holds %d of your %d, %d of %s's %d)" % (
                    a["al"].name, a["mine"], p["n_mine"], a["hers"], her.user, p["n_hers"]) for a in others),
                her.user)), True, None
        else:
            if not p["n_own"]:
                return "all of %s's %d are copies of yours: no album needed for her part" % (
                    her.user, p["n_hers"]), False, None
            name = ac.tidy_folder_name(p["name"])
            return ("new album '%s' with your %d and %s's %d, shared with %s%s" % (
                name, p["n_mine"], her.user, p["n_own"], her.user, copies)), False, \
                {"kind": "new", "album_name": name}
    a = events[0]
    al = a["al"]
    where = "collection '%s'" % al.name if collection else "'%s'" % al.name
    if her.user not in al.shared_with:
        return ("%s is not shared with %s: share it with her (she can add) for her %d?"
                % (where, her.user, a["missing_hers"])), True, None
    if not a["missing_hers"]:
        return "%s has both sides already%s" % (where, copies), False, None
    if not collection and a["mine"] < EVENT_SHARE * p["n_mine"]:
        return ("add %s's %d missing to '%s'? your album holds only %d of your %d photos (a selection)"
                % (her.user, a["missing_hers"], al.name, a["mine"], p["n_mine"])), True, None
    return ("add %s's %d missing to %s%s" % (her.user, a["missing_hers"], where, copies)), False, \
        {"kind": "add", "album": al.id, "album_name": al.name, "n_add": a["missing_hers"]}


def report(pairs, me, her, notes, plan, seconds):
    e = html.escape
    parts = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             '<title>Album pairs</title><style>%s%s</style></head><body><main>' % (pc.CSS, ac.EXTRA_CSS)]
    parts.append("<h1>Events in both Photos: %s and %s</h1>" % (e(me.user), e(her.user)))
    parts.append('<p class="muted">%s · albumpairs %s · %d s · scan: nothing was changed.</p>' % (
        e(dt.datetime.now().strftime("%Y-%m-%d %H:%M")), VERSION, round(seconds)))
    for n in notes:
        parts.append('<div class="warn">%s</div>' % e(n))
    parts.append('<p class="muted">The same folder name in both Photos. The goal: one album per event, yours, shared '
                 'with %s, holding your photos and hers (she adds hers). Her copies of your photos stay out, so the '
                 'album shows each photo once. <b>Decide</b> marks what is left alone until you decide.</p>'
                 % e(her.user))
    for title, group in (("Events", [p for p in pairs if not p["home"]]),
                         ("Home months (the same name, not one event)", [p for p in pairs if p["home"]])):
        parts.append("<h2>%s (%d)</h2>" % (e(title), len(group)))
        if not group:
            parts.append("<p>None.</p>")
            continue
        rows = []
        for p in group:
            albums = "<br>".join(e(album_text(a, me, her)) for a in p["albums"]) or '<span class="muted">none</span>'
            what = (ac.tag("decide", "bad") + " " if p["decide"] else "") + e(p["what"])
            hers = "%d" % p["n_hers"] + ('<br><span class="muted">%d copies</span>' % p["n_copies"]
                                         if p["n_copies"] else "")
            rows.append('<tr><td class="f"><b>%s</b></td><td class="n">%d</td><td class="n">%s</td><td class="f">%s'
                        '</td><td class="f">%s</td></tr>' % (e(p["name"]), p["n_mine"], hers, albums, what))
        parts.append('<div class="wide"><table class="list"><tr><th>Folder</th><th>%s</th><th>%s</th><th>Albums</th>'
                     '<th>What apply does</th></tr>%s</table></div>' % (e(me.user), e(her.user), "".join(rows)))
    acts = plan["actions"]
    parts.append("<h2>Next step</h2>")
    if acts:
        parts.append("<p>apply: %d new albums, %d albums get her missing photos. Her role on the new albums: <b>%s</b>"
                     "%s. <code>apply --test</code> does one album first; <code>undo</code> reverses the last apply."
                     "</p>" % (sum(1 for a in acts if a["kind"] == "new"), sum(1 for a in acts if a["kind"] == "add"),
                               e(plan["role"] or ADD_ROLE),
                               e(" (as on '%s')" % plan["role_from"]) if plan["role"] else
                               " (none could be read: the test run shows whether she can add)"))
    else:
        parts.append("<p>Nothing for apply to do.</p>")
    parts.append("</main></body></html>")
    return "".join(parts)


def write_log(side):
    try:
        with open(os.path.join(side.work, "albumpairs.log"), "a", encoding="utf-8") as f:
            f.write("\n".join(pc.LOG_LINES) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# Apply and undo

def media_ids(ph, root, rel):
    """{path: item id} of everything Synology Photos has in the folder rel and below."""
    out = {}
    fid = ph.folder_id(rel)
    if fid is None:
        return out
    todo = [(fid, rel.strip("/"))]
    while todo:
        fid, r = todo.pop()
        for it in ph.api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, folder_id=fid):
            if it.get("filename") and it.get("id") is not None:
                out[os.path.join(root, r, it["filename"])] = it["id"]
        for f in ph.subfolders(fid):
            sub = (f.get("name") or "").strip("/")
            if f.get("id") is not None and sub:
                todo.append((f["id"], sub))
    return out


def shared_codes(cfg, user):
    """{album id: share code} of the albums shared with the user."""
    api = pc.PhotosApi(cfg.synowebapi, user)
    return {s.get("id"): s.get("passphrase") for s in api.pages("SYNO.Foto.Sharing.Misc",
                                                                "list_shared_with_me_album", 1, 100)}


def share(api, aid, member, role):
    """Share album aid with the user (member id) in that role; returns its share code.
    The same calls as albumtool's share, with the role that lets her add."""
    data = api.call("SYNO.Foto.Sharing.Passphrase", "set_shared", 1, policy="album", album_id=aid, enabled=True)
    code = data.get("passphrase")
    if not code:
        raise pc.ApiError("sharing album %s gave no share code" % aid)
    api.call("SYNO.Foto.Sharing.Passphrase", "update", 1, passphrase=code, expiration=0,
             permission=[{"role": role, "action": "update", "member": {"type": "user", "id": member}}])
    return code


def add_by_code(ph, code, ids):
    """She adds her photos to the album by its share code (with an album id as well: error 120)."""
    for i in range(0, len(ids), BATCH):
        ph.api.call("SYNO.Foto.Browse.NormalAlbum", "add_item", 1, passphrase=code, item=ids[i:i + BATCH])


def made_before(work):
    """{event: album id} of albums made by earlier applies that weren't undone."""
    out = {}
    for path in at.journals(work):
        with open(path, encoding="utf-8") as f:
            for line in f:
                op = json.loads(line) if line.strip() else {}
                if op.get("op") == "create" and op.get("event"):
                    out[op["event"]] = op["id"]
    return out


def applied_since(work, made):
    """Applies (not --test) that ran after the plan was made, undone ones too: '2026-10-02 11:06', ...
    Journals from before 1.1.1 have no header and count as full applies."""
    try:
        since = dt.datetime.strptime(made[:19], "%Y-%m-%dT%H:%M:%S")
    except (TypeError, ValueError):
        return ["(unknown)"]
    out = []
    for path in sorted(pc.glob.glob(os.path.join(work, "journal-*.jsonl")) +
                       pc.glob.glob(os.path.join(work, "journal-*.undone"))):
        m = re.match(r"journal-(\d{8}-\d{6})", os.path.basename(path))
        if not m:
            continue
        when = dt.datetime.strptime(m.group(1), "%Y%m%d-%H%M%S")
        if when < since:
            continue
        try:
            with open(path, encoding="utf-8") as f:
                first = json.loads(f.readline() or "{}")
        except (OSError, ValueError):
            first = {}
        if first.get("op") == "apply" and first.get("test"):
            continue
        out.append(when.strftime("%Y-%m-%d %H:%M"))
    return sorted(out)


def load_plan(work, user):
    try:
        with open(os.path.join(work, PLAN), encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        raise pc.ConfigError("no plan: run 'scan' first")
    if plan.get("version") != VERSION:
        raise pc.ConfigError("the plan was made by albumpairs %s: run 'scan' again with %s"
                             % (plan.get("version"), VERSION))
    if plan.get("user") != user:
        raise pc.ConfigError("the plan was made for %s: run 'scan' again" % plan.get("user"))
    return plan


def cmd_apply(args, cfg):
    ctx = pc.setup(args, cfg)
    me = side_of(args.user, cfg)
    with pc.AsUser(me.pw):
        plan = load_plan(me.work, me.user)
        used = applied_since(me.work, plan["made"])
        if used:
            raise pc.ConfigError("this plan (scan of %s) was made before the apply of %s: run 'scan' again, then "
                                 "apply" % (plan["made"].replace("T", " ")[:16], used[-1]))
        lock = pc.Lock(os.path.join(ctx.work, ".lock"))
        lock.__enter__()
    try:
        her = side_of(plan["her"], cfg)
        with pc.AsUser(me.pw):
            journal = at.Journal(me.work)
            journal.write(op="apply", test=bool(args.test), plan=plan["made"])
        done, problems = Counter(), []
        try:
            apply_inner(args, cfg, plan, me, her, journal, done, problems)
        finally:
            with pc.AsUser(me.pw):
                journal.close()
                if journal.count <= 1:                   # only the header: nothing to undo
                    os.remove(journal.path)
                for pr in problems:
                    pc.log("  problem: %s" % pr)
                pc.log("apply%s done: %s" % (" --test" if args.test else "", ", ".join(
                    "%d %s" % (n, k[0] if n == 1 else k[1]) for k, n in sorted(done.items())) or "nothing to do"))
                if args.test and journal.count > 1:
                    pc.log("test run finished: check the album in Synology Photos (yours and %s's); "
                           "'undo' reverses it, 'apply' does the rest" % her.user)
                write_log(me)
    finally:
        lock.__exit__()
    return 1 if problems else 0


def apply_inner(args, cfg, plan, me, her, journal, done, problems):
    api = at.Api(cfg, me.user)
    mine_ph, her_ph = ho.Photos(cfg, me.user), ho.Photos(cfg, her.user)
    acts = plan["actions"]
    if not acts:
        return
    if args.test:
        news = [a for a in acts if a["kind"] == "new"] or acts
        acts = [min(news, key=lambda a: (a["n_mine"] + a["n_own"], a["event"]))]
    member = plan.get("member")
    if member is None and any(a["kind"] == "new" for a in acts):
        member = api.member_id(her.user)
        if member is None:
            raise pc.ConfigError("%s not found in Synology Photos' user list: can't share with her" % her.user)
    role = plan.get("role") or ADD_ROLE
    pc.log("her role on new albums: %s%s" % (role, " (as on %r)" % plan["role_from"] if plan.get("role")
                                             else " (none could be read; Synology Photos' role for adding)"))
    live = api.album_names()
    made = made_before(me.work)
    codes = shared_codes(cfg, her.user)
    for act in acts:
        name = act["album_name"]
        my_ids = media_ids(mine_ph, me.photos, act["mine"])
        skip = {os.path.join(her.photos, r) for r in act["skip_hers"]}
        her_all = media_ids(her_ph, her.photos, act["hers"])
        her_ids = {p: i for p, i in her_all.items() if p not in skip}
        pc.log("%s: yours %d in Synology Photos (%d on disk), %s's %d (%d on disk without copies of yours)" % (
            act["event"], len(my_ids), act["n_mine"], her.user, len(her_ids), act["n_own"]))
        try:
            if act["kind"] == "new":
                aid = made.get(act["event"])
                if aid is not None and aid not in live:
                    pc.log("  %r: an earlier apply made it, deleted since: not made again" % name)
                    done[("album left deleted", "albums left deleted")] += 1
                    continue
                if aid is None:
                    if any(n == name for n in live.values()):
                        problems.append("an album named %r exists already: not made again (run scan again)" % name)
                        continue
                    if not my_ids:
                        problems.append("%r: none of your photos found in Synology Photos (not indexed yet?)" % name)
                        continue
                    aid = api.create(name, sorted(my_ids.values()))
                    journal.write(op="create", id=aid, name=name, event=act["event"])
                    live[aid] = name
                    done[("album created", "albums created")] += 1
                    pc.log("  created %r with %s" % (name, ac.plural(len(my_ids), "photo")))
                else:
                    # made by an earlier run (e.g. --test): only what is missing
                    have = api.album_item_ids(aid)
                    miss = sorted(i for i in my_ids.values() if i not in have)
                    if miss:
                        api.add(aid, miss)
                        journal.write(op="add", id=aid, items=miss)
                        done[("photo of yours added", "photos of yours added")] += len(miss)
                    pc.log("  %r made by an earlier run: %d of yours added" % (name, len(miss)))
                if aid not in codes:
                    share(api, aid, member, role)
                    journal.write(op="share", id=aid, user=her.user, role=role)
                    done[("album shared", "albums shared")] += 1
                    codes = shared_codes(cfg, her.user)
                    if aid not in codes:
                        problems.append("%r: sharing with %s not confirmed: stopped (check it in Synology Photos; "
                                        "'undo' deletes the album)" % (name, her.user))
                        return
                    pc.log("  shared with %s (%s)" % (her.user, role))
            else:
                aid = act["album"]
                if aid not in live:
                    problems.append("album %r is gone: run scan again" % name)
                    continue
                if aid not in codes:
                    problems.append("%r is not shared with %s any more: left alone" % (name, her.user))
                    continue
            have = api.album_item_ids(aid)
            todo = sorted(i for i in her_ids.values() if i not in have)
            if todo:
                try:
                    add_by_code(her_ph, codes[aid], todo)
                except pc.ApiError as e:
                    msg = "%r: %s can't add her photos (%s)" % (name, her.user, str(e).split("failed: ")[-1])
                    if act["kind"] == "new":
                        problems.append(msg + ": stopped, her role %r doesn't let her add; 'undo' deletes the "
                                              "album" % role)
                        return
                    problems.append(msg + ": left alone")
                    continue
                journal.write(op="add_hers", id=aid, user=her.user, items=todo)
                done[("photo of %s's added" % her.user, "photos of %s's added" % her.user)] += len(todo)
            after = api.album_item_ids(aid)
            lost = [i for i in list(my_ids.values()) + list(her_ids.values()) if i not in after]
            pc.log("  %r: %d photos now, %s's %d added%s" % (
                name, len(after), her.user, len(todo), "" if not lost else ", %d MISSING" % len(lost)))
            if lost:
                problems.append("%r: %d photos are not in the album after adding them" % (name, len(lost)))
        except pc.ApiError as e:
            problems.append("%r: %s" % (name, e))
            if act["kind"] == "new":
                return
            continue
        if args.test:
            break


def cmd_undo(args, cfg):
    ctx = pc.setup(args, cfg)
    me = side_of(args.user, cfg)
    with pc.AsUser(me.pw):
        js = at.journals(me.work) if os.path.isdir(me.work) else []
        if not js:
            pc.log("nothing to undo")
            return 0
        lock = pc.Lock(os.path.join(ctx.work, ".lock"))
        lock.__enter__()
        path = js[-1]
        with open(path, encoding="utf-8") as f:
            ops = [json.loads(line) for line in f if line.strip()]
    try:
        api = at.Api(cfg, me.user)
        problems = 0
        pc.log("undo %s: %d steps" % (os.path.basename(path), len(ops)))
        created = {op["id"] for op in ops if op.get("op") == "create"}
        for op in reversed(ops):
            try:
                if op["op"] in ("add", "add_hers") and op["id"] not in created:
                    try:
                        api.remove(op["id"], op["items"])
                    except pc.ApiError:
                        if op["op"] != "add_hers":
                            raise
                        code = shared_codes(cfg, op["user"]).get(op["id"])      # she takes hers out
                        if not code:
                            raise
                        ph = ho.Photos(cfg, op["user"])
                        for i in range(0, len(op["items"]), BATCH):
                            ph.api.call("SYNO.Foto.Browse.NormalAlbum", "delete_item", 1, passphrase=code,
                                        item=op["items"][i:i + BATCH])
                    pc.log("  %s taken out of album %s again" % (ac.plural(len(op["items"]), "photo"), op["id"]))
                elif op["op"] == "create":
                    api.delete_album(op["id"])
                    pc.log("  album %r deleted (the photos stay in their folders)" % op["name"])
            except pc.ApiError as e:
                problems += 1
                pc.log("  problem with %s %s: %s" % (op["op"], op.get("name") or op.get("id"), e))
        with pc.AsUser(me.pw):
            os.replace(path, path[:-len(".jsonl")] + ".undone")
            pc.log("undo finished%s" % ("" if not problems else " with %d problems (see above)" % problems))
            write_log(me)
    finally:
        lock.__exit__()
    return 1 if problems else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="One album per event in both users' Photos")
    ap.add_argument("command", choices=("scan", "apply", "undo"))
    ap.add_argument("--user", required=True, help="DSM user whose albums these are (e.g. bob)")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (default: photocleanup.conf)")
    ap.add_argument("--test", action="store_true", help="apply: one event only")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("albumpairs %s %s --user %s%s (photocleanup %s, albumcheck %s, albumtool %s, handover %s)" % (
        VERSION, args.command, args.user, " --test" if args.test else "", pc.VERSION, ac.VERSION, at.VERSION,
        ho.VERSION))
    try:
        for script, (have, need) in NEEDS.items():
            if version_tuple(have) < need:
                raise pc.ConfigError("%s.py %s is too old (%s or later needed)" % (
                    script, have, ".".join(str(x) for x in need)))
        if os.geteuid() != 0:
            raise pc.ConfigError("run it as root (Task Scheduler, user root): it reads both Photos folders")
        if args.test and args.command != "apply":
            raise pc.ConfigError("--test is for apply")
        cfg = pc.Config(args.config)
        if args.command == "scan":
            return scan(args, cfg)
        if args.command == "apply":
            return cmd_apply(args, cfg)
        return cmd_undo(args, cfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
