#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
whatsnew.py 1.1.1 - "What's new" emails for Synology Photos albums.

Once a day, only what is worth seeing, one email per person, only on days
with news:
  * a new album: shared with you, or made for you by a script (Album Tool,
    Album Pairs, Sanity fix), with a few of its photos
  * photos someone else added to an album you see
  * new photos in your albums (what the Album Tool adds from their folders)
Left out: what the cleanup scripts did (their undo journals of the last
days: photos moved, swapped, handed over, merged, copies that went), photos
that left an album, albums that are gone, and what you added yourself by
hand. The log says how much was left out.

Author:   Egbert H. Schroeer
License:  MIT, see LICENSE
Needs:    onthisday.py 1.5 or later in the same folder; its settings file
          (onthisday.conf) for mail, people and wording. Set news = no there,
          so On This Day leaves the news to this email.

Run from Task Scheduler as root, one task per person, e.g. daily at 18:00:

    /usr/bin/python3 /volume1/homes/<admin>/Scripts/onthisday/whatsnew.py --user <name>

Notes of what the albums held: state_dir/whatsnew-<user>.json (root only).
The first run, and a run after a pause of more than 8 days, only takes notes.

1.1.0 (3 Oct 2026): new albums of any kind first (also those Album Pairs
makes), with photos from across the album; "N new photos in …" instead of "Album Tool added …"; no warnings
about photos that left or albums that are gone; changes found in the cleanup
scripts' journals (dedupe, phoneswap, handover, joinfolders, albumpairs,
sharedcheck, mediasort, videotidy, orient, sanityfix) and photos already in
the album under another number (moved, swapped, re-read) are not news; at
most 8 lines, the rest in one.

Standard library only.
"""

import argparse
import datetime as dt
import glob
import json
import os
import pwd
import re
import smtplib
import ssl
import subprocess
import sys
import time
from collections import Counter

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    import onthisday as otd
except ImportError:
    sys.stderr.write("whatsnew.py needs onthisday.py in the same folder (%s)\n" % SCRIPT_DIR)
    sys.exit(1)

__author__ = "Egbert H. Schroeer"
__license__ = "MIT"
VERSION = "1.1.1"
__version__ = VERSION
NEEDS_ONTHISDAY = (1, 5, 0)
JOURNAL_RE = re.compile(r"^journal-(\d{8}-\d{6})(?:-\d+)?\.jsonl$")
JOURNAL_DAYS = 8        # journals of the last days are read; older notes than this: only noted
MAX_NEWS = 8            # lines in one email; the rest in one line
ALBUM_PHOTOS = 6        # photos shown for a new album
WORK_FOLDER = "PhotoCleanup"
CLEANUP = ("handover", "join", "albumpairs", "phoneswap", "sharedcheck", "videotidy", "mediasort", "dedupe",
           "orient", "sanityfix")     # their changes are housekeeping, not news (photocleanup's sorting is new photos)
MADE_BY = ("albumtool", "albumpairs", "sanityfix")    # their "create" is a new album for you
TEXTS = {
    "whatsnew_shared_album": "{who} shared a new album with you: {album} ({photos})",
    "whatsnew_new_album": "New album: {album} ({photos})",
    "whatsnew_new_photos_one": "1 new photo in {album}",
    "whatsnew_new_photos_many": "{n} new photos in {album}",
    "whatsnew_more": "And new photos in {n} more albums",
}
log = otd.log


def version_tuple(text):
    return tuple(int(x) for x in re.findall(r"\d+", text)[:3])


def text(cfg, key):
    return cfg.texts.get(key, fallback=TEXTS.get(key, key))


# --------------------------------------------------------------------------
# What the scripts did lately, from their undo journals

def journal_facts(cfg, users):
    """{"paths": files moved somewhere by a cleanup script, "items": item ids a cleanup script put into an album,
    "created": album ids a script made, "tool_added": {album id: item ids the Album Tool added}} of the last
    JOURNAL_DAYS days, for all of you. Undone runs (.undone) don't count."""
    facts = {"paths": set(), "items": set(), "created": set(), "tool_added": {}}
    cutoff = dt.datetime.now() - dt.timedelta(days=JOURNAL_DAYS)
    for user in users:
        try:
            home = pwd.getpwnam(user).pw_dir
        except KeyError:
            continue
        base = os.path.join(home, WORK_FOLDER)
        if not os.path.isdir(base) or os.path.islink(base):
            continue
        dirs = [("photocleanup", base)]
        for n in sorted(os.listdir(base)):
            p = os.path.join(base, n)
            if os.path.isdir(p) and not os.path.islink(p) and n.lower() in CLEANUP + ("albumtool",):
                dirs.append((n.lower(), p))
        for script, d in dirs:
            for p in sorted(glob.glob(os.path.join(d, "journal-*.jsonl"))):
                m = JOURNAL_RE.match(os.path.basename(p))
                if not m or os.path.islink(p):
                    continue
                s = m.group(1)
                try:
                    if dt.datetime(int(s[:4]), int(s[4:6]), int(s[6:8]), int(s[9:11]), int(s[11:13])) < cutoff:
                        continue
                    with open(p, encoding="utf-8") as f:
                        ops = [json.loads(line) for line in f if line.strip()]
                except (OSError, ValueError):
                    continue
                for op in ops:
                    if isinstance(op, dict):
                        note_op(facts, script, op)
    return facts


