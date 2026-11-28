#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
crosscheck.py 1.1.1 - read-only: which photos of one user's camera (e.g. alice's
compact camera) are also in another user's folders (e.g. bob's Photos), found by
the picture itself, not by file name or date.

For each of her photos from that camera (in her sort folders and her Photos):
  * same picture: the same image data in his Photos or the Shared Space, even
    if the date or other details inside were changed, or the file renamed;
  * same camera preview: the camera's own small preview inside matches (a
    re-saved copy);
  * probably: same file name, camera and size, but the picture differs (an
    edited copy);
  with his date next to hers and the albums of his that hold it.
Also listed: his photos from that camera that are not in hers, and every
camera model (with its serial number, where the camera writes one) with the
number of photos on each side and the folders they are in, to tell apart
cameras of the same make (e.g. two compact cameras of one brand).

Nothing is changed. Results go to PhotoCleanup/CrossCheck/ in the other
user's home: report.html and crosscheck.csv.

Settings: the [crosscheck] section of the settings file, e.g.
  other  = bob                       whose folders to look in
  camera = olympus                   part of the camera name inside the photo
  names  = P[1-9A-C]??????.jpg       that camera's file names, for photos
                                     without a camera name inside

Run it from DSM's Task Scheduler as root (it reads both homes; the report is
written with the other user's rights):

  crosscheck.py --config photocleanup-alice.conf --user alice

Needs photocleanup.py (1.7.4 or later) in the same folder.
Egbert H. Schroeer. MIT license, see LICENSE.
"""

import argparse
import configparser
import csv
import datetime as dt
import fnmatch
import hashlib
import html
import os
import pwd
import struct
import sys
import time
from collections import OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import photocleanup as pc
except ImportError:
    sys.stderr.write("crosscheck.py needs photocleanup.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)

VERSION = "1.1.1"
NEEDS_PHOTOCLEANUP = (1, 7, 4)
WORK_SUB = "CrossCheck"
HOW_TEXT = OrderedDict([
    ("identical", "Identical file"),
    ("picture", "Same picture (date or details changed, or renamed)"),
    ("preview", "Same camera preview (re-saved copy)"),
    ("probably", "Probably: same name, camera and size, picture differs (edited copy?)"),
])


class CrossConfig(object):
    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                cp.read_file(f)
        self.other = cp.get("crosscheck", "other", fallback="").strip()
        self.camera = cp.get("crosscheck", "camera", fallback="").strip().lower()
        self.names = pc.split_list(cp.get("crosscheck", "names", fallback=""))
        if not self.other:
            raise pc.ConfigError("[crosscheck] other = <user name> is missing in the settings")
        if not self.camera and not self.names:
            raise pc.ConfigError("[crosscheck] needs camera = or names =")


def version_tuple(v):
    return tuple(int(x) for x in v.split(".")[:3])


def home_of(user):
    try:
        pw = pwd.getpwnam(user)
    except KeyError:
        raise pc.ConfigError("DSM user %r not found" % user)
    home = pw.pw_dir if os.path.isdir(pw.pw_dir) else "/var/services/homes/" + user
    if not os.path.isdir(home):
        raise pc.ConfigError("home folder of %s not found" % user)
    home = os.path.realpath(home)
    photos = os.path.join(home, "Photos")
    if not os.path.isdir(photos) or os.path.islink(photos):
        raise pc.ConfigError("%s is missing or is a symlink" % photos)
    return pw, home, os.path.realpath(photos)


def from_camera(path, rec, xcfg):
    """A photo of that camera: by the camera name inside, else by file name."""
    if rec.get("k") != "photo":
        return False
    model = rec.get("model") or ""
    if model and xcfg.camera:
        return xcfg.camera in model
    name = os.path.basename(path).lower()
    return any(fnmatch.fnmatch(name, n.lower()) for n in xcfg.names)


def image_hash(path):
    """sha1 of a JPEG's image data, from the start of the scan to the end of the
    file: the same for copies whose date or other details inside were changed."""
    try:
        with open(path, "rb") as f:
            if f.read(2) != b"\xff\xd8":
                return ""
            for _ in range(1000):
                b = f.read(1)
                if b != b"\xff":
                    return ""
                m = f.read(1)
                while m == b"\xff":
                    m = f.read(1)
                if not m:
                    return ""
                m = m[0]
                if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
                    continue
                if m == 0xD9:
                    return ""
                ln = f.read(2)
                if len(ln) < 2:
                    return ""
                size = struct.unpack(">H", ln)[0]
                if m == 0xDA:
                    h = hashlib.sha1()
                    f.seek(-4, 1)
                    while True:
                        chunk = f.read(1 << 20)
                        if not chunk:
                            return h.hexdigest()
                        h.update(chunk)
                f.seek(size - 2, 1)
    except OSError:
        pass
    return ""


def serial_of(path):
    """The camera's serial number (EXIF BodySerialNumber), if it writes one."""
    try:
        with open(path, "rb") as f:
            if f.read(2) != b"\xff\xd8":
                return ""
            for _ in range(64):
                head = f.read(4)
                if len(head) < 4 or head[0] != 0xFF or head[1] in (0xD9, 0xDA):
                    return ""
                size = struct.unpack(">H", head[2:4])[0] - 2
                if head[1] != 0xE1:
                    f.seek(size, 1)
                    continue
                seg = f.read(size)
                if seg[:6] != b"Exif\0\0":
                    continue
                t = pc.tiff_from_bytes(seg[6:])
                ifd0 = t.ifd(t.ifd0)[0]
                if 0x8769 not in ifd0:
                    return ""
                offs = t.ints(ifd0[0x8769])
                exif = t.ifd(offs[0])[0] if offs else {}
                return t.text(exif[0xA431]) if 0xA431 in exif else ""
    except (OSError, ValueError, struct.error, IndexError):
        pass
    return ""


