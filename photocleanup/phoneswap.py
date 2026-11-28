#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
phoneswap.py 1.0.1 - album photos that are a copy of a phone backup photo: the
phone original goes into the album in their place, the copy goes to the
holding folder.

Background: uploads (PhotoLibrary) that were in albums were filed into dated
folders, although the same photo is in the phone backup (MobileBackup). In
the album owner's albums they show up as folders of their own. Photos added
straight from the phone backup don't have this problem.

For each photo of hers in an album (her own albums and those shared with her)
that is outside her phone backup and byte for byte the same as a photo in it:
  1. the phone original is added to each of these albums (as her; an album
     shared with her by its share code), unless it is in it already;
  2. once the original is in all of them, the copy goes to her holding
     folder; a photo that leaves Photos leaves its albums (Synology Photos
     does that by itself);
  3. her folders left without files go to her holding folder too.
Not the same file (a re-saved or edited copy), or no phone original: listed
and left as it is. Nothing is deleted.

  phoneswap.py scan  --user alice --config <settings>          read-only: report.html
  phoneswap.py apply --user alice --config <settings> --test   one photo (of the album with the most)
  phoneswap.py apply --user alice --config <settings>          everything in the plan
  phoneswap.py undo  --user alice --config <settings>          reverses the last apply

undo puts the copies back, adds them to their albums again once Synology
Photos has indexed them, and takes out the phone originals it had added.

Settings, section [phoneswap]: owner = bob (whose albums these are; plan,
report and journal go to his PhotoCleanup/PhoneSwap, so the catalog shows
them), phone = MobileBackup (her phone backup inside her Photos),
wait_minutes = 10 (how long undo waits for Synology Photos). Her copies go to
PhotoCleanup/PhoneSwap/holding/<run>/ in her home. Run it from DSM's Task
Scheduler as root (it works in both homes, each with that user's rights).

Needs photocleanup.py (1.7.6 or later), crosscheck.py and handover.py in the
same folder. Python 3.8 standard library only. Egbert H. Schroeer. MIT
license, see LICENSE.
"""

import argparse
import configparser
import datetime as dt
import html
import json
import os
import sys
import time
from collections import Counter, OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import crosscheck as xc
    import handover as ho
except ImportError:
    sys.stderr.write("phoneswap.py needs photocleanup.py, crosscheck.py and handover.py in the same folder (%s)\n"
                     % SCRIPT_DIR)
    sys.exit(1)
pc = xc.pc

__author__ = "Egbert H. Schroeer"
VERSION = "1.0.1"
NEEDS_PHOTOCLEANUP = (1, 7, 6)
WORK_SUB = "PhoneSwap"
PLAN = "plan.json"
ALBUM_API = "SYNO.Foto.Browse.NormalAlbum"


class SwapConfig(object):
    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        cp.optionxform = str
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    cp.read_file(f)
            except configparser.Error as e:
                raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
        self.owner = cp.get("phoneswap", "owner", fallback="").strip()
        self.phone = cp.get("phoneswap", "phone", fallback="MobileBackup").strip().strip("/") or "MobileBackup"
        try:
            self.wait = max(0, int(cp.get("phoneswap", "wait_minutes", fallback="10")))
        except ValueError:
            raise pc.ConfigError("[phoneswap] wait_minutes must be a number")
        if not self.owner:
            raise pc.ConfigError("[phoneswap] owner = <user name> is missing in the settings")
        if not pc.USER_RE.match(self.owner):
            raise pc.ConfigError("[phoneswap] owner: %r is not a user name" % self.owner)


class Side(object):
    pass


def sides(args, cfg, scfg):
    her = Side()
    ctx = pc.setup(args, cfg)
    her.user, her.pw, her.home, her.photos = args.user, ctx.pw, ctx.home, ctx.photos
    her.work = os.path.join(her.home, cfg.work_folder, WORK_SUB)
    own = Side()
    own.user = scfg.owner
    own.pw, own.home, own.photos = xc.home_of(scfg.owner)
    own.work = os.path.join(own.home, cfg.work_folder, WORK_SUB)
    her.phone = os.path.normpath(os.path.join(her.photos, scfg.phone))
    if not pc.inside(her.phone, her.photos) or her.phone == her.photos:
        raise pc.ConfigError("[phoneswap] phone = %s is not a folder inside her Photos" % scfg.phone)
    if not os.path.isdir(her.phone) or os.path.islink(her.phone):
        raise pc.ConfigError("%s's phone backup %s not found" % (her.user, her.phone))
    return her, own


# --------------------------------------------------------------------------
# Synology Photos, as her

class Lib(ho.Photos):
    """handover's calls, plus item ids by folder (each folder listed once) and albums by share code."""

    def __init__(self, cfg, user):
        ho.Photos.__init__(self, cfg, user)
        self._items = {}

    def forget(self):
        """After files moved: list the folders again."""
        self._items = {}
        self._folders = {"/": self._root} if self._root else {}

    def item_id(self, rel_file):
        folder = os.path.dirname(rel_file)
        if folder not in self._items:
            fid = self.folder_id(folder) if folder else self.root()
            if fid is None:
                return None
            self._items[folder] = {str(it.get("filename") or "").lower(): it.get("id") for it in
                                   self.api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, folder_id=fid)}
        return self._items[folder].get(os.path.basename(rel_file).lower())

    @staticmethod
    def key(a):
        """An album of hers by its id; one shared with her by its share code (its id gives error 609)."""
        return {"id": a["id"]} if a["own"] else {"passphrase": a["code"]}

    def album_items(self, a):
        k = {"album_id": a["id"]} if a["own"] else {"passphrase": a["code"]}
        return {it.get("id") for it in self.api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, **k)}

    def add_to(self, a, iid):
        self.api.call(ALBUM_API, "add_item", 1, item=[iid], **self.key(a))

    def remove_from(self, a, iid):
        self.api.call(ALBUM_API, "delete_item", 1, item=[iid], **self.key(a))