def note_op(facts, script, op):
    kind = op.get("op")
    if kind == "create" and script in MADE_BY:
        facts["created"].add(str(op.get("id") if op.get("id") is not None else op.get("album")))
    if script == "albumtool":
        if kind == "add":
            facts["tool_added"].setdefault(str(op.get("id")), set()).update(str(i) for i in op.get("items") or [])
        return
    if script not in CLEANUP:
        return
    for k in ("dst", "dest", "target"):
        if isinstance(op.get(k), str):
            facts["paths"].add(op[k])
    for k in ("keeper_item", "phone_item", "item"):
        if op.get(k) is not None and not isinstance(op.get(k), (dict, list)):
            facts["items"].add(str(op[k]))
    if kind in ("add", "add_hers", "into"):
        facts["items"].update(str(i) for i in op.get("items") or [])


# --------------------------------------------------------------------------
# The news

def photos(n):
    return "1 photo" if n == 1 else "%d photos" % n


def key_of(raw):
    return [str(raw.get("filename") or "").lower(), raw.get("time")]


def path_of(raw, album, locator):
    item = otd.Item(raw, "album") if isinstance(raw.get("time"), int) else None
    if item is None:
        return ""
    root = locator.place(item, raw)
    return os.path.join(root, item.folder.strip("/"), item.filename) if root else ""


def spread_ids(album, n):
    """n photo ids from across the album (time order), for a new album's preview."""
    raws = sorted((r for r in album["items"].values() if isinstance(r.get("time"), int)),
                  key=lambda r: (r["time"], str(r.get("filename") or "")))
    pick = raws if len(raws) <= n * 2 else [raws[int(len(raws) * (k + 0.5) / (n * 2))] for k in range(n * 2)]
    return [str(r.get("id")) for r in pick]


def build_news(cfg, roots, me, old, snap, locator, facts, hidden):
    t = cfg.texts
    names = locator.names()
    albums_new, added = [], []
    for oid, nid in otd.pair_albums(old.get("albums") or {}, snap):
        o = old["albums"].get(oid) if oid else None
        n = snap.get(nid) if nid else None
        if n is None:
            hidden["albums gone or no longer shared"] += 1
            continue
        if n["items"] is None or n.get("smart") or not n["items"]:
            continue
        if o is None:
            if n["shared"] and n["owner"] != me:
                line = otd.fmt(text(cfg, "whatsnew_shared_album"), who=names.get(n["owner"]) or t["someone"],
                               album=n["name"], n=len(n["items"]), photos=photos(len(n["items"])))
            elif nid in facts["created"]:
                line = otd.fmt(text(cfg, "whatsnew_new_album"), album=n["name"], n=len(n["items"]),
                               photos=photos(len(n["items"])))
            else:
                hidden["albums you made by hand"] += 1
                continue
            show = cfg.news_photos
            cfg.news_photos = ALBUM_PHOTOS
            try:
                items = otd.news_items(n, spread_ids(n, ALBUM_PHOTOS), cfg, roots, locator)
            finally:
                cfg.news_photos = show
            items.sort(key=lambda i: (i.time, i.filename))
            albums_new.append(otd.News(line, items, max(0, len(n["items"]) - len(items))))
            continue
        before = set(str(x) for x in o.get("items") or [])
        keys = set(tuple(k) for k in (o.get("keys") or {}).values())
        gone = len(before - set(n["items"]))
        if gone:
            hidden["photos that left an album"] += gone
        by_who = {}
        for i, raw in n["items"].items():
            if i in before:
                continue
            if tuple(key_of(raw)) in keys:
                hidden["the same photo under a new number (moved, swapped, re-read)"] += 1
                continue
            if i in facts["items"]:
                hidden["put in by a cleanup script"] += 1
                continue
            owner = raw.get("owner_user_id")
            adder = n["owner"] if owner in (0, None) else owner     # a Shared Space photo: the album's owner
            if adder == me and i not in facts["tool_added"].get(nid, ()):
                hidden["added by you"] += 1
                continue
            if facts["paths"] and path_of(raw, n, locator) in facts["paths"]:
                hidden["moved in by a cleanup script"] += 1
                continue
            by_who.setdefault("new" if adder == me else adder, []).append(i)
        for adder, ids in by_who.items():
            if adder == "new":
                line = otd.fmt(text(cfg, "whatsnew_new_photos_one" if len(ids) == 1 else "whatsnew_new_photos_many"),
                               n=len(ids), album=n["name"])
            else:
                line = otd.fmt(t["news_added_one" if len(ids) == 1 else "news_added_many"],
                               who=names.get(adder) or t["someone"], n=len(ids), album=n["name"])
            added.append((len(ids), otd.News(line, otd.news_items(n, ids, cfg, roots, locator),
                                             max(0, len(ids) - cfg.news_photos))))
    added.sort(key=lambda x: -x[0])
    news = albums_new + [nw for _, nw in added]
    if len(news) > MAX_NEWS:
        rest = len(news) - (MAX_NEWS - 1)
        news = news[:MAX_NEWS - 1] + [otd.News(otd.fmt(text(cfg, "whatsnew_more"), n=rest))]
    return news