class Item(object):
    __slots__ = ("path", "rec", "area", "data", "serial")

    def __init__(self, path, rec, area):
        self.path, self.rec, self.area, self.data, self.serial = path, rec, area, None, None

    def image(self):
        if self.data is None:
            self.data = image_hash(self.path)
        return self.data

    def camera(self):
        """'model' or 'model #serial'; photos without a camera name inside: by file name."""
        if self.serial is None:
            self.serial = serial_of(self.path)
        model = self.rec.get("model") or "(no camera name inside; by file name)"
        return model + (" #" + self.serial if self.serial else "")


def collect(roots, skip, cache, xcfg, area_of):
    out, total = [], 0
    for root in roots:
        for path, st in pc.walk_files(root, skip):
            if pc.kind_of(os.path.splitext(path)[1][1:].lower()) != "photo":
                continue
            total += 1
            rec = cache.lookup(path, st)
            if from_camera(path, rec, xcfg):
                out.append(Item(path, rec, area_of(path)))
    return out, total


def when(d):
    try:
        return dt.datetime.strptime((d or "")[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def difference(a, b):
    """'same', or how much later (+) or earlier (-) b is than a."""
    ta, tb = when(a), when(b)
    if not ta or not tb:
        return "?"
    s = int((tb - ta).total_seconds())
    if s == 0:
        return "same"
    sign, s = ("+" if s > 0 else "-"), abs(s)
    days, rest = divmod(s, 86400)
    hours, rest = divmod(rest, 3600)
    mins = rest // 60
    parts = []
    if days:
        parts.append("%d day%s" % (days, "" if days == 1 else "s"))
    if hours or mins:
        parts.append("%d:%02d h" % (hours, mins))
    return sign + " ".join(parts or ["%d s" % s])


def run(args, cfg, xcfg):
    t0 = time.time()
    ctx = pc.setup(args, cfg)
    opw, ohome, ophotos = home_of(xcfg.other)
    if ohome == ctx.home:
        raise pc.ConfigError("other = %s is the same user" % xcfg.other)
    # her side: her sort folders (e.g. OneDrive's) and her Photos
    sort_roots, _ = pc.resolve_sources(ctx, cfg)
    mine_roots = sort_roots + [ctx.photos]
    her_cache = pc.Cache(os.path.join(ctx.work, "cache.json"))      # read only, never saved
    def her_area(path):
        for r in sort_roots:
            if pc.inside(path, r):
                return os.path.relpath(path, ctx.home).split("/")[0]
        return "Photos"
    hers, her_total = collect(mine_roots, [ctx.work], her_cache, xcfg, her_area)
    # his side: his Photos and the Shared Space
    shared = [os.path.realpath(p) for p in cfg.compare_also
              if p.startswith("/") and os.path.isdir(p) and not os.path.islink(p)]
    his_cache = pc.Cache(os.path.join(ohome, cfg.work_folder, "cache.json"))  # read only, never saved
    def his_area(path):
        return "Photos" if pc.inside(path, ophotos) else "Shared Space"
    his, his_total = collect([ophotos] + shared, [], his_cache, xcfg, his_area)
    pc.log("%s: %d photos read, %d from the camera (%s)" % (args.user, her_total, len(hers),
                                                           xcfg.camera or ", ".join(xcfg.names)))
    pc.log("%s and Shared Space: %d photos read, %d from the camera" % (xcfg.other, his_total, len(his)))
    # indexes of his photos
    by_image, by_preview, by_name, by_file = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for it in his:
        if it.image():
            by_image[it.image()].append(it)
        if it.rec.get("th"):
            by_preview[(it.rec.get("model", ""), it.rec["th"])].append(it)
        by_name[(pc.base_name(it.path), it.rec.get("model", ""), pc.pixels(it.rec))].append(it)
    for it in hers:
        it.image()
    # his albums (his own and those shared with him)
    albums, album_note = {}, ""
    try:
        albums, n_albums, _ = pc.load_albums(cfg, xcfg.other, ophotos)
        album_note = "%d albums of %s checked" % (n_albums, xcfg.other)
    except pc.ApiError as e:
        album_note = "albums of %s could NOT be read (%s)" % (xcfg.other, e)
    pc.log(album_note)
    matches, alone, used = [], [], set()
    for it in sorted(hers, key=lambda x: (x.rec.get("d") or "", x.path)):
        found, how = [], None
        if it.image() and by_image.get(it.image()):
            found = by_image[it.image()]
            same_file = [o for o in found if o.rec.get("s") == it.rec.get("s") and
                         pc.file_sha1(o.path) == pc.file_sha1(it.path)]
            how = "identical" if same_file and len(same_file) == len(found) else "picture"
        elif it.rec.get("th") and by_preview.get((it.rec.get("model", ""), it.rec["th"])):
            found, how = by_preview[(it.rec.get("model", ""), it.rec["th"])], "preview"
        elif by_name.get((pc.base_name(it.path), it.rec.get("model", ""), pc.pixels(it.rec))):
            found, how = by_name[(pc.base_name(it.path), it.rec.get("model", ""), pc.pixels(it.rec))], "probably"
        if found:
            for o in found:
                used.add(o.path)
            matches.append((it, how, found))
        else:
            alone.append(it)
    only_his = [o for o in his if o.path not in used]
    write_results(args, cfg, xcfg, ctx, opw, ohome, ophotos, hers, his, matches, alone, only_his, albums,
                  album_note, time.time() - t0)
    return 0


def write_results(args, cfg, xcfg, ctx, opw, ohome, ophotos, hers, his, matches, alone, only_his, albums,
                  album_note, seconds):
    e = html.escape
    thumbs = pc.Thumbs(cfg.report_thumbnails)

    def rel(path):
        for home, label in ((ctx.home, "%s: " % args.user), (ohome, "%s: " % xcfg.other)):
            if pc.inside(path, home):
                return label + os.path.relpath(path, home)
        return path

    def img(path):
        uri = thumbs.src(path)
        return ('<img src="%s" alt="">' % uri) if uri else '<div class="noimg">no preview</div>'

    def dims(rec):
        return "%dx%d" % (rec["w"], rec["h"]) if rec.get("w") and rec.get("h") else "size unknown"

    n_diff = sum(1 for it, how, found in matches if any(difference(it.rec.get("d"), o.rec.get("d")) != "same"
                                                         for o in found))
    in_albums = sum(1 for it, how, found in matches if any(albums.get(o.path) for o in found))
    counts = defaultdict(int)
    for it, how, found in matches:
        counts[how] += 1
    areas = defaultdict(int)
    for x in hers:
        areas[x.area] += 1
    lines = [
        "%s's photos from the camera: %d (%s)" % (args.user, len(hers), ", ".join(
            "%d in %s" % (n, a) for a, n in sorted(areas.items()))),
        "also in %s's folders or the Shared Space: %d (%s); date differs: %d; in his albums: %d" % (
            xcfg.other, len(matches), ", ".join("%d %s" % (counts[h], h) for h in HOW_TEXT if counts[h]) or "none",
            n_diff, in_albums),
        "only in %s's: %d" % (args.user, len(alone)),
        "%s's photos from the camera that are not in %s's: %d" % (xcfg.other, args.user, len(only_his)),
    ]
    parts = ['<!DOCTYPE html><html><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             '<title>Crosscheck</title><style>%s</style></head><body><main>' % pc.CSS]
    parts.append("<h1>Crosscheck: %s's camera photos in %s's folders</h1>" % (e(args.user), e(xcfg.other)))
    parts.append('<p class="muted">%s · camera: %s · %s · %d min · read-only, nothing was changed.</p>' % (
        e(dt.datetime.now().strftime("%Y-%m-%d %H:%M")), e(xcfg.camera or ", ".join(xcfg.names)),
        e(album_note), round(seconds / 60.0)))
    parts.append("<ul>%s</ul>" % "".join("<li>%s</li>" % e(x) for x in lines))
    parts.append('<p class="muted">Found by the picture itself, not by name or date. Date differs = the date '
                 'inside the two copies is not the same (her camera clock, or a date corrected later).</p>')

    if matches:
        parts.append("<h2>In both (%d)</h2>" % len(matches))
        for how in HOW_TEXT:
            group = [m for m in matches if m[1] == how]
            if not group:
                continue
            parts.append("<h3>%s (%d)</h3><div class=\"grid\">" % (e(HOW_TEXT[how]), len(group)))
            for it, _, found in group:
                o = found[0]
                diff = difference(it.rec.get("d"), o.rec.get("d"))
                al = sorted({a for x in found for a in albums.get(x.path, [])})
                more = (" (+%d more copies)" % (len(found) - 1)) if len(found) > 1 else ""
                parts.append(
                    '<div class="card" style="width:340px"><div class="pair"><div>%s<div class="lbl">%s</div>%s<br>'
                    '%s · %s</div><div>%s<div class="lbl">%s</div>%s<br>%s · %s</div></div>'
                    '<div style="margin-top:6px">%s: <b>%s</b>%s%s</div></div>' % (
                        img(it.path), e(args.user), e(rel(it.path)), e((it.rec.get("d") or "")[:16]), dims(it.rec),
                        img(o.path), e(xcfg.other), e(rel(o.path) + more), e((o.rec.get("d") or "")[:16]),
                        dims(o.rec), "date difference", e(diff),
                        ("<br>in his albums: " + e(", ".join(al))) if al else "",
                        "" if o.area == "Photos" else "<br>(Shared Space)"))
            parts.append("</div>")

    def folder_list(title, items, note):
        folders = OrderedDict()
        for it in sorted(items, key=lambda x: x.path):
            folders.setdefault(os.path.dirname(it.path), []).append(it)
        parts.append("<h2>%s (%d photos, %d folders)</h2><p class=\"muted\">%s</p>" % (
            e(title), len(items), len(folders), e(note)))
        parts.append('<div class="wide"><table class="vids"><tr><th>Folder</th><th>Photos</th><th>Dates</th>'
                     '<th>In albums</th></tr>')
        for folder, its in folders.items():
            ds = sorted((x.rec.get("d") or "")[:10] for x in its)
            al = sum(1 for x in its if albums.get(x.path))
            parts.append('<tr><td class="f">%s</td><td class="n">%d</td><td>%s</td><td class="n">%s</td></tr>' % (
                e(rel(folder)), len(its), e(ds[0] if ds[0] == ds[-1] else "%s to %s" % (ds[0], ds[-1])),
                al or ""))
        parts.append("</table></div>")

    # cameras: which model (and serial number) is on which side, and where
    cams = OrderedDict()
    for it in hers:
        cams.setdefault(it.camera(), {"hers": [], "his": []})["hers"].append(it)
    for it in his:
        cams.setdefault(it.camera(), {"hers": [], "his": []})["his"].append(it)
    parts.append("<h2>Cameras (%d)</h2><p class=\"muted\">Every camera model found, with its serial number where "
                 "the camera writes one, and the folders its photos are in. Photos from the same camera "
                 "belong together.</p>" % len(cams))
    parts.append('<div class="wide"><table class="vids"><tr><th>Camera</th><th>%s</th><th>%s</th>'
                 '<th>Dates</th><th>%s\'s folders (photos)</th></tr>' % (e(args.user), e(xcfg.other), e(xcfg.other)))
    cam_lines = []
    for cam, side in sorted(cams.items(), key=lambda x: -(len(x[1]["hers"]) + len(x[1]["his"]))):
        ds = sorted((x.rec.get("d") or "")[:10] for x in side["hers"] + side["his"] if x.rec.get("d"))
        folders = defaultdict(int)
        for x in side["his"]:
            folders[os.path.dirname(rel(x.path)).split(": ", 1)[-1]] += 1
        top = sorted(folders.items(), key=lambda x: (-x[1], x[0]))
        parts.append('<tr><td class="f">%s</td><td class="n">%d</td><td class="n">%d</td><td>%s</td>'
                     '<td class="f">%s</td></tr>' % (
                         e(cam), len(side["hers"]), len(side["his"]),
                         e("%s to %s" % (ds[0], ds[-1]) if ds else ""),
                         e("; ".join("%s (%d)" % f for f in top[:12]) + (" …" if len(top) > 12 else ""))))
        cam_lines.append("camera %s: %d %s, %d %s" % (cam, len(side["hers"]), args.user, len(side["his"]),
                                                      xcfg.other))
    parts.append("</table></div>")

    if alone:
        folder_list("Only in %s's" % args.user, alone, "Not found in %s's folders or the Shared Space." % xcfg.other)
    if only_his:
        folder_list("%s's photos from the camera that are not in %s's" % (xcfg.other, args.user), only_his,
                    "From the same camera, in %s's folders, with no copy in %s's." % (xcfg.other, args.user))
    parts.append("</main></body></html>")
    report = "".join(parts)

    with pc.AsUser(opw):
        work = os.path.join(ohome, cfg.work_folder, WORK_SUB)
        os.makedirs(work, exist_ok=True)
        with open(os.path.join(work, "report.html"), "w", encoding="utf-8") as f:
            f.write(report)
        with open(os.path.join(work, "crosscheck.csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["found", "her photo", "her date", "his photo", "his date", "difference", "his albums",
                        "camera"])
            for it, how, found in matches:
                for o in found:
                    w.writerow([how, it.path, it.rec.get("d", ""), o.path, o.rec.get("d", ""),
                                difference(it.rec.get("d"), o.rec.get("d")), "; ".join(albums.get(o.path, [])),
                                it.camera()])
            for it in alone:
                w.writerow(["only hers", it.path, it.rec.get("d", ""), "", "", "", "", it.camera()])
            for o in only_his:
                w.writerow(["only his", "", "", o.path, o.rec.get("d", ""), "", "; ".join(albums.get(o.path, [])),
                            o.camera()])
        for x in lines + cam_lines:
            pc.log(x)
        pc.log("report: %s" % os.path.join(work, "report.html"))
        try:
            with open(os.path.join(work, "crosscheck.log"), "a", encoding="utf-8") as f:
                f.write("\n".join(pc.LOG_LINES) + "\n")
        except OSError:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only: one user's camera photos in another user's folders")
    ap.add_argument("--user", required=True, help="DSM user whose camera it is, e.g. alice")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file with a [crosscheck] section")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("crosscheck %s --user %s (photocleanup %s)" % (VERSION, args.user, pc.VERSION))
    try:
        if version_tuple(pc.VERSION) < NEEDS_PHOTOCLEANUP:
            raise pc.ConfigError("photocleanup.py %s is too old, %d.%d.%d or later is needed" % (
                (pc.VERSION,) + NEEDS_PHOTOCLEANUP))
        if os.geteuid() != 0:
            raise pc.ConfigError("run it as root (Task Scheduler, user root): it reads both homes")
        cfg = pc.Config(args.config)
        xcfg = CrossConfig(args.config)
        return run(args, cfg, xcfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