def her_albums(cfg, user, photos):
    """([album], {path: [album index]}, {path: item id}) for her photos in albums: her own normal
    albums and the albums shared with her."""
    lib = Lib(cfg, user)
    me = lib.me()
    raw, err = None, None
    for version in (2, 1):
        try:
            raw = lib.api.pages("SYNO.Foto.Browse.Album", "list", version, 100)
            break
        except pc.ApiError as e:
            err = e
    if raw is None:
        raise err
    shared = [a for a in lib.api.pages("SYNO.Foto.Sharing.Misc", "list_shared_with_me_album", 1, 100)
              if a.get("passphrase")]
    albums, seen = [], set()
    for a, own in [(a, True) for a in raw if a.get("owner_user_id") in (None, me)] + [(a, False) for a in shared]:
        if a.get("id") in seen or str(a.get("type") or "normal").lower() != "normal":
            continue                         # smart albums follow their rules
        seen.add(a.get("id"))
        albums.append({"id": a.get("id"), "name": str(a.get("name") or a.get("id")), "own": own,
                       "code": "" if own else a["passphrase"], "owner": a.get("owner_user_id")})
    in_albums, ids, folders = defaultdict(list), {}, {}
    for i, a in enumerate(albums):
        k = {"album_id": a["id"]} if a["own"] else {"passphrase": a["code"]}
        a["items"] = 0
        for it in lib.api.pages("SYNO.Foto.Browse.Item", "list", 1, 500, **k):
            a["items"] += 1
            if it.get("owner_user_id") not in (None, me):
                continue                     # someone else's photo
            fid, fn = it.get("folder_id"), it.get("filename")
            if fid is None or not fn:
                continue
            if fid not in folders:
                folders[fid] = lib.folder(fid)[0]
            path = os.path.normpath(os.path.join(photos, folders[fid].lstrip("/"), str(fn)))
            if i not in in_albums[path]:
                in_albums[path].append(i)
            ids[path] = it.get("id")
    return albums, in_albums, ids, lib


# --------------------------------------------------------------------------
# scan