# --------------------------------------------------------------------------
# Notes of what the albums held (with each photo's name and time)

def save_state(cfg, user, snap, today, old=None):
    os.makedirs(cfg.state_dir, mode=0o700, exist_ok=True)
    data = {"date": today.isoformat(), "time": int(time.time()), "version": VERSION, "albums": {}}
    for aid, a in snap.items():
        if a["items"] is None:
            prev = ((old or {}).get("albums") or {}).get(aid)
            if prev:
                data["albums"][aid] = prev          # not readable today: the last notes
            continue
        data["albums"][aid] = {"name": a["name"], "owner": a["owner"], "shared": a["shared"],
                               "items": sorted(a["items"]),
                               "keys": {i: key_of(r) for i, r in a["items"].items()}}
    path = otd.state_path(cfg, user, "whatsnew")
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def notes_only(old, today):
    """Why this run only takes notes, or ''."""
    if old is None:
        return "first run"
    if not any("keys" in a for a in (old.get("albums") or {}).values()):
        return "first run of whatsnew 1.1 (notes with names and times)"
    try:
        age = (today - dt.date.fromisoformat(old.get("date", ""))).days
    except ValueError:
        return "notes without a date"
    if age > JOURNAL_DAYS:
        return "the last notes are %d days old (a pause): everything in between would be news" % age
    return ""


def build_text(cfg, today, news):
    lines = [otd.fmt(cfg.texts["whatsnew_subject"], date=cfg.date_text(today)), ""]
    for nw in news:
        more = (" (%s)" % otd.fmt(cfg.texts["news_more"], n=nw.more)) if nw.more else ""
        lines.append("%s%s" % (nw.text, more))
    if cfg.photos_link:
        lines += ["", cfg.photos_link]
    return "\n".join(lines)


