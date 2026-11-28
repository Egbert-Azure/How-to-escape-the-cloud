#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
orient.py 1.0.1 - turns sideways photos upright for good, in the file itself.

Cameras without a tilt sensor (e.g. older compact cameras) store every
upright shot sideways. Synology Photos lets only a photo's owner rotate it,
and keeps the turn in its own database. This script writes the turn into the
file instead: the EXIF orientation note that every viewer follows (Synology
Photos, Windows, phones). The picture itself is not touched.

  orient.py scan  --user alice --camera c740uz       read-only: a page with the
  orient.py scan  --user alice --folder "2018-04 Lake Trip"
        photos that may be sideways (as stored: wider than tall, no turn
        noted yet), from that camera or that folder. Click each sideways
        photo until it stands upright (1x right, 2x upside down, 3x left),
        then "Save the list": orient-<user>.txt. Put it next to orient.py.
  orient.py apply --user alice --test   turns the first photo of the list
  orient.py apply --user alice          turns all photos of the list
  orient.py undo  --user alice          reverses the last apply

Per photo: a copy of the file as it was goes to the holding folder
(PhotoCleanup/Orient/holding/<run>/), then the orientation note is written
into the file where it is (same file, so Synology Photos keeps it in its
albums), then checked: the new note, the same picture data. A photo whose
note changed since the scan is left as it is. Applying a list twice does
nothing the second time. Work folder: PhotoCleanup/Orient/ in the user's
home (report, journal, holding). Run it from DSM's Task Scheduler as root.

