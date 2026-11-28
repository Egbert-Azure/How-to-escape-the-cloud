#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dedupe.py 1.0.7 - copies of a photo inside one event folder: one stays, the
others go to the holding folder.

Within each event folder (a top-level folder in Photos, with its subfolders)
of one user:
  * identical files (byte for byte): one stays, the others go to
    holding/<run>/removed/;
  * other copies of the same photo (same camera and moment, clearly the same
    photo, not byte-identical: "IMG_1 1.jpg", "IMG_1 (2).jpg", "… - Kopie.jpg",
    a re-saved or renamed copy, looking the same in Synology Photos'
    thumbnails): the best one stays (most pixels, then the name without a copy
    mark, the camera's folder, then the one in more albums, the larger file),
    the others go to holding/<run>/versions/;
  * listed only (all stay, for you to decide in the report): edits (an editor
    inside, or "edit", "remastered", "bearbeitet" in the name, or brightened),
    crops, turned copies, videos that are not identical.
Before a copy goes, the one that stays is put into every album the copy was in
(your own albums by id, an album shared with you by its share code), and
checked; a photo that leaves Photos leaves its albums by itself. A folder left
without files goes to holding/<run>/emptied/. Nothing is deleted.

Left out: the phone backup (MobileBackup, backup_folders), uploads
(PhotoLibrary), sort folders and keep_as_is folders; copies in two different
event folders (the sanity check lists those: often a theme folder on purpose).

  dedupe.py scan  --user bob              read-only: PhotoCleanup/Dedupe/report.html
  dedupe.py apply --user bob --test       one of each kind
  dedupe.py apply --user bob              everything in the plan
  dedupe.py undo  --user bob              reverses the last apply

Another user's photos: --config photocleanup-alice.conf --user alice (her own
PhotoCleanup/Dedupe). Plan, report, journal and holding folder:
PhotoCleanup/Dedupe/ in the user's home; the log goes to the shared
PhotoCleanup/photocleanup.log. Run it from DSM's Task Scheduler as root (root
only asks Synology Photos; files are read and moved with the user's rights).

Needs photocleanup.py (1.7.6 or later), crosscheck.py, handover.py and
phoneswap.py in the same folder. Python 3.8 standard library only.
1.0.1 (1 Oct 2026, after the first scan on the NAS): numbered series like
"Lake Garda 1981 (10).jpg", "(11)" … (scans, all with the folder's date) are
no copies of each other; the same name and second alone counts only for a
much smaller copy (half the pixels or less), a re-scan or slightly other copy
is listed; the same picture needs the camera's preview inside or the same
image data.

1.0.2 (2 Oct 2026): scans are left out completely, not even read: event folders dated
before 2002 ([dedupe] scans_before) and folders without a date in the name,
TIFF files, and files without a camera inside (scans, downloads). More
folders to leave alone: [dedupe] skip = <folder names>.

1.0.3 (2 Oct 2026, after the 1.0.2 scan on the NAS): a copy goes only when it
also looks the same in Synology Photos' own thumbnails (read without an image
library): crops, brightened ("auto-fix") and turned copies are listed, both
stay. The same camera preview inside or half the size alone is no longer
enough (an editor keeps the preview; a crop can be half the size). Of
identical files the one in its camera's folder stays ("Galaxy S9+/", not
"HDR CX455/"), then the one in a subfolder rather than loose at the top, then
the one with the camera's name (DSC00409, not 9375364).

1.0.4 (2 Oct 2026): decided pairs. dedupe-decisions-<user>.txt next to this
script, one pair per line, "<the one that goes> -> <the one that stays>"
(paths inside Photos, "# why" at the end): those go like other copies (the one
that stays takes over the album places; holding folder; undo). A line whose
files are missing or in two event folders is skipped and logged; copies of
the one that goes go to the one that stays instead.

1.0.5 (2 Oct 2026, after the 1.0.4 scan on the NAS): a decision wins over
the scan's own choice for that pair (the scan had the other one going); the
log says when there is no decisions file.

1.0.6 (2 Oct 2026, from the 1.0.4 report): the same image data with another
rotation flag inside (a photo turned in Windows Photos) is a turned copy:
listed, both stay (before, it went as a copy).

Egbert H. Schroeer. MIT license, see LICENSE.
"""

import argparse
import configparser
import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter, OrderedDict, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import crosscheck as xc
    import phoneswap as ps
except ImportError:
    sys.stderr.write("dedupe.py needs photocleanup.py, crosscheck.py, handover.py and phoneswap.py in the same "
                     "folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)
pc = xc.pc

__author__ = "Egbert H. Schroeer"
VERSION = "1.0.7"
NEEDS_PHOTOCLEANUP = (1, 7, 6)
WORK_SUB = "Dedupe"
PLAN = "plan.json"
QUICK_BYTES = 1 << 16
WAIT_MINUTES = 10
COPY_WORD_RE = re.compile(r"(\s*-\s*kopie(\s*\(\d+\))?|[\s_-]*copy(\s*\(?\d+\)?)?)$", re.I)
EDIT_NAME_RE = re.compile(r"(?:^|[\s_.\-])(edit(ed)?|remaster(ed)?|bearbeitet|retouch(ed)?|crop(ped)?)"
                          r"(?=$|[\s_.\-\d])", re.I)
KINDS = OrderedDict([
    ("identical", "identical copies: to the holding folder"),
    ("version", "other copies of the same photo: to the holding folder (the best one stays)"),
    ("listed", "listed only: all stay"),
])


# --------------------------------------------------------------------------
# What is where

class DedupeConfig(object):
    """[dedupe] scans_before = 2002 (event folders dated earlier hold scans: left out);
    skip = folder names left out as well (comma-separated)."""

    def __init__(self, path):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        cp.optionxform = str
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    cp.read_file(f)
            except configparser.Error as e:
                raise pc.ConfigError("problem in %s: %s" % (os.path.basename(path), " ".join(str(e).split())))
        try:
            self.scans_before = int(cp.get("dedupe", "scans_before", fallback="2002"))
        except ValueError:
            raise pc.ConfigError("[dedupe] scans_before must be a year")
        self.skip = {x.strip().lower() for x in pc.split_list(cp.get("dedupe", "skip", fallback=""))}


def scan_folder(name, dcfg):
    """Why an event folder is left out as old scans (or by the settings), else None."""
    if name.lower() in dcfg.skip:
        return "[dedupe] skip"
    fd = pc.folder_date(name.replace("–", "-"))
    if fd is None:
        return "no date in the name"
    if fd[1] < dcfg.scans_before:
        return "before %d (scans)" % dcfg.scans_before
    return None


def scan_file(path, rec):
    """A scan or a picture without a camera inside: left out."""
    if os.path.splitext(path)[1].lower() in (".tif", ".tiff"):
        return True
    return rec.get("k") == "photo" and not rec.get("model")


def side_folders(ctx, cfg):
    """Folders left out: phone backups, uploads, sort folders (top-level folders in Photos by name)
    and keep_as_is folders."""
    names = {"mobilebackup", "photolibrary"} | \
        {os.path.basename(x.rstrip("/")).lower() for x in cfg.backup_folders + cfg.sort_folders}
    out = []
    try:
        for n in sorted(os.listdir(ctx.photos)):
            if n.lower() in names:
                out.append(os.path.join(ctx.photos, n))
    except OSError:
        pass
    for k in cfg.keep_as_is:
        p = k if k.startswith("/") else os.path.join(ctx.home, k)
        out.append(os.path.normpath(p))
    return list(OrderedDict.fromkeys(out))


MARK_RE = re.compile(r"([\s_]*-?\s*(kopie|copy|edit(ed)?|remaster(ed)?|bearbeitet)(\s*\(?\d+\)?|-\d{8,})?)+$", re.I)


_PLAIN = {}


def plain_name(path):
    """The file name without copy and edit marks: 'IMG_1 (2)', 'IMG_1 - Kopie', 'IMG_1-edit-20220604' -> 'img_1'."""
    name = os.path.basename(path)
    if name not in _PLAIN:
        _PLAIN[name] = _plain(path)
    return _PLAIN[name]


def _plain(path):
    b, prev = pc.base_name(path), None
    while b != prev:
        prev = b
        b = pc.base_name(MARK_RE.sub("", b) + ".x")
    return b


def same_preview(ra, rb):
    """The camera's preview inside is the same (strong: the same shot)."""
    return bool(ra.get("th") and rb.get("th") and ra["th"] == rb["th"])


