#!/usr/bin/env python3
"""vcfmerge.py - merge duplicate contacts in a vCard (.vcf) export.

Author:  Egbert H. Schroeer
Version: 1.0.0 (2026-10-20)

Usage:   python3 vcfmerge.py <export.vcf>

Writes <export>-merged.vcf and <export>-merge-report.txt next to the input.
The input file is never changed.

Same person = same name (given + family name, else display name, word order
and commas ignored), else same company, e-mail or phone for cards without a name.
Copies become one card: every e-mail, phone, address, URL and category once;
single fields (birthday, company, title, photo) from the first copy that has
them; different notes kept together. Cards without copies stay unchanged.
"""

import re
import sys
import unicodedata
import uuid
from datetime import date
from pathlib import Path

VERSION = "1.0.0"

# One value per person: taken from the first copy that has it.
SINGLE = {"FN", "N", "BDAY", "ANNIVERSARY", "ORG", "TITLE", "ROLE", "PHOTO",
          "LOGO", "GENDER", "TZ", "GEO", "SORT-STRING", "KIND", "X-ABSHOWAS"}
# Never carried into a merged card; the importer creates its own.
DROP = {"BEGIN", "END", "VERSION", "UID", "REV", "PRODID"}
# Details used to spot two different people with the same name.
DETAILS = {"EMAIL", "TEL"}


def unescape(s):
    return (s.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",")
             .replace("\\;", ";").replace("\\\\", "\\"))


def norm(s):
    s = unicodedata.normalize("NFKC", unescape(s)).casefold()
    return " ".join(s.split())


def split_line(line):
    """Split 'group.NAME;params:value' at the first colon outside quotes."""
    quoted = False
    for i, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch == ":" and not quoted:
            return line[:i], line[i + 1:]
    return line, ""


def unfold(text):
    out = []
    for line in re.split(r"\r\n|\n|\r", text):
        if not line.strip():
            continue
        if out and line[:1] in (" ", "\t"):
            out[-1] += line[1:]
        elif (out and out[-1].endswith("=")
              and "QUOTED-PRINTABLE" in split_line(out[-1])[0].upper()):
            out[-1] = out[-1][:-1] + line          # vCard 2.1 soft line break
        else:
            out.append(line)
    return out


def fold(line):
    """Fold at 75 octets without splitting a character."""
    parts, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            parts.append(cur)
            cur, size = " ", 1
        cur += ch
        size += n
    parts.append(cur)
    return "\r\n".join(parts)


class Prop:
    def __init__(self, line):
        self.line = line
        head, self.value = split_line(line)
        namepart, _, self.params = head.partition(";")
        group, _, name = namepart.rpartition(".")
        self.group = group
        self.name = name.upper()


class Card:
    def __init__(self, raw):
        self.raw = raw
        self.props = [Prop(l) for l in unfold(raw)]
        self.version = next((p.value for p in self.props if p.name == "VERSION"), "3.0")

    def first(self, name):
        return next((p.value for p in self.props if p.name == name and p.value.strip()), "")

    def units(self):
        """Properties sharing a group (item1.EMAIL + item1.X-ABLabel) travel together."""
        groups, out = {}, []
        for p in self.props:
            if p.name in DROP:
                continue
            if p.group:
                if p.group not in groups:
                    groups[p.group] = []
                    out.append(groups[p.group])
                groups[p.group].append(p)
            else:
                out.append([p])
        return out

    def details(self):
        return {detail_key(p) for p in self.props if p.name in DETAILS and p.value.strip()}

    def display(self):
        fn = unescape(self.first("FN")).strip()
        if fn:
            return fn
        n = [unescape(c).strip() for c in re.split(r"(?<!\\);", self.first("N"))]
        name = " ".join(x for x in (n[1] if len(n) > 1 else "", n[0]) if x)
        return name or unescape(self.first("ORG")).split(";")[0] or self.first("EMAIL") or "(no name)"


def tokens(s):
    return sorted(re.sub(r"[^\w\s]", " ", norm(s)).split())


def person_key(card, index):
    n = re.split(r"(?<!\\);", card.first("N"))
    given_family = " ".join(x for x in (n[1] if len(n) > 1 else "", n[0]) if x.strip())
    words = tokens(given_family) or tokens(card.first("FN"))
    if words:
        return "name:" + " ".join(words)
    if card.first("ORG"):
        return "org:" + norm(card.first("ORG").split(";")[0])
    if card.first("EMAIL"):
        return "email:" + norm(card.first("EMAIL"))
    if card.first("TEL"):
        return "tel:" + detail_key(next(p for p in card.props if p.name == "TEL"))
    return "card:%d" % index


