# Duplicate contacts

Imports from several places (an Outlook account, a phone, an old address book) bring every copy of a person along. `vcfmerge.py` merges the copies in a vCard export into one card per person, before you import it into Synology Contacts.

Author: Egbert H. Schroeer · License: MIT · vcfmerge.py 1.0.0

## Use it

On a Mac or PC with Python 3:

```
python3 vcfmerge.py export.vcf
```

It writes `export-merged.vcf` and `export-merge-report.txt` next to the export. The export itself is never changed.

- **Same person:** the same name (given and family name, else the display name; word order and commas don't matter). Cards without a name: the same company, e-mail or phone.
- **One card:** every e-mail, phone, address, URL and category once; birthday, company, title and photo from the first copy that has them; different notes kept together. Cards without copies stay as they are.
- **The report** lists everyone who had copies, and first those whose copies share no e-mail or phone: they could be two different people with the same name. Look at those after the import.

Import `export-merged.vcf` into Synology Contacts (its import takes a vCard file), check a few people, then delete the export files: they hold everyone's details.
