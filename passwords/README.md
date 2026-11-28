# Passwords into Bitwarden

`merge-passwords.py` combines password exports (Edge or Chrome, and Apple Passwords) into one file to import into Bitwarden, e.g. into a Vaultwarden on your NAS.

Author: Egbert H. Schroeer · License: MIT · version 1.0

## Use it

1. On the Mac, export the passwords as CSV: Edge or Chrome (in its password settings: **Export passwords**) and the Passwords app (**File → Export All Passwords**).
2. Run it, with the exports in one folder:

```
python3 merge-passwords.py edge.csv apple.csv
```

3. It writes `bitwarden-import.csv` and `merge-report.txt` next to the first file. Nothing leaves the Mac; the report holds no passwords.
4. Import `bitwarden-import.csv` into Bitwarden (**Tools → Import data**, format **Bitwarden (csv)**).
5. **Delete all CSV files** afterwards, also from the Trash: they hold every password in plain text.

## What it does

- **The same in both** (site, user name and password): kept once; notes are joined.
- **Same site and user name, different passwords:** both are kept and named `(check)`. Keep the one that works, delete the other.
- **Verification codes:** the report lists the logins that had a code in Apple Passwords. Set those up in your authenticator app (e.g. Synology Secure SignIn); they don't go into the vault.
- Entries without a web address are compared by name.