def cmd_scan(args, cfg, scfg):
    t0 = time.time()
    her, own = sides(args, cfg, scfg)
    albums, in_albums, ids, lib = her_albums(cfg, her.user, her.photos)
    pc.log("%s: %d albums (%d shared with her), %d of her photos in them" % (
        her.user, len(albums), sum(1 for a in albums if not a["own"]), len(in_albums)))
    cache = pc.Cache(os.path.join(her.home, cfg.work_folder, "cache.json"))      # read only, never saved
    phone_by_size, phone_by_shot, n_phone = defaultdict(list), defaultdict(list), 0
    for path, st in pc.walk_files(her.phone):
        if pc.kind_of(os.path.splitext(path)[1][1:].lower()) is None:
            continue
        rec = cache.lookup(path, st)
        n_phone += 1
        phone_by_size[st.st_size].append((path, rec))
        k = pc.shot_key(rec)
        if k:
            phone_by_shot[k].append((path, rec))
    pc.log("%s: %d photos and videos in her phone backup (%s)" % (her.user, n_phone, scfg.phone))
    sha = {}

    def sha1(p):
        if p not in sha:
            sha[p] = pc.file_sha1(p)
        return sha[p]

    origin = journal_origins(her)
    items = []
    for path in sorted(in_albums):
        if pc.inside(path, her.phone) or not pc.inside(path, her.photos):
            continue
        try:
            st = os.lstat(path)
        except OSError:
            continue                         # not on disk (any more)
        rec = cache.lookup(path, st)
        it = {"src": path, "rel": os.path.relpath(path, her.photos), "size": st.st_size, "mtime": int(st.st_mtime),
              "date": rec.get("d", ""), "copy_item": ids.get(path), "origin": origin.get(path, ""),
              "albums": [dict((k, v) for k, v in albums[i].items() if k != "items") for i in in_albums[path]]}
        same = []
        for p, prec in phone_by_size.get(st.st_size, ()):
            try:
                if sha1(p) == sha1(path):
                    same.append((p, prec))
            except OSError:
                continue
        if same:
            same.sort(key=lambda x: (os.path.basename(x[0]).lower() != os.path.basename(path).lower(), x[0]))
            p, prec = same[0]
            prel = os.path.relpath(p, her.photos)
            try:
                piid = lib.item_id(prel)
            except pc.ApiError:
                piid = None
            it.update({"phone": p, "phone_rel": prel, "phone_size": prec["s"], "phone_mtime": prec["m"],
                       "sha1": sha1(path), "phone_item": piid})
            if piid is None:
                it.update(outcome="left", reason="its phone original is not in Synology Photos (not indexed)")
            elif it["copy_item"] is None:
                it.update(outcome="left", reason="the copy has no id in Synology Photos")
            else:
                it.update(outcome="swap", reason="the same file as %s" % prel)
        else:
            k = pc.shot_key(rec)
            twins = [p for p, prec in phone_by_shot.get(k, ()) if
                     pc.clearly_same(pc.Entry(path, rec), pc.Entry(p, prec))] if k else []
            if twins:
                it.update(outcome="left", phone=twins[0], phone_rel=os.path.relpath(twins[0], her.photos),
                          reason="another version of %s (re-saved or edited, not the same file): decide by hand"
                                 % os.path.relpath(twins[0], her.photos))
            else:
                it.update(outcome="left", reason="not in her phone backup: stays where it is")
        items.append(it)
    # which albums already hold the phone original
    present = {}
    for it in items:
        if it["outcome"] != "swap":
            continue
        for a in it["albums"]:
            if a["id"] not in present:
                present[a["id"]] = lib.album_items(a)
            a["has_phone"] = it["phone_item"] in present[a["id"]]
    # her folders the swap leaves without files
    swapped = {it["src"] for it in items if it["outcome"] == "swap"}
    emptied = []
    for top in sorted({os.path.join(her.photos, it["rel"].split("/")[0]) for it in items
                       if it["outcome"] == "swap" and "/" in it["rel"]}):
        rest = [p for p, _st in pc.walk_files(top, include_all=True) if p not in swapped]
        if not rest:
            emptied.append(top)
    plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"), "user": her.user,
            "owner": own.user, "phone": her.phone, "items": items, "emptied": emptied}
    n = Counter(it["outcome"] for it in items)
    report = build_report(plan, her, own, time.time() - t0, cfg)
    with pc.AsUser(own.pw):
        os.makedirs(own.work, exist_ok=True)
        with open(os.path.join(own.work, PLAN), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
        with open(os.path.join(own.work, "report.html"), "w", encoding="utf-8") as f:
            f.write(report)
        pc.log("to swap: %d album photos (copies of phone photos), left as they are: %d" % (n["swap"], n["left"]))
        per_album = Counter(a["name"] for it in items if it["outcome"] == "swap" for a in it["albums"])
        for name, k in per_album.most_common():
            pc.log("  album %s: %d" % (name, k))
        for top in emptied:
            pc.log("  folder left without photos (to her holding folder too): %s" % os.path.relpath(top, her.photos))
        pc.log("report: %s" % os.path.join(own.work, "report.html"))
        write_log(own)
    return 0


def journal_origins(her):
    """{path: 'photocleanup 1 Oct 2026 07:10, from Photos/PhotoLibrary/...'} from her photocleanup journals."""
    out = {}
    work = os.path.dirname(her.work)
    for jp in sorted(pc.glob.glob(os.path.join(work, "journal-*.jsonl")), key=pc.journal_order):
        run_id = os.path.basename(jp)[len("journal-"):-len(".jsonl")]
        try:
            when = dt.datetime.strptime(run_id[:15], "%Y%m%d-%H%M%S").strftime("%d %b %Y %H:%M").lstrip("0")
        except ValueError:
            when = run_id
        try:
            with open(jp, encoding="utf-8") as f:
                for line in f:
                    try:
                        op = json.loads(line)
                    except ValueError:
                        continue
                    if op.get("op") == "move" and isinstance(op.get("dst"), str) and isinstance(op.get("src"), str):
                        out[op["dst"]] = "filed by photocleanup on %s, from %s" % (when, os.path.relpath(
                            os.path.dirname(op["src"]), her.home))
        except OSError:
            continue
    return out


def build_report(plan, her, own, seconds, cfg):
    e = html.escape
    thumbs = pc.Thumbs(cfg.report_thumbnails)
    items = plan["items"]
    swap = [i for i in items if i["outcome"] == "swap"]
    left = [i for i in items if i["outcome"] == "left"]

    def img(path):
        uri = thumbs.src(path) if path else ""
        return ('<img src="%s" alt="">' % uri) if uri else '<div class="noimg">no preview</div>'

    def albums_of(it):
        return ", ".join("“%s”%s" % (a["name"], "" if a["own"] else " (shared with her)") for a in it["albums"])

    p = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1">'
         '<title>Phone swap</title><style>%s</style></head><body><main>' % pc.CSS]
    p.append("<h1>Phone swap: %s's album photos</h1>" % e(her.user))
    p.append('<p class="muted">%s · %d s · read-only, nothing was changed.</p>' % (
        e(plan["created"].replace("T", " ")), round(seconds)))
    p.append("<p>Album photos of %s that are a copy of a photo in her phone backup (%s): the phone original "
             "goes into the album, the copy to her holding folder. The albums look the same afterwards.</p>" % (
                 e(her.user), e(os.path.relpath(plan["phone"], her.photos))))
    p.append('<div class="wide"><table class="sum"><tr><th>Album</th><th>Copies</th><th>Original already in it'
             '</th></tr>')
    per = OrderedDict()
    for it in swap:
        for a in it["albums"]:
            x = per.setdefault(a["name"], [0, 0])
            x[0] += 1
            x[1] += 1 if a.get("has_phone") else 0
    for name, (n, has) in sorted(per.items(), key=lambda kv: -kv[1][0]):
        p.append('<tr><td>%s</td><td class="n">%d</td><td class="n">%d</td></tr>' % (e(name), n, has))
    p.append("</table></div>")
    folders = Counter(i["rel"].split("/")[0] if "/" in i["rel"] else "." for i in swap)
    if folders:
        gone = {os.path.relpath(t, her.photos) for t in plan["emptied"]}
        p.append('<div class="wide"><table class="sum"><tr><th>Her folder</th><th>Copies</th><th>Afterwards</th></tr>')
        for name, n in folders.most_common():
            p.append('<tr><td>%s</td><td class="n">%d</td><td>%s</td></tr>' % (
                e(name), n, "empty: to her holding folder" if name in gone else "stays (other photos in it)"))
        p.append("</table></div>")
    if swap:
        p.append("<h2>To swap (%d)</h2>" % len(swap))
        p.append('<div class="grid">')
        for it in swap:
            p.append('<div class="card"><div class="pair"><div>%s<div class="lbl">copy</div></div><div>%s'
                     '<div class="lbl">phone</div></div></div>%s<br>%s<br><i>in %s</i>%s</div>' % (
                         img(it["src"]), img(it["phone"]), e(it["rel"]), e(it["phone_rel"]), e(albums_of(it)),
                         ("<br>" + e(it["origin"])) if it.get("origin") else ""))
        p.append("</div>")
    plain = [it for it in left if not it.get("phone")]
    look = [it for it in left if it.get("phone")]
    if look:
        p.append("<h2>Left as they are: please look (%d)</h2>" % len(look))
        p.append('<p class="muted">A phone photo of the same moment, but not the same file. Nothing happens to '
                 'these.</p><div class="grid">')
        for it in look:
            p.append('<div class="card"><div class="pair"><div>%s<div class="lbl">album</div></div><div>%s'
                     '<div class="lbl">phone</div></div></div>%s<br><i>%s</i><br>in %s</div>' % (
                         img(it["src"]), img(it["phone"]), e(it["rel"]), e(it["reason"]), e(albums_of(it))))
        p.append("</div>")
    if plain:
        p.append("<h2>Not in her phone backup (%d)</h2>" % len(plain))
        p.append('<details><summary>Her other album photos: they stay as they are</summary><ul class="files">%s'
                 '</ul></details>' % "".join("<li>%s · in %s%s</li>" % (
                     e(it["rel"]), e(albums_of(it)), "" if it["reason"].startswith("not in her phone") else
                     " · " + e(it["reason"])) for it in plain))
    if not items:
        p.append("<p>None of her album photos outside the phone backup: nothing to do.</p>")
    p.append("<h2>Next step</h2><p><code>apply --test</code> swaps one photo (in the album with the most): check "
             "the album in Synology Photos (the photo still there, once) and her "
             "<code>PhotoCleanup/PhoneSwap/holding</code>. Then <code>apply</code>. <code>undo</code> reverses the "
             "last apply. What's New will show the change once (%s added photos, others left the album).</p>"
             % e(her.user))
    p.append("</main></body></html>")
    return "".join(p)


