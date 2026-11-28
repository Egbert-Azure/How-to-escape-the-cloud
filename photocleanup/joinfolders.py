#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
joinfolders.py 1.0.1 - one user's folders into a folder of another user's
(e.g. alice's photos of a trip into bob's folder of that trip), without
keeping anything twice.

Each photo in her folders is compared with all of his Photos, with the same
checks as photocleanup (the same file; the same camera and moment, clearly
the same photo):
  * he has it already (as good or better): her copy goes to her holding folder;
  * hers is the better copy (more pixels, same shape): it replaces his, under
    his name and in his place, so his albums keep it; his old version goes to
    his holding folder, her copy to hers;
  * another version of a moment he has (edit, crop, burst): same_moment
    decides (holding: her copy to her holding folder; review: listed);
  * he doesn't have it: it goes into his folder (written with his rights and
    checked), then her copy to her holding folder;
  * listed, not touched: unclear cases, photos in an album (moving them would
    take them out of it) and videos (they belong in his Videos folder).
A folder of hers left without files goes to her holding folder as well.
Nothing is deleted.

  joinfolders.py scan  --user alice --config <settings>         read-only: report.html
  joinfolders.py apply --user alice --config <settings> --test  one photo of each kind
  joinfolders.py apply --user alice --config <settings>         everything in the plan
  joinfolders.py undo  --user alice --config <settings>         reverses the last apply

--user is the one whose folders are joined into the other's. Settings:
  [join]          to = bob
  [join folders]  <her folder in her Photos> = <his folder in his Photos>