Needs photocleanup.py (1.7.6 or later) and crosscheck.py in the same folder.
Egbert H. Schroeer. MIT license, see LICENSE.
"""

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import struct
import sys
import time
import unicodedata
from collections import OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import crosscheck as xc
except ImportError:
    sys.stderr.write("orient.py needs crosscheck.py and photocleanup.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)
pc = xc.pc

VERSION = "1.0.1"
NEEDS_PHOTOCLEANUP = (1, 7, 6)
WORK_SUB = "Orient"
LIST = "orient-%s.txt"
THUMB_BUDGET = 6000
DEG = {1: 0, 6: 90, 3: 180, 8: 270}           # EXIF orientation -> clockwise turn when shown
ORIENT = {v: k for k, v in DEG.items()}
WORDS = {90: "right", 180: "180", 270: "left"}
TURN = {v: k for k, v in WORDS.items()}
LINE_RE = re.compile(r"^(.+?)\s*=\s*(right|left|180)\s*\(\s*(\d)\s*->\s*(\d)\s*\)\s*$", re.I)


# --------------------------------------------------------------------------
# The orientation note

def segments(data):
    return pc.jpeg_segments(data)


def read_orientation(data):
    """(orientation 1-8 or None if not noted, 'xmp' if an XMP block names one)."""
    o, xmp = None, False
    for m, s, en in segments(data):
        if m != 0xE1:
            continue
        body = data[s + 4:en]
        if body[:6] == b"Exif\0\0" and o is None:
            tiff = body[6:]
            try:
                t = pc.Tiff(lambda off, n: tiff[off:off + n])
                ifd0, _ = t.ifd(t.ifd0)
                if 0x112 in ifd0:
                    v = t.ints(ifd0[0x112])
                    o = v[0] if v else None
            except (ValueError, struct.error):
                pass
        elif b"tiff:Orientation" in body:
            xmp = True
    return o, xmp


def with_orientation(data, new_o):
    """(new file bytes with orientation new_o, how): 'patch' (the note changed where it is),
    'ifd' (a copy of the first EXIF block with the note added, appended to the EXIF data;
    everything else stays where it is) or 'exif' (a small EXIF block with only the note)."""
    segs = segments(data)
    app1 = [(s, en) for m, s, en in segs if m == 0xE1 and data[s + 4:s + 10] == b"Exif\0\0"]
    if app1:
        s, en = app1[0]
        base = s + 10
        tiff = data[base:en]
        if tiff[:2] not in (b"II", b"MM"):
            raise ValueError("EXIF data not understood")
        e = "<" if tiff[:2] == b"II" else ">"
        ifd0_off = struct.unpack(e + "I", tiff[4:8])[0]
        entries, nxt = pc.raw_ifd(lambda off, n: tiff[off:off + n], e, ifd0_off)
        for i, (tag, raw) in enumerate(entries):
            if tag == 0x112:
                typ, cnt = struct.unpack(e + "HI", raw[2:8])
                if typ != 3 or cnt != 1:
                    raise ValueError("orientation note of an unusual kind")
                at = base + ifd0_off + 2 + 12 * i + 8
                new = bytearray(data)
                new[at:at + 2] = struct.pack(e + "H", new_o)
                return bytes(new), "patch"
        pad = len(tiff) % 2
        new_ifd0 = len(tiff) + pad
        ents = sorted(entries + [(0x112, struct.pack(e + "HHIHH", 0x112, 3, 1, new_o, 0))], key=lambda x: x[0])
        ifd = struct.pack(e + "H", len(ents)) + b"".join(r for _, r in ents) + struct.pack(e + "I", nxt)
        new_tiff = tiff[:4] + struct.pack(e + "I", new_ifd0) + tiff[8:] + b"\0" * pad + ifd
        if len(new_tiff) + 8 > 65535:
            raise ValueError("the EXIF block would get too large")
        seg = b"\xff\xe1" + struct.pack(">H", len(new_tiff) + 8) + b"Exif\0\0" + new_tiff
        return data[:s] + seg + data[en:], "ifd"
    at = 2
    for m, s, en in segs:
        if m == 0xE0:                              # after JFIF/APP0
            at = en
        else:
            break
    tiff = (b"MM\0*" + struct.pack(">I", 8) + struct.pack(">H", 1)
            + struct.pack(">HHIHH", 0x112, 3, 1, new_o, 0) + struct.pack(">I", 0))
    seg = b"\xff\xe1" + struct.pack(">H", len(tiff) + 8) + b"Exif\0\0" + tiff
    return data[:at] + seg + data[at:], "exif"


def sha1(data):
    return hashlib.sha1(data).hexdigest()


def picture_hash(data):
    """sha1 of the image data from the start of the scan to the end (the picture, without the notes)."""
    i = 2
    for _m, _s, en in segments(data):
        i = en
    k = data.find(b"\xff\xda", i)
    return sha1(data[k:]) if k >= 0 else ""


# --------------------------------------------------------------------------
# scan

def skip_roots(ctx, cfg):
    out = []
    for x in list(cfg.keep_as_is) + list(cfg.backup_folders) + list(cfg.sort_folders):
        p = x if x.startswith("/") else os.path.join(ctx.home, x)
        out.append(os.path.normpath(p))
    out.append(os.path.normpath(ctx.work))
    return out


def find_top(photos, name):
    want = pc.norm_name(name.strip().strip("/"))
    for n in sorted(os.listdir(photos)):
        p = os.path.join(photos, n)
        if pc.norm_name(n) == want and os.path.isdir(p) and not os.path.islink(p):
            return p
    return None


def cmd_scan(args, cfg):
    t0 = time.time()
    ctx = pc.setup(args, cfg)
    if not args.camera and not args.folder:
        raise pc.ConfigError("say which photos: --camera <part of the camera name, e.g. c740uz> or --folder "
                             "\"<folder in Photos>\"")
    root = ctx.photos
    if args.folder:
        root = find_top(ctx.photos, args.folder)
        if root is None:
            raise pc.ConfigError("folder %r not found in %s's Photos" % (args.folder, args.user))
    cam = (args.camera or "").lower().strip()
    work = os.path.join(ctx.work, WORK_SUB)
    cache = pc.Cache(os.path.join(ctx.work, "cache.json"))          # read only, never saved
    found, seen, turned, other_cam = [], 0, 0, defaultdict(int)
    for path, st in pc.walk_files(root, skip_roots(ctx, cfg)):
        if os.path.splitext(path)[1][1:].lower() not in pc.JPEG_EXT:
            continue
        seen += 1
        r = cache.lookup(path, st)
        model = (r.get("model") or "").lower()
        if cam and cam not in model:
            continue
        try:
            with open(path, "rb") as f:
                head = f.read(256 * 1024)
            o, xmp = read_orientation(head)
        except (OSError, ValueError):
            continue
        if xmp:
            other_cam["an XMP orientation note (left alone)"] += 1
            continue
        if o not in (None, 1):
            turned += 1
            continue
        w, h = r.get("w") or 0, r.get("h") or 0
        if not w or not h or w <= h:
            continue
        rel = os.path.relpath(path, ctx.photos)
        found.append({"rel": rel, "path": path, "o": o or 1, "noted": o is not None, "date": (r.get("d") or "")[:16],
                      "model": model})
    found.sort(key=lambda x: (os.path.dirname(x["rel"]).lower(), os.path.basename(x["rel"]).lower()))
    with pc.AsUser(ctx.pw):
        os.makedirs(work, exist_ok=True)
        page = report(found, args, ctx, seen, turned, time.time() - t0)
        with open(os.path.join(work, "report.html"), "w", encoding="utf-8") as f:
            f.write(page)
        folders = OrderedDict()
        for x in found:
            folders.setdefault(os.path.dirname(x["rel"]) or ".", 0)
            folders[os.path.dirname(x["rel"]) or "."] += 1
        pc.log("%d photos read; %d may be sideways (wider than tall, no turn noted)%s in %d folders; %d have a turn "
               "noted already" % (seen, len(found), " from a camera named like %r" % cam if cam else "",
                                  len(folders), turned))
        for k, n in other_cam.items():
            pc.log("  %d with %s" % (n, k))
        for folder, n in folders.items():
            pc.log("  %4d  %s" % (n, folder))
        pc.log("report: %s" % os.path.join(work, "report.html"))
        pc.log("next: click the sideways photos in the report, 'Save the list', put %s next to orient.py, then "
               "'apply --user %s --test'" % (LIST % args.user, args.user))
        write_log(work)
    return 0


def report(found, args, ctx, seen, turned, seconds):
    e = html.escape
    thumbs = pc.Thumbs(THUMB_BUDGET)
    made = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    what = ("camera named like '%s'" % args.camera) if args.camera else ""
    if args.folder:
        what = (what + ", " if what else "") + "folder '%s'" % args.folder
    p = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1">'
         '<title>Turn photos upright</title><style>%s%s</style></head><body><main>' % (pc.CSS, EXTRA_CSS)]
    p.append("<h1>Turn %s's photos upright</h1>" % e(args.user))
    p.append('<p class="muted">%s · orient %s · %s · %d photos read, <b>%d</b> may be sideways · %d s · read-only, '
             'nothing was changed.</p>' % (e(made), VERSION, e(what), seen, len(found), round(seconds)))
    p.append('<div class="how"><b>Click each sideways photo until it stands upright</b> (1× right, 2× upside down, '
             '3× left, 4× back). Then <b>Save the list</b>: it downloads <code>%s</code>. Put that file into '
             '<code>Scripts/photocleanup</code> (next to orient.py; if the browser named it '
             '<code>%s</code>, rename it) and run <code>apply --user %s --test</code>. Your clicks are kept in this '
             'browser if you close the page.</div>' % (e(LIST % args.user), e((LIST % args.user)[:-4] + " (1).txt"),
                                                         e(args.user)))
    p.append('<div class="bar"><span id="count">0 marked</span> <button id="save">Save the list</button> '
             '<button id="show">Show the list</button> <button id="clear">Clear all</button></div>'
             '<textarea id="list" readonly></textarea>')
    by = OrderedDict()
    for x in found:
        by.setdefault(os.path.dirname(x["rel"]) or ".", []).append(x)
    for folder, items in by.items():
        p.append('<h2>%s <span class="muted">· %d</span></h2><div class="grid">' % (e(folder), len(items)))
        for x in items:
            uri = thumbs.src(x["path"])
            img = '<img src="%s" alt="">' % uri if uri else '<div class="noimg">no preview</div>'
            p.append('<div class="pick" data-p="%s" data-o="%d"><div class="frame">%s</div><div class="name">%s</div>'
                     '<div class="muted small">%s</div><div class="tag"></div></div>' % (
                         e(x["rel"]), x["o"], img, e(os.path.basename(x["rel"])), e(x["date"])))
        p.append("</div>")
    if not found:
        p.append("<p>No photo found that may be sideways.</p>")
    p.append("<script>%s</script>" % (JS % {"user": json.dumps(args.user), "made": json.dumps(made),
                                            "file": json.dumps(LIST % args.user)}))
    p.append("</main></body></html>")
    return "".join(p)


EXTRA_CSS = """
.how{background:#fff;border:1px solid #ddd6cc;border-radius:8px;padding:10px 12px;margin:12px 0}
.bar{position:sticky;top:0;z-index:5;background:#f4f1ec;padding:8px 0;border-bottom:1px solid #ddd6cc;display:flex;
gap:8px;align-items:center;flex-wrap:wrap}
.bar button{font:inherit;padding:6px 12px;border-radius:6px;border:1px solid #8a8378;background:#fff;cursor:pointer}
.bar #save{background:#2f5d50;color:#fff;border-color:#2f5d50}
#count{font-weight:600;margin-right:8px}
#list{display:none;width:100%;min-height:120px;margin:8px 0;font:12px/1.4 monospace}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}
.pick{background:#fff;border:2px solid #ddd6cc;border-radius:8px;padding:6px;cursor:pointer;user-select:none}
.pick.on{border-color:#c0562f;background:#fff4ee}
.frame{height:140px;display:flex;align-items:center;justify-content:center;overflow:hidden}
.frame img{max-width:138px;max-height:138px;transition:transform .15s}
.name{font-size:12px;margin-top:4px;word-break:break-all}.small{font-size:11px}
.tag{font-size:12px;font-weight:600;color:#c0562f;min-height:16px}
.noimg{color:#8a8378;font-size:12px}
"""

JS = r"""
(function(){
var USER=%(user)s, MADE=%(made)s, FILE=%(file)s, KEY='orient:'+USER;
var DEG={1:0,6:90,3:180,8:270}, ORI={0:1,90:6,180:3,270:8}, WORD={90:'right',180:'180',270:'left'};
var marks={};
try{marks=JSON.parse(localStorage.getItem(KEY)||'{}')||{};}catch(e){marks={};}
var cards=document.querySelectorAll('.pick');
function show(c){var t=marks[c.dataset.p]||0;var img=c.querySelector('img');
 if(img){img.style.transform='rotate('+t+'deg)';}
 c.classList.toggle('on',t>0);c.querySelector('.tag').textContent=t?('turn '+WORD[t]):'';}
function lines(){var out=[];for(var i=0;i<cards.length;i++){var c=cards[i],t=marks[c.dataset.p]||0;if(!t)continue;
 var o=+c.dataset.o, n=ORI[(DEG[o]+t)%%360];out.push(c.dataset.p+' = '+WORD[t]+' ('+o+' -> '+n+')');}return out;}
function update(){var n=lines().length;document.getElementById('count').textContent=n+' marked';
 try{localStorage.setItem(KEY,JSON.stringify(marks));}catch(e){}
 var ta=document.getElementById('list');ta.value=text();}
function text(){return '# orient.py list for '+USER+' (page of '+MADE+'): photo = turn (orientation now -> then)\n'+
 '# Put this file next to orient.py as '+FILE+'\n'+lines().join('\n')+'\n';}
for(var i=0;i<cards.length;i++){(function(c){show(c);c.addEventListener('click',function(){
 var t=((marks[c.dataset.p]||0)+90)%%360;if(t){marks[c.dataset.p]=t;}else{delete marks[c.dataset.p];}
 show(c);update();});})(cards[i]);}
document.getElementById('save').addEventListener('click',function(){
 var b=new Blob([text()],{type:'text/plain;charset=utf-8'});var a=document.createElement('a');
 a.href=URL.createObjectURL(b);a.download=FILE;document.body.appendChild(a);a.click();
 setTimeout(function(){URL.revokeObjectURL(a.href);a.remove();},1000);});
document.getElementById('show').addEventListener('click',function(){var ta=document.getElementById('list');
 ta.style.display=ta.style.display==='block'?'none':'block';ta.select();});
document.getElementById('clear').addEventListener('click',function(){if(!confirm('Clear all marks?'))return;
 marks={};for(var i=0;i<cards.length;i++){show(cards[i]);}update();});
update();
})();
"""


# --------------------------------------------------------------------------
# apply and undo

def read_list(path, photos):
    """[(line number, rel, path or None, turn, from, to, problem)] from the saved list."""
    out = []
    with open(path, encoding="utf-8-sig") as f:
        for no, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = LINE_RE.match(line)
            if not m:
                out.append((no, line, None, "", 0, 0, "line not understood"))
                continue
            rel, turn, a, b = m.group(1).strip(), m.group(2).lower(), int(m.group(3)), int(m.group(4))
            problem = ""
            if a not in DEG or b not in DEG or ORIENT[(DEG[a] + TURN[turn]) % 360] != b:
                problem = "the turn and the two orientations don't fit together"
            path_ = None
            for form in (rel, unicodedata.normalize("NFC", rel), unicodedata.normalize("NFD", rel)):
                cand = os.path.normpath(os.path.join(photos, form))
                if pc.inside(cand, photos) and cand != photos and os.path.isfile(cand) and not os.path.islink(cand):
                    path_ = cand
                    break
            if path_ is None and not problem:
                problem = "not found in Photos (moved or renamed since?)"
            out.append((no, rel, path_, turn, a, b, problem))
    return out


def cmd_apply(args, cfg):
    ctx = pc.setup(args, cfg)
    work = os.path.join(ctx.work, WORK_SUB)
    lst = args.list or os.path.join(SCRIPT_DIR, LIST % args.user)
    if not os.path.isfile(lst):
        raise pc.ConfigError("no list: %s is missing (save it from the report and put it there)" % lst)
    rows = read_list(lst, ctx.photos)
    pc.log("list %s: %d photos" % (os.path.basename(lst), len(rows)))
    with pc.AsUser(ctx.pw):
        os.makedirs(work, exist_ok=True)
        lock = pc.Lock(os.path.join(work, ".lock"))
        lock.__enter__()
        journal = pc.Journal(work)
    done, problems = defaultdict(int), []
    try:
        holding = os.path.join(work, "holding", journal.run_id)
        for no, rel, path, turn, a, b, problem in rows:
            if problem:
                problems.append("line %d, %s: %s" % (no, rel, problem))
                continue
            try:
                with open(path, "rb") as f:
                    data = f.read()
                o, xmp = read_orientation(data)
                now = o or 1
                if xmp:
                    problems.append("%s: has an XMP orientation note: left as it is" % rel)
                    continue
                if now == b:
                    done["already upright (turned before)"] += 1
                    continue
                if now != a:
                    problems.append("%s: its orientation is %d now, not %d as on the page: left as it is"
                                    % (rel, now, a))
                    continue
                new, how = with_orientation(data, b)
                if picture_hash(new) != picture_hash(data):
                    raise ValueError("the picture data would change")
                if read_orientation(new)[0] != b:
                    raise ValueError("the new orientation could not be read back")
                st = os.stat(path)
                backup = os.path.join(holding, os.path.relpath(path, ctx.home))
                with pc.AsUser(ctx.pw):
                    os.makedirs(os.path.dirname(backup), exist_ok=True)
                    with open(backup, "wb") as f:
                        f.write(data)
                        f.flush()
                        os.fsync(f.fileno())
                    os.utime(backup, (st.st_atime, st.st_mtime))
                    write_in_place(path, new)
                with open(path, "rb") as f:
                    check = f.read()
                if check != new:
                    with pc.AsUser(ctx.pw):
                        write_in_place(path, data)
                    raise OSError("the file did not read back as written: put back as it was")
                journal.write(op="orient", path=path, backup=backup, turn=turn, before=a, after=b, how=how,
                              sha1_before=sha1(data), sha1_after=sha1(new))
                done["turned upright"] += 1
                pc.log("  %s: %s (%d -> %d, %s)" % (rel, turn, a, b, how))
            except (OSError, ValueError, struct.error) as err:
                problems.append("%s: %s" % (rel, err))
            if args.test and done["turned upright"]:
                break
    finally:
        journal.close()
        with pc.AsUser(ctx.pw):
            if journal.count == 0:
                os.remove(journal.path)
            for pr in problems[:100]:
                pc.log("  problem: %s" % pr)
            pc.log("apply%s done: %s" % (" --test" if args.test else "", ", ".join(
                "%d %s" % (n, k) for k, n in done.items()) or "nothing changed"))
            if args.test and done["turned upright"]:
                pc.log("test run finished: look at the photo in Synology Photos (give it a minute); 'undo' reverses "
                       "it, 'apply' does the rest")
            write_log(work)
            lock.__exit__()
    return 1 if problems else 0


def write_in_place(path, data):
    """Write the file's new content into the same file (Synology Photos keeps it, with its albums)."""
    with open(path, "r+b") as f:
        f.seek(0)
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


def cmd_undo(args, cfg):
    ctx = pc.setup(args, cfg)
    work = os.path.join(ctx.work, WORK_SUB)
    with pc.AsUser(ctx.pw):
        js = sorted(pc.glob.glob(os.path.join(work, "journal-*.jsonl")), key=pc.journal_order) \
            if os.path.isdir(work) else []
        if not js:
            pc.log("nothing to undo")
            return 0
        lock = pc.Lock(os.path.join(work, ".lock"))
        lock.__enter__()
    problems = 0
    try:
        path = js[-1]
        with open(path, encoding="utf-8") as f:
            ops = [json.loads(x) for x in f if x.strip()]
        pc.log("undo %s: %d photos" % (os.path.basename(path), len(ops)))
        for op in reversed(ops):
            if op.get("op") != "orient":
                continue
            try:
                with open(op["path"], "rb") as f:
                    now = f.read()
                with open(op["backup"], "rb") as f:
                    old = f.read()
                if sha1(old) != op["sha1_before"]:
                    raise OSError("the copy in the holding folder is not the one made")
                if sha1(now) == op["sha1_before"]:
                    continue
                if sha1(now) != op["sha1_after"]:
                    raise OSError("changed since the apply: left as it is")
                with pc.AsUser(ctx.pw):
                    write_in_place(op["path"], old)
                pc.log("  back: %s" % os.path.relpath(op["path"], ctx.photos))
            except (OSError, KeyError) as err:
                problems += 1
                pc.log("  problem: %s: %s" % (op.get("path"), err))
        with pc.AsUser(ctx.pw):
            if not problems:
                os.replace(path, path[:-len(".jsonl")] + ".undone")
            pc.log("undo finished%s" % ("" if not problems else " with %d problems; the journal is kept" % problems))
            write_log(work)
    finally:
        lock.__exit__()
    return 1 if problems else 0


def write_log(work):
    try:
        with open(os.path.join(work, "orient.log"), "a", encoding="utf-8") as f:
            f.write("\n".join(pc.LOG_LINES) + "\n")
    except OSError:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="Turns sideways photos upright, in the file itself")
    ap.add_argument("command", choices=("scan", "apply", "undo"))
    ap.add_argument("--user", required=True, help="DSM user whose Photos these are")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (default: photocleanup.conf)")
    ap.add_argument("--camera", default="", help="scan: photos of the camera whose name contains this, e.g. c740uz")
    ap.add_argument("--folder", default="", help="scan: only this folder of Photos (all cameras)")
    ap.add_argument("--list", default="", help="apply: the list (default: orient-<user>.txt next to orient.py)")
    ap.add_argument("--test", action="store_true", help="apply: the first photo of the list only")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("orient %s %s --user %s%s%s%s (photocleanup %s)" % (
        VERSION, args.command, args.user, " --camera %s" % args.camera if args.camera else "",
        " --folder %r" % args.folder if args.folder else "", " --test" if args.test else "", pc.VERSION))
    try:
        if xc.version_tuple(pc.VERSION) < NEEDS_PHOTOCLEANUP:
            raise pc.ConfigError("photocleanup.py %s is too old" % pc.VERSION)
        if os.geteuid() != 0:
            raise pc.ConfigError("run it as root (Task Scheduler, user root)")
        cfg = pc.Config(args.config)
        if args.command == "scan":
            return cmd_scan(args, cfg)
        if args.command == "apply":
            return cmd_apply(args, cfg)
        return cmd_undo(args, cfg)
    except (pc.ConfigError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