def write_log(side):
    try:
        with open(os.path.join(side.work, "phoneswap.log"), "a", encoding="utf-8") as f:
            f.write("\n".join(pc.LOG_LINES) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# apply

def cmd_apply(args, cfg, scfg):
    her, own = sides(args, cfg, scfg)
    with pc.AsUser(own.pw):
        try:
            with open(os.path.join(own.work, PLAN), encoding="utf-8") as f:
                plan = json.load(f)
        except (OSError, ValueError):
            raise pc.ConfigError("no plan: run scan first")
        lock = pc.Lock(os.path.join(own.work, ".lock"))
        lock.__enter__()
        journal = pc.Journal(own.work)
    try:
        return apply_inner(args, cfg, plan, her, own, journal)
    finally:
        journal.close()
        with pc.AsUser(own.pw):
            if journal.count == 0:
                os.remove(journal.path)
            write_log(own)
            lock.__exit__()


def pick_test(items, emptied):
    """One photo of the album with the most copies, preferably one whose original still has to be added
    (so the test shows that she can add to that album) and whose folder keeps other photos."""
    size = Counter(a["id"] for it in items for a in it["albums"])
    gone = {os.path.basename(t) for t in emptied}
    cand = sorted(items, key=lambda it: (-max(size[a["id"]] for a in it["albums"]),
                                         all(a.get("has_phone") for a in it["albums"]),
                                         it["rel"].split("/")[0] in gone, it["rel"]))
    return cand[:1]


def refusal(err, user):
    if "error 803" in err or "error 609" in err or "error 120" in err:
        return "%s can't add to it (%s): in Synology Photos the album's sharing must let %s add photos" % (
            user, err.split("failed: ")[-1], user)
    return err


def apply_inner(args, cfg, plan, her, own, journal):
    if plan.get("user") != her.user or plan.get("owner") != own.user:
        raise pc.ConfigError("the plan was made for other users: run scan again")
    if plan.get("version") != VERSION:
        raise pc.ConfigError("the plan was made by phoneswap %s, this is %s: run scan again" % (
            plan.get("version"), VERSION))
    items = [i for i in plan["items"] if i["outcome"] == "swap"]
    if args.test:
        items = pick_test(items, plan.get("emptied") or [])
    run_id = journal.run_id
    pc.log("apply%s: %d photo%s from the scan of %s" % (" --test" if args.test else "", len(items),
                                                       "" if len(items) == 1 else "s", plan["created"]))
    lib = Lib(cfg, her.user)
    done, left = Counter(), []
    ready = []
    for it in items:
        if not pc.unchanged(it["src"], it["size"], it["mtime"]):
            if not os.path.lexists(it["src"]):
                done["already done"] += 1
            else:
                left.append((it, "the copy changed since the scan"))
            continue
        if not pc.unchanged(it["phone"], it["phone_size"], it["phone_mtime"]):
            left.append((it, "its phone original changed or is gone since the scan"))
            continue
        try:
            if pc.file_sha1(it["src"]) != it["sha1"] or pc.file_sha1(it["phone"]) != it["sha1"]:
                left.append((it, "copy and phone original are no longer the same file"))
                continue
        except OSError as err:
            left.append((it, "reading: %s" % err))
            continue
        ready.append(it)
    # step 1: the phone originals into the albums
    present, failed, worked = {}, {}, set()
    for it in ready:
        for a in it["albums"]:
            if a["id"] not in present:
                try:
                    present[a["id"]] = lib.album_items(a)
                except pc.ApiError as err:
                    failed[a["id"]] = "listing the album: %s" % err
                    present[a["id"]] = set()
    for it in ready:
        for a in it["albums"]:
            if a["id"] in failed:
                continue
            had = it["phone_item"] in present[a["id"]]
            if not had:
                try:
                    lib.add_to(a, it["phone_item"])
                except pc.ApiError as err:
                    failed[a["id"]] = str(err)
                    pc.log("  album %s: adding refused (%s)" % (a["name"], err))
                    continue
                present[a["id"]].add(it["phone_item"])
                if a["id"] not in worked:
                    worked.add(a["id"])
                    pc.log("  album %s: %s adds to it %s" % (a["name"], her.user,
                                                            "(her album)" if a["own"] else "by its share code"))
                done["originals added to albums"] += 1
            journal.write(op="album", album=a["id"], name=a["name"], own=a["own"], code=a["code"],
                          phone_item=it["phone_item"], added=not had, src=it["src"], phone=it["phone"])
    # check: the original in every album of the copy
    for aid in list(present):
        if aid not in failed:
            a = next(x for it in ready for x in it["albums"] if x["id"] == aid)
            try:
                present[aid] = lib.album_items(a)
            except pc.ApiError as err:
                failed[aid] = "listing the album: %s" % err
    ok = []
    for it in ready:
        missing = [a for a in it["albums"] if a["id"] in failed or it["phone_item"] not in present.get(a["id"], ())]
        if missing:
            partial = [a["name"] for a in it["albums"] if a not in missing and a["id"] not in failed
                       and it["phone_item"] in present.get(a["id"], ())]
            left.append((it, "album %s: %s; the copy stays%s" % (
                ", ".join(a["name"] for a in missing),
                "; ".join(sorted({refusal(failed[a["id"]], her.user) if a["id"] in failed else
                                  "the original is not in it after adding" for a in missing})),
                (" (the original is in %s now as well; undo takes it out)" % ", ".join(partial)) if partial else "")))
        else:
            ok.append(it)
    # step 2: the copies to her holding folder (they leave their albums with it)
    holding = os.path.join(her.work, "holding", run_id)
    with pc.AsUser(her.pw):
        for it in ok:
            dst = os.path.join(holding, "removed", os.path.relpath(it["src"], her.home))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                pc.move(it["src"], dst)
                journal.write(op="move", src=it["src"], dst=dst)
                done["copies to her holding folder"] += 1
            except OSError as err:
                left.append((it, "moving the copy: %s (the original is in the album now as well)" % err))
        # step 3: her folders left without files (the topmost one)
        tops = set()
        for it in ok:
            d = os.path.dirname(it["src"])
            if not (pc.inside(d, her.photos) and d != her.photos and not pc.inside(d, her.phone)
                    and pc.empty_tree(d)):
                continue
            while os.path.dirname(d) != her.photos and pc.empty_tree(os.path.dirname(d)):
                d = os.path.dirname(d)
            tops.add(d)
        for d in sorted(tops):
            if any(t != d and pc.inside(d, t) for t in tops) or not os.path.isdir(d):
                continue
            dst = os.path.join(holding, "emptied", os.path.relpath(d, her.home))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                pc.move(d, dst)
                journal.write(op="move", src=d, dst=dst, folder=True)
                done["empty folders"] += 1
            except OSError as err:
                pc.log("  note: %s is empty, but could not be moved (%s)" % (d, err))
    one = {"originals added to albums": "original added to an album", "copies to her holding folder":
           "copy to her holding folder", "empty folders": "empty folder", "already done": "already done"}
    pc.log("done: %s" % (", ".join("%d %s" % (n, one.get(k, k) if n == 1 else k) for k, n in done.items())
                         or "nothing changed"))
    reasons = Counter(why for _, why in left)
    for why, n in sorted(reasons.items()):
        pc.log("  kept (the copy stays): %d × %s" % (n, why))
    for it, why in left[:30]:
        pc.log("    %s: %s" % (it["rel"], why))
    if args.test:
        for it in ok:
            pc.log("test: %s -> %s in %s" % (it["rel"], it["phone_rel"], ", ".join(a["name"] for a in it["albums"])))
        if journal.count:
            pc.log("test run finished: check the album in Synology Photos and her PhotoCleanup/PhoneSwap/holding; "
                   "'undo' reverses it")
    return 1 if left else 0


# --------------------------------------------------------------------------
# undo

def cmd_undo(args, cfg, scfg):
    her, own = sides(args, cfg, scfg)
    with pc.AsUser(own.pw):
        journals = sorted(pc.glob.glob(os.path.join(own.work, "journal-*.jsonl")), key=pc.journal_order)
        if not journals:
            pc.log("nothing to undo")
            return 0
        path = journals[-1]
        with open(path, encoding="utf-8") as f:
            ops = [json.loads(line) for line in f if line.strip()]
        lock = pc.Lock(os.path.join(own.work, ".lock"))
        lock.__enter__()
    try:
        return undo_inner(cfg, scfg, her, own, path, ops)
    finally:
        with pc.AsUser(own.pw):
            write_log(own)
            lock.__exit__()


def undo_inner(cfg, scfg, her, own, path, ops):
    """The copies back into her folders; once Synology Photos has indexed them, into their albums again;
    then the phone originals that apply had added are taken out. Can run again after a problem."""
    run_id = os.path.basename(path)[len("journal-"):-len(".jsonl")]
    pc.log("undo %s: %d steps" % (os.path.basename(path), len(ops)))
    problems = []
    back = set()
    # 1. folders and copies back (the reverse order)
    with pc.AsUser(her.pw):
        for op in reversed([o for o in ops if o["op"] == "move"]):
            try:
                if os.path.lexists(op["dst"]) and not os.path.lexists(op["src"]):
                    os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
                    pc.move(op["dst"], op["src"])
                    back.add(op["src"])
                elif os.path.lexists(op["src"]) and not os.path.lexists(op["dst"]):
                    back.add(op["src"])          # back already (an earlier undo)
                else:
                    problems.append("can't move back %s" % op["dst"])
            except OSError as err:
                problems.append("moving back %s: %s" % (op["src"], err))
    # 2. the copies into their albums again, then the originals that apply added out of them
    albums = [o for o in ops if o["op"] == "album"]
    if albums:
        lib = Lib(cfg, her.user)
        owner_lib = Lib(cfg, own.user) if own.user != her.user else None
        want = {o["src"] for o in albums if o["src"] in back}
        ids, deadline = {}, time.time() + scfg.wait * 60
        while True:
            for src in sorted(want - set(ids)):
                try:
                    iid = lib.item_id(os.path.relpath(src, her.photos))
                except pc.ApiError:
                    iid = None
                if iid is not None:
                    ids[src] = iid
            if not (want - set(ids)) or time.time() > deadline:
                break
            lib.forget()
            time.sleep(15)
        present = {}
        for o in albums:
            a = {"id": o["album"], "own": o["own"], "code": o["code"], "name": o["name"]}
            try:
                if o["album"] not in present:
                    present[o["album"]] = lib.album_items(a)
                if o["src"] in back:
                    if o["src"] not in ids:
                        raise pc.ApiError("the copy is back but not indexed by Synology Photos yet")
                    if ids[o["src"]] not in present[o["album"]]:
                        lib.add_to(a, ids[o["src"]])
                        present[o["album"]].add(ids[o["src"]])
                elif os.path.lexists(o["src"]):
                    pass                          # the copy never left (apply stopped before)
                if o["added"] and o["phone_item"] in present[o["album"]]:
                    remove_original(lib, owner_lib, a, o["phone_item"])
                    present[o["album"]].discard(o["phone_item"])
            except pc.ApiError as err:
                problems.append("album %s, %s: %s" % (o["name"], os.path.basename(o["src"]), err))
    for p in problems:
        pc.log("  problem: %s" % p)
    if not problems:
        with pc.AsUser(own.pw):
            os.replace(path, path[:-len(".jsonl")] + ".undone")
        base = os.path.join(her.work, "holding", run_id)
        with pc.AsUser(her.pw):
            for d, _dirs, _files in os.walk(base, topdown=False) if os.path.isdir(base) else ():
                if not os.listdir(d):
                    os.rmdir(d)
    pc.log("undo finished%s" % ("" if not problems else " with %d problems (see above); the journal is kept, "
                                "run undo again later" % len(problems)))
    return 1 if problems else 0


def remove_original(lib, owner_lib, a, iid):
    """Out of the album: as her (her album by id, a shared one by its share code), else as its owner."""
    errs = []
    try:
        lib.remove_from(a, iid)
        return
    except pc.ApiError as err:
        errs.append("as %s: %s" % (lib.user, str(err).split("failed: ")[-1]))
    if owner_lib is not None and not a["own"]:
        try:
            owner_lib.api.call(ALBUM_API, "delete_item", 1, id=a["id"], item=[iid])
            return
        except pc.ApiError as err:
            errs.append("as %s: %s" % (owner_lib.user, str(err).split("failed: ")[-1]))
    raise pc.ApiError("taking the phone original out refused (%s); remove it by hand in Synology Photos"
                      % "; ".join(errs))


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Album photos that are a copy of a phone backup photo: swap in the "
                                             "phone original")
    ap.add_argument("command", choices=("scan", "apply", "undo"))
    ap.add_argument("--user", required=True, help="DSM user whose album photos are swapped (e.g. alice)")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file with [phoneswap]")
    ap.add_argument("--test", action="store_true", help="apply: one photo")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("phoneswap %s %s --user %s%s (photocleanup %s)" % (VERSION, args.command, args.user,
                                                            " --test" if args.test else "", pc.VERSION))
    try:
        if xc.version_tuple(pc.VERSION) < NEEDS_PHOTOCLEANUP:
            raise pc.ConfigError("photocleanup.py %s is too old (1.7.6 or later needed)" % pc.VERSION)
        if os.geteuid() != 0:
            raise pc.ConfigError("run it as root (Task Scheduler, user root): it works in both homes")
        cfg = pc.Config(args.config)
        scfg = SwapConfig(args.config)
        if args.command == "scan":
            return cmd_scan(args, cfg, scfg)
        if args.command == "apply":
            return cmd_apply(args, cfg, scfg)
        return cmd_undo(args, cfg, scfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