def run(args):
    if not otd.USER_RE.match(args.user):
        raise otd.ConfigError("invalid user name %r" % args.user)
    try:
        pw = pwd.getpwnam(args.user)
    except KeyError:
        raise otd.ConfigError("DSM user %r not found" % args.user)
    cfg = otd.Config(args.config)
    today = dt.date.today()
    home = pw.pw_dir if os.path.isdir(pw.pw_dir) else "/var/services/homes/" + args.user
    roots = otd.photo_roots(cfg, home)
    section = cfg.user_section(args.user)
    if section is not None and section.get("photos_link", "").strip():
        cfg.photos_link = section.get("photos_link").strip()
    to_addr = ""
    if not args.dry_run:
        to_addr = section.get("email", "").strip() if section is not None else ""
        if not to_addr:
            raise otd.ConfigError("no email address for %s: add [user:%s] with email = ..." % (args.user, args.user))
        if cfg.email["transport"].strip().lower() == "dsm":      # fail early, before reading the albums
            otd.find_ssmtp(cfg)
            otd.dsm_sender(cfg)
        elif cfg.email["smtp_user"].strip():
            otd.read_secret(cfg.email["secret_dir"].strip())

    api = otd.PhotosApi(cfg.synowebapi, args.user)
    api.additional = ["thumbnail"]      # no picking here, so no star ratings
    stats = {}
    me = api.my_id()
    albums, complete = otd.read_albums(api, me, stats)
    if not complete:
        log("note: an album list couldn't be read; nothing compared today")
        return 1
    locator = otd.Locator(api, cfg, roots)
    locator.api_me = me

    old = otd.load_news_state(cfg, args.user, "whatsnew")
    why = notes_only(old, today)
    if why:
        log("%s: what the albums hold now is noted; news from the next run on" % why)
        if not args.dry_run:
            save_state(cfg, args.user, albums, today, old)
        return 0

    users = sorted(set(locator.names().values()) | {args.user})
    facts = journal_facts(cfg, users)
    hidden = Counter()
    news = build_news(cfg, roots, me, old, albums, locator, facts, hidden)
    log("%s, %s: %d news; %d albums, %d API calls; journals of %s: %d new albums by scripts, %d photos moved, "
        "%d put into albums" % (args.user, today.isoformat(), len(news), len(albums), api.calls, ", ".join(users),
                                len(facts["created"]), len(facts["paths"]), len(facts["items"])))
    if hidden:
        log("left out: %s" % "; ".join("%s %d" % kv for kv in hidden.most_common()))

    if args.dry_run:
        for nw in news:
            print("  %s%s" % (nw.text, (" (%s)" % otd.fmt(cfg.texts["news_more"], n=nw.more)) if nw.more else ""))
            for item in nw.items:
                print("    %s %s/%s" % (otd.utc_hhmm(item.time), item.folder.rstrip("/"), item.filename))
        return 0
    if not news:
        log("nothing new, nothing sent")
        save_state(cfg, args.user, albums, today, old)
        return 0

    images = {}
    for nw in news:
        for item in nw.items:
            try:
                images[id(item)] = otd.read_thumb(item.thumb, item.root)
            except (OSError, ValueError, TypeError) as e:
                log("skipping %s: %s" % (item.thumb, e))
        nw.items = [i for i in nw.items if id(i) in images]
    keep = [i for nw in news for i in nw.items]
    sizes = {id(i): otd.jpeg_size(images[id(i)]) for i in keep}
    cids = {id(i): otd.make_msgid("wn")[1:-1] for i in keep}
    t = cfg.texts
    date_text = cfg.date_text(today)
    summary = otd.fmt(t["whatsnew_summary_one" if len(news) == 1 else "whatsnew_summary_many"],
                      date=date_text, count=len(news))
    page = otd.build_html(cfg, today, [], lambda i: "cid:" + cids[id(i)], lambda i: sizes.get(id(i)), news,
                          heading=t["whatsnew_heading"], summary=summary, footer=t["whatsnew_footer"])
    subject = otd.fmt(t["whatsnew_subject"], date=date_text)
    imgs = [(cids[id(i)], otd.jpg_name(i.filename), images[id(i)], "jpeg") for i in keep]
    size = otd.send_email(cfg, to_addr, subject, build_text(cfg, today, news), page, imgs)
    log("emailed %d news with %d photos to %s (%d KB)" % (len(news), len(keep), to_addr, size // 1024))
    save_state(cfg, args.user, albums, today, old)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="What's new in the Synology Photos albums, by email")
    ap.add_argument("--user", required=True, help="DSM user name, e.g. alice")
    ap.add_argument("--config", default=otd.DEFAULT_CONFIG, help="settings file (default: onthisday.conf)")
    ap.add_argument("--dry-run", action="store_true", help="only list the news; nothing sent, nothing noted")
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    log("whatsnew %s --user %s%s" % (VERSION, args.user, " --dry-run" if args.dry_run else ""))
    try:
        if version_tuple(otd.VERSION) < NEEDS_ONTHISDAY:
            raise otd.ConfigError("onthisday.py %s is too old, %d.%d.%d or later is needed"
                                  % ((otd.VERSION,) + NEEDS_ONTHISDAY))
        return run(args)
    except (otd.ApiError, otd.ConfigError, otd.DeliveryError, OSError, smtplib.SMTPException, ssl.SSLError,
            subprocess.TimeoutExpired) as e:
        log("ERROR: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