Report, plan and journal: PhotoCleanup/Join/ in his home; her copies:
PhotoCleanup/Join/holding/<run>/ in her home; his old versions:
PhotoCleanup/Join/holding/<run>/replaced/ in his. Run it from DSM's Task
Scheduler as root (it works in both homes, each with that user's rights).

Needs photocleanup.py (1.7.6 or later) and crosscheck.py in the same folder.
Egbert H. Schroeer. MIT license, see LICENSE.
"""

import argparse
import configparser
import datetime as dt
import html
import json
import os
import sys
import time
from collections import OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import crosscheck as xc
except ImportError:
    sys.stderr.write("joinfolders.py needs crosscheck.py and photocleanup.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)
pc = xc.pc

__author__ = "Egbert H. Schroeer"
VERSION = "1.0.1"
NEEDS_PHOTOCLEANUP = (1, 7, 6)
WORK_SUB = "Join"
PLAN = "plan.json"
OUTCOMES = OrderedDict([
    ("have", "he has it already: her copy to her holding folder"),
    ("replace", "hers is better: replaces his copy (same name and place)"),
    ("version", "another version of a moment he has: her copy to her holding folder"),
    ("move", "into his folder"),
    ("left", "left where it is (see the reason)"),
])


class JoinConfig(object):
    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        cp.optionxform = str                    # folder names keep their capitals
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    cp.read_file(f)
            except configparser.Error as e:
                raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
        self.to = cp.get("join", "to", fallback="").strip()
        self.folders = OrderedDict()
        if cp.has_section("join folders"):
            for key, value in cp.items("join folders"):
                k, v = key.strip().strip("/"), value.strip().strip("/")
                if k and v:
                    self.folders[k] = v
        if not self.to:
            raise pc.ConfigError("[join] to = <user name> is missing in the settings")
        if not self.folders:
            raise pc.ConfigError("[join folders] lists no folders (her folder = his folder)")


class Side(object):
    pass


def sides(args, cfg, jcfg):
    giv = Side()
    ctx = pc.setup(args, cfg)
    giv.user, giv.pw, giv.home, giv.photos = args.user, ctx.pw, ctx.home, ctx.photos
    rec = Side()
    rec.user = jcfg.to
    rec.pw, rec.home, rec.photos = xc.home_of(jcfg.to)
    if rec.home == giv.home:
        raise pc.ConfigError("to = %s is the same user" % jcfg.to)
    giv.work = os.path.join(giv.home, cfg.work_folder, WORK_SUB)
    rec.work = os.path.join(rec.home, cfg.work_folder, WORK_SUB)
    return giv, rec


def folder_pairs(giv, rec, jcfg):
    """[(her folder, his folder)] that exist; the others are logged."""
    pairs = []
    for hers, his in jcfg.folders.items():
        src = os.path.normpath(os.path.join(giv.photos, hers))
        dst = os.path.normpath(os.path.join(rec.photos, his))
        bad = None
        if not pc.inside(src, giv.photos) or src == giv.photos or not os.path.isdir(src) or os.path.islink(src):
            bad = "%s's folder %s not found" % (giv.user, hers)
        elif not pc.inside(dst, rec.photos) or dst == rec.photos or not os.path.isdir(dst) or os.path.islink(dst):
            bad = "%s's folder %s not found (it must exist already)" % (rec.user, his)
        if bad:
            pc.log("note: %s, skipped" % bad)
        else:
            pairs.append((src, dst))
    return pairs


# --------------------------------------------------------------------------
# scan

def cmd_scan(args, cfg, jcfg):
    t0 = time.time()
    giv, rec = sides(args, cfg, jcfg)
    pairs = folder_pairs(giv, rec, jcfg)
    albums, albums_ok, album_note = {}, not cfg.check_albums, ""
    if cfg.check_albums:
        try:
            albums, n_albums, _ = pc.load_albums(cfg, giv.user, giv.photos)
            albums_ok = True
            pc.log("%d albums of %s checked, %d of her photos in them" % (n_albums, giv.user, len(albums)))
        except pc.ApiError as e:
            album_note = "albums of %s could NOT be checked (%s): apply will refuse to run" % (giv.user, e)
            pc.log(album_note)
    # his library: all of his Photos except his phone backup (as in his own cleanup)
    skip = {os.path.join(rec.home, cfg.work_folder), os.path.join(rec.photos, "MobileBackup")}
    for k in cfg.keep_as_is:
        skip.add(k if k.startswith("/") else os.path.join(rec.home, k))
    skip = [os.path.realpath(p) for p in skip]
    his_cache = pc.Cache(os.path.join(rec.home, cfg.work_folder, "cache.json"))     # read only, never saved
    lib = pc.Library(rec.photos, cfg)
    lib.photo_tops = set(pc.top_dirs(rec.photos))
    for path, st in pc.walk_files(rec.photos, skip):
        if pc.kind_of(os.path.splitext(path)[1][1:].lower()) is not None:
            lib.add(pc.Entry(path, his_cache.lookup(path, st), True), events=True)
    lib.build_ranges()
    pc.log("%s: %d photos and videos in his Photos (%d files read)" % (rec.user, lib.count, his_cache.parsed))
    # her folders, decided like a sort folder of his
    cfg.album_copies = "review"        # leaving her Photos would take a photo out of its albums
    her_cache = pc.Cache(os.path.join(giv.home, cfg.work_folder, "cache.json"))     # read only, never saved
    planner = pc.Planner(cfg, lib, albums, her_cache, rec.photos)
    dest_of = {}
    for src, dst in pairs:
        name = os.path.relpath(src, giv.photos)
        dest_of[name] = dst
        planner.run(src, "sort", name)
    items = []

    def item(source, entry, outcome, reason, match=None):
        rec_ = entry.rec
        it = {"src": entry.file, "source": source, "size": rec_["s"], "mtime": rec_["m"], "outcome": outcome,
              "reason": reason, "date": rec_.get("d", ""), "kind": rec_.get("k") or "",
              "albums": albums.get(entry.file, [])}
        if match is not None:
            m = match.where()
            it["match"] = m
            it["match_size"], it["match_mtime"] = match.rec["s"], match.rec["m"]
            it["match_dims"] = "%sx%s" % (match.rec.get("w") or "?", match.rec.get("h") or "?")
        it["dims"] = "%sx%s" % (rec_.get("w") or "?", rec_.get("h") or "?")
        if outcome == "move":
            it["dest"] = os.path.join(dest_of[source], os.path.basename(entry.file))
        items.append(it)

    def placed(source, entry, reason):
        if entry.rec.get("k") == "video":
            item(source, entry, "left", "a video: in your folders videos go to Videos/<event>/RAW (move it by hand)")
        elif albums.get(entry.file):
            item(source, entry, "left", "in album %s: moving it to %s's folder would take it out of the album"
                 % (", ".join('"%s"' % a for a in albums[entry.file][:3]), rec.user))
        else:
            item(source, entry, "move", reason)

    for a in planner.actions:
        if a.kind in ("remove", "junk", "discard"):
            item(a.source, a.entry, "have", a.reason, a.match if a.kind == "remove" else None)
        elif a.kind == "version":
            item(a.source, a.entry, "version", a.reason, a.match)
        elif a.kind == "upgrade":
            if a.match is None or not pc.inside(a.match.file, rec.photos):
                item(a.source, a.entry, "left", "better copy, but its match is not in %s's Photos" % rec.user)
            else:
                item(a.source, a.entry, "replace", a.reason, a.match)
        elif a.kind in ("add", "new", "undated", "video"):
            placed(a.source, a.entry, "not in %s's folders" % rec.user)
        elif a.kind == "review" and a.reason.startswith("fits more than one folder"):
            placed(a.source, a.entry, "not in %s's folders" % rec.user)
        else:
            item(a.source, a.entry, "left", a.reason, a.match)
    for source, entry in planner.pending:
        placed(source, entry, "not in %s's folders" % rec.user)
    for waiting in planner.scans.values():
        for source, entry, _nt in waiting:
            placed(source, entry, "not in %s's folders" % rec.user)
    plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"),
            "giver": giv.user, "receiver": rec.user, "albums_ok": albums_ok,
            "pairs": [[s, d] for s, d in pairs], "items": items}
    report = build_report(plan, giv, rec, album_note, time.time() - t0, cfg)
    with pc.AsUser(rec.pw):
        os.makedirs(rec.work, exist_ok=True)
        with open(os.path.join(rec.work, PLAN), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
        with open(os.path.join(rec.work, "report.html"), "w", encoding="utf-8") as f:
            f.write(report)
        for src, dst in pairs:
            name = os.path.relpath(src, giv.photos)
            its = [i for i in items if i["source"] == name]
            n = defaultdict(int)
            for i in its:
                n[i["outcome"]] += 1
            pc.log("%s (%d) -> %s: %s" % (name, len(its), os.path.basename(dst), ", ".join(
                "%d %s" % (n[o], {"have": "he has", "replace": "better than his", "version": "other versions",
                                  "move": "into his folder", "left": "left"}[o]) for o in OUTCOMES if n[o])
                or "nothing"))
        pc.log("report: %s" % os.path.join(rec.work, "report.html"))
        write_log(rec)
    return 0


def build_report(plan, giv, rec, album_note, seconds, cfg):
    e = html.escape
    thumbs = pc.Thumbs(cfg.report_thumbnails)
    items = plan["items"]

    def rel(path):
        for home, label in ((giv.home, "%s: " % giv.user), (rec.home, "%s: " % rec.user)):
            if pc.inside(path, home):
                return label + os.path.relpath(path, home)
        return path

    def img(path):
        uri = thumbs.src(path)
        return ('<img src="%s" alt="">' % uri) if uri else '<div class="noimg">no preview</div>'

    def card(it, pair):
        out = '<div class="card">'
        if pair and it.get("match"):
            out += ('<div class="pair"><div>%s<div class="lbl">%s %s</div></div><div>%s<div class="lbl">%s %s</div>'
                    '</div></div>' % (img(it["src"]), e(giv.user), e(it["dims"]), img(it["match"]), e(rec.user),
                                      e(it.get("match_dims", ""))))
            out += "%s<br>%s<br><i>%s</i>" % (e(rel(it["src"])), e(rel(it["match"])), e(it["reason"]))
        else:
            out += img(it["src"]) + "%s<br>%s<br><i>%s</i>" % (e(rel(it["src"])), e((it["date"] or "")[:16]),
                                                               e(it["reason"]))
        return out + "</div>"

    parts = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             '<title>Join folders</title><style>%s</style></head><body><main>' % pc.CSS]
    parts.append("<h1>%s's folders into %s's</h1>" % (e(giv.user), e(rec.user)))
    parts.append('<p class="muted">%s · %d min · read-only, nothing was changed.</p>' % (
        e(plan["created"].replace("T", " ")), round(seconds / 60.0)))
    if album_note:
        parts.append('<div class="warn">%s</div>' % e(album_note))
    parts.append('<div class="wide"><table class="vids"><tr><th>%s\'s folder</th><th>%s\'s folder</th>'
                 '<th>Photos</th><th>He has them</th><th>Better than his</th><th>Other versions</th>'
                 '<th>Into his folder</th><th>Left</th></tr>' % (e(giv.user), e(rec.user)))
    for src, dst in plan["pairs"]:
        name = os.path.relpath(src, giv.photos)
        n = defaultdict(int)
        for i in items:
            if i["source"] == name:
                n[i["outcome"]] += 1
        parts.append('<tr><td class="f">%s</td><td class="f">%s</td><td class="n">%d</td><td class="n">%d</td>'
                     '<td class="n">%d</td><td class="n">%d</td><td class="n">%d</td><td class="n">%d</td></tr>' % (
                         e(name), e(os.path.relpath(dst, rec.photos)), sum(n.values()), n["have"], n["replace"],
                         n["version"], n["move"], n["left"]))
    parts.append("</table></div>")
    sections = [
        ("have", "%s has them already" % rec.user, True,
         "Her copy goes to her holding folder. Where his copy is, and why it counts as the same photo:"),
        ("replace", "Better than %s's copy" % rec.user, True,
         "Hers has more pixels: it replaces his copy under his name and in his place (his albums keep it); "
         "his old version goes to his holding folder."),
        ("version", "Other versions of a moment %s has" % rec.user, True,
         "An edit, crop or second shot of a photo he has; his stays (same_moment = holding)."),
        ("move", "Into %s's folder" % rec.user, False, "Not in his folders yet."),
        ("left", "Left where they are", True, "Nothing happens to these; decide by hand."),
    ]
    for outcome, title, pair, note in sections:
        its = [i for i in items if i["outcome"] == outcome]
        if not its:
            continue
        parts.append("<h2>%s (%d)</h2><p class=\"muted\">%s</p>" % (e(title), len(its), e(note)))
        by_src = OrderedDict()
        for i in sorted(its, key=lambda x: (x["source"], x["src"])):
            by_src.setdefault(i["source"], []).append(i)
        for name, group in by_src.items():
            parts.append('<details%s><summary>%s (%d)</summary><div class="grid" style="margin-top:8px">%s</div>'
                         '</details>' % (" open" if outcome == "left" else "", e(name), len(group),
                                         "".join(card(i, pair) for i in group)))
    parts.append("<h2>Next step</h2><p><code>apply --test</code> takes one photo of each kind: check it in "
                 "%s's folder and in %s's <code>PhotoCleanup/Join/holding</code>. Then <code>apply</code>. "
                 "<code>undo</code> reverses the last apply.</p>" % (e(rec.user), e(giv.user)))
    parts.append("</main></body></html>")
    return "".join(parts)


def write_log(side):
    try:
        with open(os.path.join(side.work, "joinfolders.log"), "a", encoding="utf-8") as f:
            f.write("\n".join(pc.LOG_LINES) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# apply

def her_holding(giv, run_id, part, path):
    return os.path.join(giv.work, "holding", run_id, part, os.path.relpath(path, giv.home))


def to_her_holding(giv, run_id, part, src, journal):
    dst = her_holding(giv, run_id, part, src)
    with pc.AsUser(giv.pw):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        pc.move(src, dst)
    journal.write(op="move", side="giver", src=src, dst=dst)


def copy_into(it, rec, journal):
    """Her photo into his folder, written with his rights, checked; returns the new path."""
    src = it["src"]
    sha = pc.file_sha1(src)                    # read as root
    st = os.stat(src)
    with open(src, "rb") as fi:
        with pc.AsUser(rec.pw):
            folder = os.path.dirname(it["dest"])
            if not os.path.isdir(folder):
                raise OSError("%s's folder %s is gone" % (rec.user, folder))
            name = pc.unique_name(os.path.basename(it["dest"]), {n.lower() for n in os.listdir(folder)})
            dest = os.path.join(folder, name)
            tmp = os.path.join(folder, ".join-%s" % name)
            try:
                with open(tmp, "wb") as fo:
                    pc.shutil.copyfileobj(fi, fo, 1 << 20)
                    fo.flush()
                    os.fsync(fo.fileno())
                os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
                if pc.file_sha1(tmp) != sha:
                    raise OSError("the copy differs from the original")
                os.rename(tmp, dest)
            except Exception:
                if os.path.lexists(tmp):
                    os.remove(tmp)
                raise
    journal.write(op="copy", src=src, dest=dest)
    return dest


def replace_his(it, rec, run_id, journal):
    """Hers replaces his copy in place (same file, so his albums keep it); his old version to his holding."""
    target = it["match"]
    if not pc.unchanged(target, it["match_size"], it["match_mtime"]):
        raise OSError("%s's copy changed since the scan" % rec.user)
    sha = pc.file_sha1(it["src"])
    backup = os.path.join(rec.work, "holding", run_id, "replaced", os.path.relpath(target, rec.home))
    with open(it["src"], "rb") as fi:
        with pc.AsUser(rec.pw):
            os.makedirs(os.path.dirname(backup), exist_ok=True)
            pc.shutil.copy2(target, backup)
            journal.write(op="replace", target=target, backup=backup)    # first, so undo can restore
            with open(target, "r+b") as fo:
                pc.shutil.copyfileobj(fi, fo, 1 << 20)
                fo.truncate()
                fo.flush()
                os.fsync(fo.fileno())
            if pc.file_sha1(target) != sha:
                raise OSError("his copy does not match hers after writing (his old version is in holding)")


def cmd_apply(args, cfg, jcfg):
    giv, rec = sides(args, cfg, jcfg)
    with pc.AsUser(rec.pw):
        try:
            with open(os.path.join(rec.work, PLAN), encoding="utf-8") as f:
                plan = json.load(f)
        except (OSError, ValueError):
            raise pc.ConfigError("no plan: run scan first")
        lock = pc.Lock(os.path.join(rec.work, ".lock"))
        lock.__enter__()
        journal = pc.Journal(rec.work)
    try:
        return apply_inner(args, cfg, plan, giv, rec, journal)
    finally:
        journal.close()
        with pc.AsUser(rec.pw):
            if journal.count == 0:
                os.remove(journal.path)
            write_log(rec)
            lock.__exit__()


def apply_inner(args, cfg, plan, giv, rec, journal):
    if plan.get("giver") != giv.user or plan.get("receiver") != rec.user:
        raise pc.ConfigError("the plan was made for other users: run scan again")
    if plan.get("version") != VERSION:
        raise pc.ConfigError("the plan was made by joinfolders %s, this is %s: run scan again" % (
            plan.get("version"), VERSION))
    if not plan.get("albums_ok"):
        raise pc.ConfigError("the scan could not check the albums: run scan again")
    items = [i for i in plan["items"] if i["outcome"] != "left"]
    if args.test:
        seen, picked = set(), []
        for i in items:
            if i["outcome"] not in seen:
                seen.add(i["outcome"])
                picked.append(i)
        items = picked
    run_id = journal.run_id
    pc.log("apply%s: %d photos from the scan of %s" % (" --test" if args.test else "", len(items), plan["created"]))
    done, problems = defaultdict(int), []
    for it in items:
        src = it["src"]
        try:
            if not pc.unchanged(src, it["size"], it["mtime"]):
                if not os.path.lexists(src):
                    done["already done"] += 1
                else:
                    problems.append((it, "changed since the scan"))
                continue
            if it["outcome"] in ("have", "version"):
                to_her_holding(giv, run_id, "removed" if it["outcome"] == "have" else "versions", src, journal)
            elif it["outcome"] == "move":
                dest = copy_into(it, rec, journal)
                to_her_holding(giv, run_id, "moved", src, journal)
                it["done_dest"] = dest
            elif it["outcome"] == "replace":
                replace_his(it, rec, run_id, journal)
                to_her_holding(giv, run_id, "removed", src, journal)
            done[it["outcome"]] += 1
            if args.test:
                pc.log("  test %-8s %s%s" % (it["outcome"], os.path.relpath(src, giv.home),
                                             " -> " + os.path.relpath(it.get("done_dest") or it.get("match") or "",
                                                                      rec.home)
                                             if it["outcome"] in ("move", "replace") else ""))
        except OSError as err:
            problems.append((it, str(err)))
    # her folders left without files: to her holding folder too (the topmost one)
    if not args.test:
        for src_root, _dst in plan["pairs"]:
            d = src_root
            if not pc.empty_tree(d):
                continue
            while os.path.dirname(d) != giv.photos and pc.empty_tree(os.path.dirname(d)):
                d = os.path.dirname(d)
            if not os.path.isdir(d):
                continue
            try:
                to_her_holding(giv, run_id, "emptied", d, journal)
                done["empty folders"] += 1
            except OSError as err:
                pc.log("  note: %s is empty, but could not be moved (%s)" % (d, err))
    names = {"have": "he had them (hers to holding)", "replace": "replaced his smaller copy",
             "version": "other versions to holding", "move": "into his folder"}
    pc.log("done: %s" % (", ".join("%d %s" % (n, names.get(k, k)) for k, n in done.items()) or "nothing changed"))
    for it, why in problems:
        pc.log("  not done: %s: %s" % (os.path.relpath(it["src"], giv.home), why))
    left = sum(1 for i in plan["items"] if i["outcome"] == "left")
    if left and not args.test:
        pc.log("left where they are (see the report): %d" % left)
    if args.test and journal.count:
        pc.log("test run finished: check these in Synology Photos; 'undo' reverses them")
    return 1 if problems else 0


# --------------------------------------------------------------------------
# undo

def cmd_undo(args, cfg, jcfg):
    giv, rec = sides(args, cfg, jcfg)
    with pc.AsUser(rec.pw):
        journals = sorted(pc.glob.glob(os.path.join(rec.work, "journal-*.jsonl")), key=pc.journal_order)
        if not journals:
            pc.log("nothing to undo")
            return 0
        path = journals[-1]
        with open(path, encoding="utf-8") as f:
            ops = [json.loads(line) for line in f if line.strip()]
    run_id = os.path.basename(path)[len("journal-"):-len(".jsonl")]
    pc.log("undo %s: %d steps" % (os.path.basename(path), len(ops)))
    problems = []
    for op in reversed(ops):
        try:
            if op["op"] == "move":                         # her side
                with pc.AsUser(giv.pw):
                    if os.path.lexists(op["dst"]) and not os.path.lexists(op["src"]):
                        os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
                        pc.move(op["dst"], op["src"])
                    else:
                        problems.append("can't move back %s" % op["dst"])
            elif op["op"] == "copy":                       # his side: the copy goes to his holding folder
                with pc.AsUser(rec.pw):
                    if os.path.lexists(op["dest"]):
                        dst = os.path.join(rec.work, "holding", run_id, "undone",
                                           os.path.relpath(op["dest"], rec.home))
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        pc.move(op["dest"], dst)
            elif op["op"] == "replace":                    # his side: his old version back
                with pc.AsUser(rec.pw):
                    pc.reverse_op(op)
        except OSError as err:
            problems.append("%s: %s" % (op.get("src") or op.get("dest") or op.get("target"), err))
    for p in problems:
        pc.log("  problem: %s" % p)
    with pc.AsUser(rec.pw):
        if not problems:
            os.replace(path, path[:-len(".jsonl")] + ".undone")
        write_log(rec)
    for base in (os.path.join(giv.work, "holding", run_id),):
        with pc.AsUser(giv.pw):
            for d, _dirs, _files in os.walk(base, topdown=False) if os.path.isdir(base) else ():
                if not os.listdir(d):
                    os.rmdir(d)
    pc.log("undo finished%s" % (" with %d problems" % len(problems) if problems else ""))
    return 1 if problems else 0


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="One user's folders into a folder of another user's, without copies twice")
    ap.add_argument("command", choices=("scan", "apply", "undo"))
    ap.add_argument("--user", required=True, help="DSM user whose folders are joined into the other's")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file with [join] and [join folders]")
    ap.add_argument("--test", action="store_true", help="apply: one photo of each kind")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("joinfolders %s %s --user %s%s (photocleanup %s)" % (VERSION, args.command, args.user,
                                                               " --test" if args.test else "", pc.VERSION))
    try:
        if xc.version_tuple(pc.VERSION) < NEEDS_PHOTOCLEANUP:
            raise pc.ConfigError("photocleanup.py %s is too old (1.7.6 or later needed)" % pc.VERSION)
        if os.geteuid() != 0:
            raise pc.ConfigError("run it as root (Task Scheduler, user root): it works in both homes")
        cfg = pc.Config(args.config)
        jcfg = JoinConfig(args.config)
        if args.command == "scan":
            return cmd_scan(args, cfg, jcfg)
        if args.command == "apply":
            return cmd_apply(args, cfg, jcfg)
        return cmd_undo(args, cfg, jcfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