def detail_key(p):
    if p.name == "TEL":
        digits = re.sub(r"\D", "", p.value)
        return "tel:" + (digits[-10:] if len(digits) >= 10 else digits)
    if p.name == "ADR":
        return "adr:" + " ".join(norm(p.value.replace(";", " ")).split())
    return p.name + ":" + norm(p.value)


def merge(cards):
    # Notes: every different text once, in one NOTE.
    notes, seen = [], set()
    for c in cards:
        for p in c.props:
            if p.name == "NOTE" and p.value.strip() and norm(p.value) not in seen:
                seen.add(norm(p.value))
                notes.append(p.value)

    lines = ["BEGIN:VCARD", "VERSION:" + cards[0].version]
    done_single, done_detail, note_done, item = set(), set(), False, 0
    for c in cards:
        for unit in c.units():
            main = next((p for p in unit if not p.name.startswith("X-AB")), unit[0])
            if not main.value.strip():
                continue
            if main.name == "NOTE":
                if not note_done:
                    lines.append(split_line(main.line)[0] + ":" + "\\n\\n".join(notes))
                    note_done = True
                continue
            if main.name in SINGLE:
                if main.name in done_single:
                    continue
                done_single.add(main.name)
            else:
                key = detail_key(main)
                if key in done_detail:
                    continue
                done_detail.add(key)
            group = ""
            if main.group:
                item += 1
                group = "item%d" % item
            for p in unit:
                head = split_line(p.line)[0]
                head = head.split(".", 1)[1] if p.group else head
                lines.append((group + "." if group else "") + head + ":" + p.value)
    if "FN" not in done_single:                     # vCard 3.0 needs a display name
        lines.insert(2, "FN:" + cards[0].display().replace(",", "\\,").replace(";", "\\;"))
    lines.append("UID:" + str(uuid.uuid4()))
    lines.append("END:VCARD")
    return "\r\n".join(fold(l) for l in lines)


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 vcfmerge.py <export.vcf>")
    src = Path(sys.argv[1]).expanduser()
    data = src.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    raws = re.findall(r"(?ims)^BEGIN:VCARD[ \t]*$.*?^END:VCARD[ \t]*$", text)
    begins = len(re.findall(r"(?im)^BEGIN:VCARD", text))
    if not raws:
        sys.exit("No contacts found in %s" % src.name)

    cards = [Card(r) for r in raws]
    people = {}
    for i, c in enumerate(cards):
        people.setdefault(person_key(c, i), []).append(c)

    out, merged, check = [], [], []
    for group in people.values():
        if len(group) == 1:
            out.append("\r\n".join(group[0].raw.splitlines()))
            continue
        out.append(merge(group))
        name = group[0].display()
        merged.append((name, len(group)))
        sets = [c.details() for c in group]
        for i, s in enumerate(sets):
            others = set().union(*(t for j, t in enumerate(sets) if j != i))
            if s and others and not (s & others):
                check.append((name, len(group)))
                break

    dst = src.with_name(src.stem + "-merged.vcf")
    dst.write_text("\r\n".join(out) + "\r\n", encoding="utf-8", newline="")

    report = [
        "vcfmerge %s - %s - %s" % (VERSION, src.name, date.today().isoformat()),
        "",
        "Contacts in the export:  %d" % len(cards),
        "People after merging:    %d" % len(people),
        "Copies removed:          %d" % (len(cards) - len(people)),
        "People that had copies:  %d" % len(merged),
    ]
    if begins != len(cards):
        report.append("WARNING: %d contacts started but only %d were complete; "
                      "the incomplete ones are not in the merged file." % (begins, len(cards)))
    report += ["", "Look at these: same name, but the copies share no e-mail or phone",
               "(could be two different people; they were merged anyway):"]
    report += ["  %s (%d copies)" % c for c in sorted(check)] or ["  none"]
    report += ["", "All people that had copies:"]
    report += ["  %s (%d copies)" % m for m in sorted(merged, key=lambda m: m[0].casefold())] or ["  none"]

    rep = src.with_name(src.stem + "-merge-report.txt")
    rep.write_text("\n".join(report) + "\n", encoding="utf-8")

    print("\n".join(report[:7] if begins == len(cards) else report[:8]))
    print("Look at these: %d" % len(check))
    print("\nWritten: %s\n         %s" % (dst, rep))


if __name__ == "__main__":
    main()