def linked(a, b, series):
    """Possibly copies of one photo (same second already): the same camera preview inside; or, outside
    a numbered series, photocleanup's clearly_same or the same name apart from copy and edit marks with
    the same camera."""
    ra, rb = a[1], b[1]
    if same_preview(ra, rb):
        return True
    na, nb = plain_name(a[0]), plain_name(b[0])
    if na in series or nb in series:
        return False                      # "Lake Garda 1981 (10)", "(11)": a series, not copies
    if pc.clearly_same(pc.Entry(a[0], ra), pc.Entry(b[0], rb)):
        return True
    return na == nb and bool(ra.get("model")) and ra.get("model") == rb.get("model")


def has_copy_mark(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    return pc.base_name(path) != stem.lower() or bool(COPY_WORD_RE.search(stem))


def is_edit(path, rec):
    stem = os.path.splitext(os.path.basename(path))[0]
    return bool(EDIT_NAME_RE.search(stem) or pc.EDITOR_RE.search(rec.get("sw") or ""))


def same_picture(a, ra, b, rb):
    """Why it may be the same picture, not just the same second and name: "data" (the image data is the
    same, only details inside changed: certain), "preview" (the camera's preview inside is the same: the
    same shot, but an edit may keep it) or "smaller" (half the pixels or less: a copy for the web or a
    phone; frames of a burst and re-scans have about the same size); None. Only "data" is enough by
    itself; the others need Synology Photos' thumbnails to look the same too (since 1.0.3)."""
    ha, hb = xc.image_hash(a), xc.image_hash(b)
    if ha and ha == hb:
        if pc.orientation(pc.Entry(a, ra)) != pc.orientation(pc.Entry(b, rb)):
            return "turned"               # the same image data, turned by the rotation flag inside
        return "data"
    if same_preview(ra, rb):
        return "preview"
    pa, pb = pc.pixels(ra), pc.pixels(rb)
    if pa and pb and max(pa, pb) >= 2 * min(pa, pb):
        return "smaller"
    return None


def other_shape(ra, rb):
    """The shapes differ by more than the rounding of a smaller copy (a crop), turned or not."""
    sa = sorted((ra.get("w") or 0, ra.get("h") or 0))
    sb = sorted((rb.get("w") or 0, rb.get("h") or 0))
    if not (sa[0] and sb[0]):
        return False
    if sa[0] * sa[1] > sb[0] * sb[1]:
        sa, sb = sb, sa
    expected = sb[1] * sa[0] / float(sb[0])       # the long side of the smaller one, if only scaled
    return abs(sa[1] - expected) > max(3.0, 0.004 * sa[1])


CAMERA_NAME_RE = re.compile(r"^(dsc|dscn|dscf|img|imag|pict?|p\d{7}|wp_|pxl_|mvc|im\d|cimg|sam_|gopr|"
                            r"\d{8}[_-]\d{6})", re.I)


def camera_name(path):
    """A name as the camera or phone writes it (DSC00409, WP_20170131_…, 20190425_125050), not a
    renamed or exported one (9375364, "Taken with Lumia Selfie_2")."""
    return bool(CAMERA_NAME_RE.match(os.path.basename(path)))


class Fit(object):
    """How well a copy's folder fits the photo: the share of the photos in that folder from the same
    camera ("Galaxy S9+/" for a Galaxy photo, not "HDR CX455/"); and whether it sits loose at the top of
    the event while the other copy is in a subfolder ("Schlauchbootrennen/", "Aufloesung Wohnung/")."""

    def __init__(self, files):
        self.models, self.count = Counter(), Counter()
        for p, r in files:
            d = os.path.dirname(p)
            self.count[d] += 1
            if r.get("model"):
                self.models[(d, r["model"])] += 1

    def camera(self, path, rec):
        d = os.path.dirname(path)
        if not rec.get("model") or not self.count[d]:
            return 0.0
        return round(self.models[(d, rec["model"])] / float(self.count[d]), 2)

    @staticmethod
    def depth(path):
        return path.count("/")


class Hasher(object):
    def __init__(self):
        self.quick_, self.full = {}, {}

    def quick(self, path):
        if path not in self.quick_:
            try:
                with open(path, "rb") as f:
                    self.quick_[path] = hashlib.sha1(f.read(QUICK_BYTES)).hexdigest()
            except OSError:
                self.quick_[path] = "?" + path
        return self.quick_[path]

    def sha1(self, path, size):
        if path not in self.full:
            if size <= QUICK_BYTES:
                self.full[path] = "q" + self.quick(path)
            else:
                try:
                    self.full[path] = pc.file_sha1(path)
                except OSError:
                    self.full[path] = "?" + path
        return self.full[path]

    def groups(self, files):
        """Lists of byte-identical files among [(path, rec)]."""
        by_size = defaultdict(list)
        for p, r in files:
            if r.get("s"):
                by_size[r["s"]].append((p, r))
        out = []
        for size, fs in by_size.items():
            if len(fs) < 2:
                continue
            q = defaultdict(list)
            for p, r in fs:
                q[self.quick(p)].append((p, r))
            for qs in q.values():
                if len(qs) < 2:
                    continue
                full = defaultdict(list)
                for p, r in qs:
                    full[self.sha1(p, size)].append((p, r))
                out.extend(g for k, g in full.items() if len(g) > 1 and not k.startswith("?"))
        return out


def clusters(members, same):
    """Groups of members linked by same(a, b) (union of pairs)."""
    parent = list(range(len(members)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(members)):
        for j in range(i + 1, len(members)):
            if same(members[i], members[j]):
                parent[find(i)] = find(j)
    out = defaultdict(list)
    for i, m in enumerate(members):
        out[find(i)].append(m)
    return [g for g in out.values() if len(g) > 1]


DECISIONS = "dedupe-decisions-%s.txt"


def read_decisions(user):
    """[(line number, goes, stays, why)] from dedupe-decisions-<user>.txt next to the script (paths inside
    Photos); missing file: []."""
    path = os.path.join(SCRIPT_DIR, DECISIONS % user)
    out = []
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except OSError:
        return path, out
    for i, line in enumerate(lines, 1):
        text, why = line, ""
        if " # " in line:
            text, why = line.split(" # ", 1)
        text = text.strip()
        if not text or text.startswith("#"):
            continue
        if " -> " not in text:
            raise pc.ConfigError("%s line %d: '<the one that goes> -> <the one that stays>' expected" % (
                os.path.basename(path), i))
        goes, stays = [x.strip().strip("/") for x in text.split(" -> ", 1)]
        out.append((i, goes, stays, why.strip()))
    return path, out


# --------------------------------------------------------------------------
# How a photo looks: Synology Photos' own small thumbnail, read without an image library (a baseline
# JPEG's average brightness per 8x8 block), shrunk to 16 x 16 and compared.

GRID = 16
LOOK_SAME = 0.90         # structure (correlation): below = another picture (a crop, another frame)
LOOK_LEVELS = 3.5        # mean brightness difference (0-255) above = an edit, for copies of about the same size


def _huff(counts, symbols):
    """Fast table for codes up to 9 bits, and {(length, code): symbol} for the longer ones."""
    fast, slow = [None] * 512, {}
    code = k = 0
    for length in range(1, 17):
        for _ in range(counts[length - 1]):
            sym = symbols[k]
            k += 1
            if length <= 9:
                sh = 9 - length
                for x in range(code << sh, (code + 1) << sh):
                    fast[x] = (length, sym)
            else:
                slow[(length, code)] = sym
            code += 1
        code <<= 1
    return fast, slow


class _Bits(object):
    __slots__ = ("d", "i", "acc", "n")

    def __init__(self, d):
        self.d, self.i, self.acc, self.n = d, 0, 0, 0

    def fill(self):
        d, i, acc, n = self.d, self.i, self.acc, self.n
        acc &= (1 << n) - 1
        while n < 25:
            acc = (acc << 8) | (d[i] if i < len(d) else 0)
            i += 1
            n += 8
        self.i, self.acc, self.n = i, acc, n

    def get(self, k):
        if self.n < k:
            self.fill()
        self.n -= k
        return (self.acc >> self.n) & ((1 << k) - 1)

    def sym(self, table):
        if self.n < 16:
            self.fill()
        e = table[0][(self.acc >> (self.n - 9)) & 511]
        if e:
            self.n -= e[0]
            return e[1]
        for length in range(10, 17):
            s = table[1].get((length, (self.acc >> (self.n - length)) & ((1 << length) - 1)))
            if s is not None:
                self.n -= length
                return s
        raise ValueError("bad code")


def _extend(v, s):
    return v - (1 << s) + 1 if v < (1 << (s - 1)) else v


def block_means(data):
    """The average brightness of each 8x8 block of a baseline JPEG (from the DC values of its first
    component, no image library needed): (blocks wide, blocks high, values), or None."""
    if data[:2] != b"\xff\xd8":
        return None
    q, dct, act, comps, frame, dri, i, n = {}, {}, {}, [], None, 0, 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return None
        m = data[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        ln = (data[i + 2] << 8) | data[i + 3]
        seg = data[i + 4:i + 2 + ln]
        if m == 0xDB:
            j = 0
            while j < len(seg):
                if seg[j] >> 4:
                    q[seg[j] & 15] = (seg[j + 1] << 8) | seg[j + 2]
                    j += 129
                else:
                    q[seg[j] & 15] = seg[j + 1]
                    j += 65
        elif m == 0xC4:
            j = 0
            while j + 17 <= len(seg):
                counts = seg[j + 1:j + 17]
                tot = sum(counts)
                (dct if seg[j] >> 4 == 0 else act)[seg[j] & 15] = _huff(counts, seg[j + 17:j + 17 + tot])
                j += 17 + tot
        elif m == 0xDD:
            dri = (seg[0] << 8) | seg[1]
        elif m in (0xC0, 0xC1):
            frame = ((seg[3] << 8) | seg[4], (seg[1] << 8) | seg[2])
            comps = [(seg[6 + 3 * k], seg[7 + 3 * k] >> 4, seg[7 + 3 * k] & 15, seg[8 + 3 * k])
                     for k in range(seg[5])]
        elif 0xC2 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            return None                   # progressive, lossless or arithmetic: not read
        elif m == 0xDA:
            if not frame or not comps:
                return None
            sc = [(seg[1 + 2 * k], seg[2 + 2 * k] >> 4, seg[2 + 2 * k] & 15) for k in range(seg[0])]
            return _scan(data, i + 2 + ln, frame, comps, sc, q, dct, act, dri)
        elif m == 0xD9:
            return None
        i += 2 + ln
    return None


def _scan(data, start, frame, comps, sc, q, dct, act, dri):
    w, h = frame
    info = dict((c[0], c) for c in comps)
    y = comps[0]
    if y[0] not in [s[0] for s in sc] or y[3] not in q:
        return None
    hmax, vmax = max(c[1] for c in comps), max(c[2] for c in comps)
    yw = -(-(-(-w * y[1] // hmax)) // 8)          # blocks with picture in them
    yh = -(-(-(-h * y[2] // vmax)) // 8)
    if len(sc) == 1:
        mx, my = yw, yh
        layout = [(sc[0][0], 1, 1, sc[0][1], sc[0][2])]
        gw = yw
    else:
        mx, my = -(-w // (8 * hmax)), -(-h // (8 * vmax))
        layout = [(s[0], info[s[0]][1], info[s[0]][2], s[1], s[2]) for s in sc]
        gw = mx * y[1]
    for _cid, _hh, _vv, td, ta in layout:
        if td not in dct or ta not in act:
            return None
    # the entropy-coded data, split at restart markers, without stuffing
    end, parts, p = len(data), [], start
    seg_start = start
    while True:
        p = data.find(b"\xff", p)
        if p < 0 or p + 1 >= end:
            parts.append(data[seg_start:])
            break
        nx = data[p + 1]
        if nx == 0 or nx == 0xFF:
            p += 1 if nx == 0xFF else 2
            continue
        parts.append(data[seg_start:p])
        if 0xD0 <= nx <= 0xD7:
            p += 2
            seg_start = p
            continue
        break
    parts = [s.replace(b"\xff\x00", b"\xff") for s in parts]
    grid = [0.0] * (gw * (my * (y[2] if len(sc) > 1 else 1)))
    qy = q[y[3]]
    total = mx * my
    per = dri or total
    mcu = 0
    for part in parts:
        if mcu >= total:
            break
        bits = _Bits(part)
        pred = dict((c[0], 0) for c in layout)
        for _ in range(per):
            if mcu >= total:
                break
            ux, uy = mcu % mx, mcu // mx
            for cid, hh, vv, td, ta in layout:
                dtab, atab = dct[td], act[ta]
                for v in range(vv):
                    for u in range(hh):
                        s = bits.sym(dtab)
                        if s:
                            pred[cid] += _extend(bits.get(s), s)
                        k = 1
                        while k < 64:
                            rs = bits.sym(atab)
                            r, s2 = rs >> 4, rs & 15
                            if s2:
                                k += r
                                bits.get(s2)
                            elif r != 15:
                                break
                            else:
                                k += 15
                            k += 1
                        if cid == y[0]:
                            grid[(uy * vv + v) * gw + ux * hh + u] = pred[cid] * qy / 8.0 + 128
            mcu += 1
    rows = [grid[r * gw:r * gw + yw] for r in range(yh)]
    return yw, yh, [v for row in rows for v in row]


def _small(bm, size=GRID):
    """size x size averages of the block means."""
    bw, bh, vals = bm
    out = []
    for gy in range(size):
        y0 = gy * bh // size
        y1 = max(y0 + 1, (gy + 1) * bh // size)
        for gx in range(size):
            x0 = gx * bw // size
            x1 = max(x0 + 1, (gx + 1) * bw // size)
            cell = [vals[yy * bw + xx] for yy in range(y0, y1) for xx in range(x0, x1)]
            out.append(sum(cell) / len(cell))
    return out


def _rot(g, size=GRID):
    return [g[(size - 1 - x) * size + y] for y in range(size) for x in range(size)]


def _corr(ga, gb):
    """(correlation, mean absolute difference) of two grids."""
    n = float(len(ga))
    ma, mb = sum(ga) / n, sum(gb) / n
    sa = (sum((v - ma) ** 2 for v in ga) / n) ** 0.5 or 1.0
    sb = (sum((v - mb) ** 2 for v in gb) / n) ** 0.5 or 1.0
    c = sum((x - ma) * (y - mb) for x, y in zip(ga, gb)) / (n * sa * sb)
    return c, sum(abs(x - y) for x, y in zip(ga, gb)) / n


class Looks(object):
    """Synology Photos' thumbnails of photos, as 16 x 16 brightness grids (read as root: @eaDir)."""

    def __init__(self):
        self.cache = {}

    def grid(self, path):
        if path not in self.cache:
            g = None
            base = os.path.join(os.path.dirname(path), "@eaDir", os.path.basename(path))
            for name in pc.THUMB_NAMES:
                try:
                    with open(os.path.join(base, name), "rb") as f:
                        data = f.read(pc.MAX_THUMB_BYTES + 1)
                except OSError:
                    continue
                try:
                    bm = block_means(data) if len(data) <= pc.MAX_THUMB_BYTES else None
                except (ValueError, IndexError, KeyError, ZeroDivisionError):
                    bm = None
                if bm and bm[0] >= 4 and bm[1] >= 4:
                    g = (bm[0] >= bm[1], _small(bm))       # (landscape, grid)
                    break
            self.cache[path] = g
        return self.cache[path]

    def why_not(self, a, ra, b, rb):
        """None when copy a looks like photo b in Synology Photos; else why both stay."""
        ga, gb = self.grid(a), self.grid(b)
        if not ga or not gb:
            return "no thumbnail from Synology Photos to compare yet: both stay (scan again later)"
        c, d = _corr(ga[1], gb[1])
        if ga[0] != gb[0] or c < LOOK_SAME:
            g = gb[1]
            for _ in range(3):
                g = _rot(g)
                if _corr(ga[1], g)[0] >= LOOK_SAME:
                    return "turned in one of them (an edit): both stay"
            return "they look different in Synology Photos (a crop, another frame or an edit): both stay"
        pa, pb = pc.pixels(ra), pc.pixels(rb)
        if not (pa and pb and max(pa, pb) >= 2 * min(pa, pb)) and d > LOOK_LEVELS:
            return "brighter, darker or retouched (an edit): both stay"
        return None


# --------------------------------------------------------------------------
# scan

def cmd_scan(args, cfg):
    t0 = time.time()
    dcfg = DedupeConfig(args.config)
    ctx = pc.setup(args, cfg)
    work = os.path.join(ctx.work, WORK_SUB)
    albums, in_albums, ids, lib = ps.her_albums(cfg, args.user, ctx.photos)
    pc.log("%s: %d albums (%d shared with %s), %d of the user's photos in them" % (
        args.user, len(albums), sum(1 for a in albums if not a["own"]), args.user, len(in_albums)))
    skip = side_folders(ctx, cfg)
    cache = pc.Cache(os.path.join(ctx.work, "cache.json"))          # read only, never saved
    # old scans: whole folders left out (not even read)
    try:
        tops = sorted(n for n in os.listdir(ctx.photos) if not pc.skip_dir(n) and os.path.isdir(
            os.path.join(ctx.photos, n)) and not os.path.islink(os.path.join(ctx.photos, n)))
    except OSError:
        tops = []
    scans = OrderedDict()
    for n in tops:
        if os.path.join(ctx.photos, n) in skip:
            continue                      # phone backup, uploads, sort folders: left out anyway
        why = scan_folder(n, dcfg)
        if why:
            scans[os.path.join(ctx.photos, n)] = why
    skip = skip + [p for p in scans if p not in skip]
    events = defaultdict(list)
    n, n_scan_files = 0, 0
    with pc.AsUser(ctx.pw):
        for path, st in pc.walk_files(ctx.photos, skip):
            if pc.kind_of(os.path.splitext(path)[1][1:].lower()) is None:
                continue
            rel = os.path.relpath(path, ctx.photos)
            event = rel.split("/")[0] if "/" in rel else ""
            if os.path.splitext(path)[1].lower() in (".tif", ".tiff"):
                n_scan_files += 1
                continue                  # not even read
            rec = cache.lookup(path, st)
            if scan_file(path, rec):
                n_scan_files += 1
                continue
            events[event].append((path, rec))
            n += 1
    pc.log("%s: %d photos and videos in %d event folders" % (args.user, n, len(events)))
    pc.log("left out: %s; %d folders with old scans or without a date (%s); %d files that are scans or have no "
           "camera inside" % (", ".join(os.path.relpath(s, ctx.home) for s in skip if s not in scans) or "nothing",
                              len(scans), ", ".join("%d %s" % (k, w) for w, k in Counter(scans.values()).most_common()),
                              n_scan_files))
    hasher = Hasher()
    nalb = lambda p: len(in_albums.get(p, ()))     # noqa: E731
    items, to_look = [], []

    def item(kind, path, rec, keeper, krec, reason):
        it = {"kind": kind, "src": path, "rel": os.path.relpath(path, ctx.photos), "size": rec["s"],
              "mtime": rec["m"], "keeper": keeper, "keeper_rel": os.path.relpath(keeper, ctx.photos),
              "keeper_size": krec["s"], "keeper_mtime": krec["m"], "reason": reason,
              "dims": "%sx%s" % (rec.get("w") or "?", rec.get("h") or "?"),
              "keeper_dims": "%sx%s" % (krec.get("w") or "?", krec.get("h") or "?"),
              "albums": [dict((k, v) for k, v in albums[i].items() if k != "items") for i in in_albums.get(path, ())],
              "keeper_item": ids.get(keeper)}
        if kind == "identical":
            it["sha1"] = hasher.sha1(path, rec["s"])
        kin = set(in_albums.get(keeper, ()))
        for a, i in zip(it["albums"], in_albums.get(path, ())):
            a["has_keeper"] = i in kin
        items.append(it)

    with pc.AsUser(ctx.pw):
        for event in sorted(events):
            files = events[event]
            gone = set()
            # 1. identical files: the one without a copy mark stays (it takes over the album places of
            # the others), then the one in the folder of its camera, in a subfolder rather than loose at the
            # top, with the camera's name, in more albums, in the folder with more photos, the shorter path
            in_dir = Counter(os.path.dirname(p) for p, _r in files)
            fit = Fit(files)
            for g in hasher.groups(files):
                g.sort(key=lambda x: (has_copy_mark(x[0]), -round(fit.camera(x[0], x[1]), 1), -fit.depth(x[0]),
                                      not camera_name(x[0]), -nalb(x[0]), -in_dir[os.path.dirname(x[0])], len(x[0]),
                                      x[0]))
                keeper, krec = g[0]
                for p, r in g[1:]:
                    item("identical", p, r, keeper, krec, "the same file as %s" % os.path.relpath(keeper, ctx.photos))
                    gone.add(p)
            # 2. other copies of one photo (same camera and moment, clearly the same)
            shots = defaultdict(list)
            for p, r in files:
                if p in gone:
                    continue
                k = pc.shot_key(r)
                if k:
                    shots[k].append((p, r))
            # a numbered series ("Lake Garda 1981 (1)" … "(252)"): more than 3 files of one name
            names = Counter(plain_name(p) for p, _r in files)
            series = {n for n, k in names.items() if k > 3}
            for members in shots.values():
                if len(members) < 2:
                    continue
                for g in clusters(members, lambda a, b: linked(a, b, series)):
                    g.sort(key=lambda x: (-pc.pixels(x[1]), has_copy_mark(x[0]) or is_edit(x[0], x[1]),
                                          -round(fit.camera(x[0], x[1]), 1), -fit.depth(x[0]), not camera_name(x[0]),
                                          -nalb(x[0]), -x[1]["s"], x[0]))
                    keeper, krec = g[0]
                    for p, r in g[1:]:
                        why, how = None, None
                        if r.get("k") != "photo":
                            why = "a video, not the same file"
                        elif is_edit(p, r) or is_edit(keeper, krec):
                            why = "an edit (%s): both stay" % ("this one" if is_edit(p, r) else "the other one")
                        elif other_shape(r, krec):
                            why = "another shape (a crop?): both stay"
                        else:
                            how = same_picture(p, r, keeper, krec)
                            if how == "turned":
                                why = "turned in one of them (the rotation flag inside): both stay"
                            elif not how:
                                why = "the same name and second, but not clearly the same picture (another frame, " \
                                      "a re-scan or a slightly changed copy): both stay"
                        if why:
                            item("listed", p, r, keeper, krec, why)
                        else:
                            bits = []
                            if pc.pixels(krec) > pc.pixels(r):
                                bits.append("smaller (%s vs %s)" % ("%sx%s" % (r.get("w"), r.get("h")),
                                                                   "%sx%s" % (krec.get("w"), krec.get("h"))))
                            if has_copy_mark(p) and not has_copy_mark(keeper):
                                bits.append("a copy's name")
                            item("version", p, r, keeper, krec, "another copy of %s%s" % (
                                os.path.relpath(keeper, ctx.photos), (": " + ", ".join(bits)) if bits else ""))
                            if how != "data":
                                to_look.append((items[-1], r, krec))
    # the camera's preview or the size alone is not enough: Synology Photos' thumbnails must look the
    # same too (an edit keeps the preview, a crop can be half the size); read as root (@eaDir)
    looks = Looks()
    for it, r, krec in to_look:
        why = looks.why_not(it["src"], r, it["keeper"], krec)
        if why:
            it["kind"], it["reason"] = "listed", why
    pc.log("compared in Synology Photos' thumbnails: %d, %d of them stay (edits, crops, turned)" % (
        len(to_look), sum(1 for it, _r, _k in to_look if it["kind"] == "listed")))
    # decided pairs (dedupe-decisions-<user>.txt): the one that goes goes like another copy
    dpath, decisions = read_decisions(args.user)
    if not os.path.isfile(dpath):
        pc.log("decisions: none (no %s next to dedupe.py)" % os.path.basename(dpath))
    if decisions:
        recs = dict((p, r) for fs in events.values() for p, r in fs)
        nfc = dict((unicodedata.normalize("NFC", p), p) for p in recs)      # "ä" typed one way or the other
        used, skipped = 0, []
        for line, g_rel, s_rel, why in decisions:
            g, k = [nfc.get(unicodedata.normalize("NFC", os.path.join(ctx.photos, x)), os.path.join(ctx.photos, x))
                    for x in (g_rel, s_rel)]
            g_rel, s_rel = os.path.relpath(g, ctx.photos), os.path.relpath(k, ctx.photos)
            # the scan's own item for this pair (either way round) gives way to the decision
            going = {it["src"] for it in items if it["kind"] != "listed" and {it["src"], it["keeper"]} != {g, k}}
            problem = None
            if g not in recs or k not in recs:
                problem = "not found (moved, deleted or left out)"
            elif g == k or g_rel.split("/")[0] != s_rel.split("/")[0]:
                problem = "not two files in one event folder"
            elif g in going:
                problem = "goes already"
            elif k in going:
                problem = "the one that stays goes itself"
            if problem:
                skipped.append("line %d: %s" % (line, problem))
                continue
            items[:] = [it for it in items if {it["src"], it["keeper"]} != {g, k}]
            # copies of the one that goes now go to the one that stays instead (same picture as it)
            kin = set(in_albums.get(k, ()))
            for it in items:
                if it["keeper"] == g and it["kind"] != "listed":
                    it.update({"keeper": k, "keeper_rel": s_rel, "keeper_size": recs[k]["s"],
                               "keeper_mtime": recs[k]["m"], "keeper_item": ids.get(k),
                               "keeper_dims": "%sx%s" % (recs[k].get("w") or "?", recs[k].get("h") or "?"),
                               "reason": it["reason"] + " – decided: %s stays instead" % s_rel})
                    if it["kind"] == "identical":
                        it["kind"] = "version"            # not byte-identical to the new one that stays
                        it.pop("sha1", None)
                    for a, i in zip(it["albums"], in_albums.get(it["src"], ())):
                        a["has_keeper"] = i in kin
            item("version", g, recs[g], k, recs[k], "decided (%s): %s stays%s" % (
                os.path.basename(dpath), s_rel, (" – " + why) if why else ""))
            used += 1
        pc.log("decisions (%s): %d used, %d skipped" % (os.path.basename(dpath), used, len(skipped)))
        for x in skipped:
            pc.log("  skipped %s" % x)
    # item ids of the photos that stay, where they must go into albums of a copy
    for it in items:
        if it["kind"] != "listed" and any(not a["has_keeper"] for a in it["albums"]) and it["keeper_item"] is None:
            try:
                it["keeper_item"] = lib.item_id(it["keeper_rel"])
            except pc.ApiError:
                it["keeper_item"] = None
            if it["keeper_item"] is None:
                it["kind"], it["reason"] = "listed", "the photo that stays is not in Synology Photos yet (not " \
                                                     "indexed): run scan again later"
    # folders the run would leave without files
    goes = {it["src"] for it in items if it["kind"] != "listed"}
    emptied = []
    with pc.AsUser(ctx.pw):
        for d in sorted({os.path.dirname(p) for p in goes}):
            if d == ctx.photos:
                continue
            rest = [p for p, _st in pc.walk_files(d, include_all=True) if p not in goes]
            if not rest:
                emptied.append(d)
    plan = {"version": VERSION, "created": dt.datetime.now().isoformat(timespec="seconds"), "user": args.user,
            "items": items, "emptied": emptied, "scans": [[os.path.relpath(p, ctx.photos), w] for p, w in scans.items()],
            "scan_files": n_scan_files, "scans_before": dcfg.scans_before}
    report = build_report(plan, ctx, time.time() - t0, cfg)
    cnt = Counter(it["kind"] for it in items)
    with pc.AsUser(ctx.pw):
        os.makedirs(work, exist_ok=True)
        with open(os.path.join(work, PLAN), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
        with open(os.path.join(work, "report.html"), "w", encoding="utf-8") as f:
            f.write(report)
        pc.log("identical copies: %d, other copies: %d (to the holding folder); listed only: %d" % (
            cnt["identical"], cnt["version"], cnt["listed"]))
        per = Counter(it["rel"].split("/")[0] for it in items if it["kind"] != "listed")
        for ev, k in per.most_common(15):
            pc.log("  %s: %d" % (ev, k))
        adds = sum(1 for it in items if it["kind"] != "listed" for a in it["albums"] if not a["has_keeper"])
        if adds:
            pc.log("  album places to take over: %d" % adds)
        pc.log("report: %s" % os.path.join(work, "report.html"))
    return 0


def build_report(plan, ctx, seconds, cfg):
    e = html.escape
    thumbs = pc.Thumbs(cfg.report_thumbnails)
    items = plan["items"]

    def img(path):
        uri = thumbs.src(path)
        return ('<img src="%s" alt="">' % uri) if uri else '<div class="noimg">no preview</div>'

    def albums_of(it):
        return ", ".join("“%s”%s" % (html.unescape(a["name"]), "" if a.get("has_keeper") else " (the one that "
                                     "stays goes in)") for a in it["albums"])

    p = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1">'
         '<title>Dedupe</title><style>%s</style></head><body><main>' % pc.CSS]
    p.append("<h1>Copies inside event folders: %s</h1>" % e(plan["user"]))
    p.append('<p class="muted">%s · %d s · read-only, nothing was changed.</p>' % (
        e(plan["created"].replace("T", " ")), round(seconds)))
    p.append('<p class="muted">Left out completely (not even read): %d folders with old scans (dated before %s) or '
             'without a date, and %d files that are scans (TIFF) or have no camera inside. Copies across event folders '
             'are left alone too.</p>' % (len(plan.get("scans", [])), plan.get("scans_before", ""),
                                          plan.get("scan_files", 0)))
    if plan.get("scans"):
        p.append('<details><summary>The folders left out (%d)</summary><ul class="files">%s</ul></details>' % (
            len(plan["scans"]), "".join("<li>%s · %s</li>" % (e(n), e(w)) for n, w in plan["scans"])))
    cnt = Counter(it["kind"] for it in items)
    p.append('<div class="wide"><table class="sum"><tr><th>What</th><th>Photos</th></tr>%s</table></div>' % "".join(
        '<tr><td><a href="#%s">%s</a></td><td class="n">%d</td></tr>' % (k, e(label), cnt[k])
        for k, label in KINDS.items()))
    per = defaultdict(Counter)
    for it in items:
        per[it["rel"].split("/")[0]][it["kind"]] += 1
    if per:
        p.append('<div class="wide"><table class="vids"><tr><th>Event folder</th><th>Identical</th><th>Other copies'
                 '</th><th>Listed</th></tr>%s</table></div>' % "".join(
                     '<tr><td class="f">%s</td><td class="n">%d</td><td class="n">%d</td><td class="n">%d</td></tr>' % (
                         e(ev), c["identical"], c["version"], c["listed"])
                     for ev, c in sorted(per.items(), key=lambda kv: (-sum(kv[1].values()), kv[0]))))
    notes = {"identical": "The same file twice: the one without a copy mark (' 1', '(2)', ' - Kopie') stays, then "
                          "the one in its camera's folder, in a subfolder rather than loose at the top, with the "
                          "camera's name. It takes over the album places of the others.",
             "version": "The same photo saved twice (a copy mark, a re-saved, smaller or renamed copy), and it looks "
                        "the same in Synology Photos' thumbnails: the one with the most pixels stays and takes over "
                        "the album places. Crops, brightened and turned copies are listed instead. What goes waits "
                        "in the holding folder, and undo brings it back.",
             "listed": "Nothing happens to these. Decide by hand: delete one in File Station, or keep both."}
    for k, label in KINDS.items():
        its = [it for it in items if it["kind"] == k]
        p.append('<h2 id="%s">%s (%d)</h2><p class="muted">%s</p>' % (k, e(label[0].upper() + label[1:]), len(its),
                                                                     e(notes[k])))
        if not its:
            continue
        by_ev = OrderedDict()
        for it in sorted(its, key=lambda x: x["rel"]):
            by_ev.setdefault(it["rel"].split("/")[0], []).append(it)
        for ev, group in by_ev.items():
            cards = []
            for it in group:
                lbl = ("goes", "stays") if k != "listed" else ("this one", "and this one")
                cards.append('<div class="card"><div class="pair"><div>%s<div class="lbl">%s</div></div><div>%s'
                             '<div class="lbl">%s</div></div></div>%s (%s)<br>%s (%s)<br><i>%s</i>%s</div>' % (
                                 img(it["src"]), lbl[0], img(it["keeper"]), lbl[1], e(it["rel"]), e(it["dims"]),
                                 e(it["keeper_rel"]), e(it["keeper_dims"]), e(it["reason"]),
                                 ("<br>in " + e(albums_of(it))) if it["albums"] else ""))
            p.append('<details%s><summary>%s (%d)</summary><div class="grid" style="margin-top:8px">%s</div>'
                     '</details>' % (" open" if len(by_ev) <= 3 else "", e(ev), len(group), "".join(cards)))
    if plan["emptied"]:
        p.append("<h2>Folders left without files (%d)</h2><p class=\"muted\">They go to the holding folder too."
                 "</p><ul class=\"files\">%s</ul>" % (len(plan["emptied"]), "".join(
                     "<li>%s</li>" % e(os.path.relpath(d, ctx.photos)) for d in plan["emptied"])))
    p.append("<h2>Next step</h2><p><code>apply --test</code> takes one of each kind: check the folder and its album "
             "in Synology Photos and <code>PhotoCleanup/Dedupe/holding</code>. Then <code>apply</code>. "
             "<code>undo</code> reverses the last apply.</p>")
    p.append("</main></body></html>")
    return "".join(p)


# --------------------------------------------------------------------------
# apply

def cmd_apply(args, cfg):
    ctx = pc.setup(args, cfg)
    work = os.path.join(ctx.work, WORK_SUB)
    with pc.AsUser(ctx.pw):
        try:
            with open(os.path.join(work, PLAN), encoding="utf-8") as f:
                plan = json.load(f)
        except (OSError, ValueError):
            raise pc.ConfigError("no plan: run scan first")
        lock = pc.Lock(os.path.join(ctx.work, ".lock"))
        lock.__enter__()
        journal = pc.Journal(work)
    try:
        return apply_inner(args, cfg, plan, ctx, work, journal)
    finally:
        journal.close()
        with pc.AsUser(ctx.pw):
            if journal.count == 0:
                os.remove(journal.path)
            lock.__exit__()


def pick_test(items):
    """One of each kind, preferably one whose photo that stays takes over an album place."""
    out = []
    for k in ("identical", "version"):
        cand = [it for it in items if it["kind"] == k]
        cand.sort(key=lambda it: (all(a.get("has_keeper") for a in it["albums"]), not it["albums"], it["rel"]))
        out += cand[:1]
    return out


def apply_inner(args, cfg, plan, ctx, work, journal):
    if plan.get("user") != args.user:
        raise pc.ConfigError("the plan was made for %s: run scan again" % plan.get("user"))
    if plan.get("version") != VERSION:
        raise pc.ConfigError("the plan was made by dedupe %s, this is %s: run scan again" % (
            plan.get("version"), VERSION))
    items = [i for i in plan["items"] if i["kind"] in ("identical", "version")]
    if args.test:
        items = pick_test(items)
    pc.log("apply%s: %d photo%s from the scan of %s" % (" --test" if args.test else "", len(items),
                                                       "" if len(items) == 1 else "s", plan["created"]))
    lib = ps.Lib(cfg, args.user)
    done, left, ready = Counter(), [], []
    with pc.AsUser(ctx.pw):
        for it in items:
            if not pc.unchanged(it["src"], it["size"], it["mtime"]):
                if not os.path.lexists(it["src"]):
                    done["already gone"] += 1
                else:
                    left.append((it, "changed since the scan"))
                continue
            if not pc.unchanged(it["keeper"], it["keeper_size"], it["keeper_mtime"]):
                left.append((it, "the photo that stays changed or is gone since the scan"))
                continue
            if it["kind"] == "identical":
                try:
                    if pc.file_sha1(it["src"]) != pc.file_sha1(it["keeper"]):
                        left.append((it, "no longer the same file"))
                        continue
                except OSError as err:
                    left.append((it, "reading: %s" % err))
                    continue
            ready.append(it)
    # 1. the photo that stays into the albums of its copy
    present, failed = {}, {}
    album_of = {}
    for it in ready:
        for a in it["albums"]:
            album_of[a["id"]] = a
    for it in ready:
        for a in it["albums"]:
            if a["id"] in failed:
                continue
            if a["id"] not in present:
                try:
                    present[a["id"]] = lib.album_items(a)
                except pc.ApiError as err:
                    failed[a["id"]] = "listing the album: %s" % err
                    continue
            had = it["keeper_item"] in present[a["id"]]
            if not had:
                try:
                    lib.add_to(a, it["keeper_item"])
                except pc.ApiError as err:
                    failed[a["id"]] = ps.refusal(str(err), args.user)
                    pc.log("  album %s: adding refused (%s)" % (html.unescape(a["name"]), err))
                    continue
                present[a["id"]].add(it["keeper_item"])
                done["album places taken over"] += 1
            journal.write(op="album", album=a["id"], name=a["name"], own=a["own"], code=a["code"],
                          keeper_item=it["keeper_item"], added=not had, src=it["src"], keeper=it["keeper"])
    for aid in list(present):
        if aid not in failed:
            try:
                present[aid] = lib.album_items(album_of[aid])
            except pc.ApiError as err:
                failed[aid] = "listing the album: %s" % err
    ok = []
    for it in ready:
        missing = [a for a in it["albums"] if a["id"] in failed or it["keeper_item"] not in present.get(a["id"], ())]
        if missing:
            left.append((it, "album %s: %s; the copy stays" % (
                ", ".join(html.unescape(a["name"]) for a in missing),
                "; ".join(sorted({failed.get(a["id"], "the photo that stays is not in it after adding")
                                  for a in missing})))))
        else:
            ok.append(it)
    # 2. the copies to the holding folder (they leave their albums with it), 3. empty folders
    holding = os.path.join(work, "holding", journal.run_id)
    with pc.AsUser(ctx.pw):
        for it in ok:
            dst = os.path.join(holding, "removed" if it["kind"] == "identical" else "versions",
                               os.path.relpath(it["src"], ctx.home))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                pc.move(it["src"], dst)
                journal.write(op="move", src=it["src"], dst=dst)
                done["identical copies to the holding folder" if it["kind"] == "identical"
                     else "other copies to the holding folder"] += 1
            except OSError as err:
                left.append((it, "moving: %s" % err))
        tops = set()
        for it in ok:
            d = os.path.dirname(it["src"])
            if not (pc.inside(d, ctx.photos) and d != ctx.photos and pc.empty_tree(d)):
                continue
            while os.path.dirname(d) != ctx.photos and pc.empty_tree(os.path.dirname(d)):
                d = os.path.dirname(d)
            tops.add(d)
        for d in sorted(tops):
            if any(t != d and pc.inside(d, t) for t in tops) or not os.path.isdir(d):
                continue
            dst = os.path.join(holding, "emptied", os.path.relpath(d, ctx.home))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                pc.move(d, dst)
                journal.write(op="move", src=d, dst=dst, folder=True)
                done["empty folders"] += 1
            except OSError as err:
                pc.log("  note: %s is empty, but could not be moved (%s)" % (d, err))
    one = {"album places taken over": "album place taken over", "identical copies to the holding folder":
           "identical copy to the holding folder", "other copies to the holding folder": "other copy to the holding "
           "folder", "empty folders": "empty folder"}
    pc.log("done: %s" % (", ".join("%d %s" % (n, one.get(k, k) if n == 1 else k) for k, n in done.items())
                         or "nothing changed"))
    reasons = Counter(why for _, why in left)
    for why, n in sorted(reasons.items()):
        pc.log("  kept (the copy stays): %d × %s" % (n, why))
    for it, why in left[:30]:
        pc.log("    %s: %s" % (it["rel"], why))
    if args.test:
        for it in ok:
            pc.log("test: %s -> holding (%s stays)%s" % (it["rel"], it["keeper_rel"], (" in " + ", ".join(
                html.unescape(a["name"]) for a in it["albums"])) if it["albums"] else ""))
        if journal.count:
            pc.log("test run finished: check the folder, its album and PhotoCleanup/Dedupe/holding; 'undo' reverses "
                   "it")
    return 1 if left else 0


# --------------------------------------------------------------------------
# undo

def cmd_undo(args, cfg):
    ctx = pc.setup(args, cfg)
    work = os.path.join(ctx.work, WORK_SUB)
    with pc.AsUser(ctx.pw):
        journals = sorted(pc.glob.glob(os.path.join(work, "journal-*.jsonl")), key=pc.journal_order)
        if not journals:
            pc.log("nothing to undo")
            return 0
        path = journals[-1]
        with open(path, encoding="utf-8") as f:
            ops = [json.loads(line) for line in f if line.strip()]
        lock = pc.Lock(os.path.join(ctx.work, ".lock"))
        lock.__enter__()
    try:
        return undo_inner(args, cfg, ctx, work, path, ops)
    finally:
        with pc.AsUser(ctx.pw):
            lock.__exit__()


def undo_inner(args, cfg, ctx, work, path, ops):
    """The copies back; once Synology Photos has indexed them, into their albums again; then the photo
    that stayed is taken out of the albums apply had put it in. Can run again after a problem."""
    run_id = os.path.basename(path)[len("journal-"):-len(".jsonl")]
    pc.log("undo %s: %d steps" % (os.path.basename(path), len(ops)))
    problems, back = [], set()
    with pc.AsUser(ctx.pw):
        for op in reversed([o for o in ops if o["op"] == "move"]):
            try:
                if os.path.lexists(op["dst"]) and not os.path.lexists(op["src"]):
                    os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
                    pc.move(op["dst"], op["src"])
                    back.add(op["src"])
                elif os.path.lexists(op["src"]) and not os.path.lexists(op["dst"]):
                    back.add(op["src"])
                else:
                    problems.append("can't move back %s" % op["dst"])
            except OSError as err:
                problems.append("moving back %s: %s" % (op["src"], err))
    albums = [o for o in ops if o["op"] == "album"]
    if albums:
        lib = ps.Lib(cfg, args.user)
        want = {o["src"] for o in albums if o["src"] in back}
        ids, deadline = {}, time.time() + WAIT_MINUTES * 60
        while True:
            for src in sorted(want - set(ids)):
                try:
                    iid = lib.item_id(os.path.relpath(src, ctx.photos))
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
                if o["added"] and o["keeper_item"] in present[o["album"]]:
                    try:
                        lib.remove_from(a, o["keeper_item"])
                    except pc.ApiError as err:
                        raise pc.ApiError("taking out the photo that stayed was refused (%s); remove it by hand in "
                                          "Synology Photos" % str(err).split("failed: ")[-1])
                    present[o["album"]].discard(o["keeper_item"])
            except pc.ApiError as err:
                problems.append("album %s, %s: %s" % (html.unescape(o["name"]), os.path.basename(o["src"]), err))
    for p in problems:
        pc.log("  problem: %s" % p)
    with pc.AsUser(ctx.pw):
        if not problems:
            os.replace(path, path[:-len(".jsonl")] + ".undone")
            base = os.path.join(work, "holding", run_id)
            for d, _dirs, _files in os.walk(base, topdown=False) if os.path.isdir(base) else ():
                if not os.listdir(d):
                    os.rmdir(d)
    pc.log("undo finished%s" % ("" if not problems else " with %d problems (see above); the journal is kept, "
                                "run undo again later" % len(problems)))
    return 1 if problems else 0


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Copies of a photo inside one event folder: one stays")
    ap.add_argument("command", choices=("scan", "apply", "undo"))
    ap.add_argument("--user", required=True, help="DSM user whose Photos are checked")
    ap.add_argument("--config", default=pc.DEFAULT_CONFIG, help="settings file (photocleanup.conf)")
    ap.add_argument("--test", action="store_true", help="apply: one of each kind")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    pc.log("dedupe %s %s --user %s%s (photocleanup %s)" % (VERSION, args.command, args.user,
                                                         " --test" if args.test else "", pc.VERSION))
    cfg = None
    try:
        if xc.version_tuple(pc.VERSION) < NEEDS_PHOTOCLEANUP:
            raise pc.ConfigError("photocleanup.py %s is too old (1.7.6 or later needed)" % pc.VERSION)
        if os.geteuid() != 0:
            raise pc.ConfigError("run it as root (Task Scheduler, user root): it asks Synology Photos about albums")
        cfg = pc.Config(args.config)
        if args.command == "scan":
            return cmd_scan(args, cfg)
        if args.command == "apply":
            return cmd_apply(args, cfg)
        return cmd_undo(args, cfg)
    except (pc.ConfigError, pc.ApiError, OSError) as e:
        pc.log("ERROR: %s" % e)
        return 1
    finally:
        # the shared log of the photo scripts (the catalog's Scripts tab reads it)
        try:
            if cfg is not None:
                ctx = pc.setup(args, cfg)
                with pc.AsUser(ctx.pw):
                    pc.write_log(ctx)
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
