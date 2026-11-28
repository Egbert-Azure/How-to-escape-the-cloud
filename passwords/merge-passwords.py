#!/usr/bin/env python3
# merge-passwords.py - combine password exports into one Bitwarden import file
# Egbert H. Schroeer, version 1.0
#
# Use:  python3 merge-passwords.py edge.csv apple.csv
# Writes bitwarden-import.csv and merge-report.txt next to the first file.
# Nothing leaves the Mac. The report holds no passwords.

import csv
import os
import sys
from urllib.parse import urlsplit

# Column names in the exports (Edge/Chrome, Apple Passwords), lower case
COLUMNS = {
    "name": ("name", "title"),
    "url": ("url",),
    "username": ("username",),
    "password": ("password",),
    "notes": ("note", "notes"),
    "otp": ("otpauth",),
}

BITWARDEN = ["folder", "favorite", "type", "name", "notes", "fields", "reprompt",
             "login_uri", "login_username", "login_password", "login_totp"]


def site(url):
    """Short site name for comparing: https://www.amazon.com/x -> amazon.com"""
    url = (url or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def read_export(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        heads = {h.strip().lower(): h for h in (reader.fieldnames or [])}
        if "password" not in heads:
            sys.exit(f"{os.path.basename(path)}: no 'password' column - is this a password export?")
        rows = []
        for raw in reader:
            row = {}
            for key, names in COLUMNS.items():
                col = next((heads[n] for n in names if n in heads), None)
                row[key] = (raw.get(col) or "").strip() if col else ""
            row["source"] = os.path.basename(path)
            if row["password"] or row["username"]:
                rows.append(row)
        return rows


def main():
    if len(sys.argv) < 2:
        sys.exit("Use: python3 merge-passwords.py edge.csv apple.csv")
    files = sys.argv[1:]
    rows = [r for p in files for r in read_export(p)]

    kept, seen, dropped = [], {}, 0
    for r in rows:
        # no web address: compare by name instead
        key = (site(r["url"]) or r["name"].lower(), r["username"].lower(), r["password"])
        if key in seen:
            first = seen[key]
            if r["notes"] and r["notes"] not in first["notes"]:
                first["notes"] = (first["notes"] + "\n" + r["notes"]).strip()
            dropped += 1
            continue
        seen[key] = r
        kept.append(r)

    # Same site and user name, different password: keep all, mark for a look
    groups = {}
    for r in kept:
        if site(r["url"]):
            groups.setdefault((site(r["url"]), r["username"].lower()), []).append(r)
    check = [g for g in groups.values() if len(g) > 1]
    for g in check:
        for r in g:
            r["name"] = (r["name"] or site(r["url"])) + " (check)"

    folder = os.path.dirname(os.path.abspath(files[0]))
    out = os.path.join(folder, "bitwarden-import.csv")
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(BITWARDEN)
        for r in kept:
            w.writerow(["", "", "login", r["name"] or site(r["url"]), r["notes"], "", "0",
                        r["url"], r["username"], r["password"], ""])

    report = os.path.join(folder, "merge-report.txt")
    with open(report, "w", encoding="utf-8") as f:
        f.write(f"Read: {len(rows)}   Duplicates dropped: {dropped}   Written: {len(kept)}\n\n")
        f.write("Same site and user name, different passwords - named '(check)' in Bitwarden.\n")
        f.write("Keep the one that works, delete the other:\n")
        for g in check:
            r = g[0]
            f.write(f"  {site(r['url'])}  {r['username']}  ({len(g)} entries: "
                    f"{', '.join(x['source'] for x in g)})\n")
        if not check:
            f.write("  none\n")
        f.write("\nLogins with a verification code in Apple Passwords - set these up in Secure SignIn:\n")
        otp = [r for r in rows if r["otp"]]
        for r in otp:
            f.write(f"  {site(r['url']) or r['name']}  {r['username']}\n")
        if not otp:
            f.write("  none\n")

    print(f"Written: {out}")
    print(f"Report:  {report}")
    print(f"{len(rows)} read, {dropped} duplicates dropped, {len(kept)} written, "
          f"{sum(len(g) for g in check)} marked (check).")


if __name__ == "__main__":
    main()
