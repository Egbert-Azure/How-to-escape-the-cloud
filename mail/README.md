# Old addresses on the NAS

After moving your mail, old addresses hide in many places on the NAS: Task Scheduler's emails, DSM notifications, package settings, scripts, Docker settings. `mailcheck.py` finds them.

Read-only. It reads DSM and package settings, the Scripts folder and `/volume1/docker`. It never reads mail, photos, contacts, calendars or logs, and it prints no passwords or tokens (secrets are blanked out in the report).

Author: Egbert H. Schroeer · License: MIT · mailcheck.py 1.0.2

## Run it

1. Copy `mailcheck.py` into a folder only administrators can change, e.g. `Scripts/mailcheck` in your home folder. It reads the Scripts folder that folder sits in.
2. **Control Panel → Task Scheduler → Create → Scheduled Task → User-defined script**, user **root**, **Enabled** unticked. Run command:

```
/usr/bin/python3 /volume1/homes/<admin>/Scripts/mailcheck/mailcheck.py --find olduser
```

3. **Run**. The report is `mailcheck-report.txt` next to the script. Then delete the task, or keep it for the next check.

It looks for `outlook.com`, `hotmail.com` and `gmail.com`. `--find WORD` adds a word, as often as you need: e.g. the user names of your old addresses, so it also finds them at other providers.

## The report

- **Task Scheduler:** every task with an email address, whether it emails, and where to.
- **Databases:** package settings kept in SQLite files, with the table and column.
- **Settings files:** file and line, with a little context.
- **Skipped:** very large files and what couldn't be read.

Fix each place in DSM or in the package's own settings, then run it again until it's clean. To look somewhere else, set the folders yourself: `MAILCHECK_ROOTS=/path/one:/path/two` in front of the command.
