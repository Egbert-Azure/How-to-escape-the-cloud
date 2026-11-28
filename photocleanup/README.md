# Photo and video scripts for Synology Photos

Python scripts that run on a Synology NAS from DSM's Task Scheduler. They tidy up a photo library after leaving a cloud: camera imports and phone backups sorted into your folders, duplicates out, scans dated right, photos and videos split cleanly, albums kept in step with their folders, and a check at the end that says when the library is ready.

No Docker, no SSH, no extra packages: only Python's standard library, built into DSM 7. The catalog alone uses a small web server container to show its pages (`docker-compose.yml`).

Author: Egbert H. Schroeer · License: MIT · Tested on a DS218+ with DSM 7.

## Copy the whole folder

The scripts need each other (for example, dedupe uses crosscheck, phoneswap and handover), and they share one settings file. Copy all of them into one folder that only administrators can change, e.g. `Scripts/photocleanup` in your home folder. They run as root, so don't use a folder other users can write to. Copy `photocleanup.conf.example` there as `photocleanup.conf` and change what you need.

## How every script works

- **Read-only first.** Every script that changes something starts with a read-only `scan` (or `dates`, `--check`) that writes a report (`report.html`, with previews) into `PhotoCleanup/` in the user's home folder. Open it from a computer, e.g. through the `home` share.
- **Then a test run:** `apply --test` changes one item of each kind. Check it in Synology Photos.
- **Then everything:** `apply`.
- **Undo:** `undo` reverses the last run, step by step, from its undo journal. Run it again for the run before.
- **Nothing is deleted.** "Removed" means moved to a holding folder (`PhotoCleanup/holding/<run>/`, or `PhotoCleanup/<Script>/holding/<run>/`), outside Photos. You delete it yourself once you're happy; `sanitycheck.py` tells you which holding folders can go.
- **Albums:** a photo in one of your albums is never removed without its album place going to the copy that stays. The scripts ask Synology Photos through DSM's `synowebapi`, which needs root; no password is stored or needed. Files are read and moved with the user's own rights, not root's.

One task per script: **Control Panel → Task Scheduler → Create → Scheduled Task → User-defined script**, user **root**, **Enabled** unticked (the task runs only when you click **Run**). Run command, on one line:

```
/usr/bin/python3 /volume1/homes/<admin>/Scripts/photocleanup/photocleanup.py scan --user alice
```

For each step, edit the task, change the end of the command (`scan` → `apply --test` → `apply`), and click **Run**. Set a folder for the output in Task Scheduler → Settings → Save output results, so you can read the log.

## The scripts

| Script | What it does | Changes files? |
|---|---|---|
| `photocleanup.py` | Camera imports and phone backups into your folders; scan dates fixed (below) | yes: scan, apply, undo |
| `dedupe.py` | Copies inside your event folders: one stays and takes over the album places of the others | yes: scan, apply, undo |
| `mediacheck.py` | Overview: photos in Videos, videos in Photos, finished films and trailers, per event | no (`PhotoCleanup/media.html`) |
| `mediasort.py` | The clean split: photos only in Photos, videos only in Videos, same event names on both sides; trailer copies into Photos | yes: scan, apply, undo |
| `videotidy.py` | Raw clips renamed to their recording date and time (`20130807_124818.mp4`); identical copies to holding | yes: scan, apply, undo |
| `findvideos.py` | Search of the whole NAS for videos: by your words, finished films, export folders | no |
| `albumcheck.py` | Albums against their folders: photos missing, photos from elsewhere, names | no |
| `albumtool.py` | Album names date first, albums kept in step with their folders (`update`, daily), collections over several folders | albums only: scan, rename, sync, collect, update, undo |
| `sharedcheck.py` | A Shared Space folder and its twin in your Photos become one; your albums follow | yes: scan, apply, undo |
| `orient.py` | Sideways photos (cameras without a tilt sensor) turned upright in the file itself; you click them on a page | yes: scan, apply, undo |
| `sanitycheck.py` | The check at the end: what is there twice, out of place, left over; which holding folders can go; "Ready" | no |
| `sanityfix.py` | Does what you decided about the sanity check's findings (`sanity-decisions-<user>.txt`) | yes: scan, apply, undo |
| `catalog.py` | A local catalog of the NAS as web pages: events with thumbnails, your own Markdown pages, every script's last run | no (writes only its catalog folder) |

For two people who both keep photos on the NAS (e.g. bob, and alice whose camera photos ended up in bob's folders):

| Script | What it does | Changes files? |
|---|---|---|
| `crosscheck.py` | Which of one user's camera photos are also in the other user's folders, found by the picture itself | no |
| `handover.py` | Hands one camera's photos over from one user's folders to the other's, keeping them in the albums | yes: scan, apply, undo |
| `joinfolders.py` | One user's folders of a trip into the other user's folder of that trip, nothing twice | yes: scan, apply, undo |
| `albumpairs.py` | One album per event that is in both users' Photos, shared, holding both sides | albums only: scan, apply, undo |
| `phoneswap.py` | Album photos that are a copy of a phone backup photo: the phone original goes into the album | yes: scan, apply, undo |

Each script's header (open the `.py` file) explains it in full: every command, every setting, and what happens in which order.

The two-user scripts run with the second user's settings file, e.g. `photocleanup-alice.conf` next to the scripts (`--config photocleanup-alice.conf --user alice`). The sections they need are at the end of `photocleanup.conf.example`.

## photocleanup.py

It does two jobs:

1. **Tidy up** a folder of camera imports (for example OneDrive's "Camera imports", or an old OneDrive camera roll downloaded as a zip) and the phone backups made by the Synology Photos app (`MobileBackup`). Duplicates of photos you already keep in your folders are removed. Everything else from the camera imports is sorted into your folders by date, and videos go into your Videos folder under the same event names.
2. **Fix the dates of scans.** A scanned 1994 print usually carries the day it was scanned, say 2017. The script gives such photos the date of the folder they're in ("1994-08 Lake Garda" gives 1 August 1994), so Synology Photos shows them in the right year.

**Camera imports** (`sort_folders`):

- **Already in your folders:** removed from the import folder. That covers identical files, and the same photo from the same camera and moment when your copy has at least as many pixels.
- **Better copy:** if the import copy is clearly better (at least 5% more pixels, same shape, same format), it replaces the copy in your folder, under the same name and in the same place, so albums keep showing it.
- **Copy names** like `IMG_20160811_184925 2.jpg`, ` (2)` or OneDrive's `-PCNAME-3` count as copies.
- **Other versions of the same moment** (an edit made on the phone, a re-saved copy): your folder's version stays; with `same_moment = holding` the other goes to `holding/<run>/versions/`, with `review` it is listed.
- **Not in your folders yet:** the photo goes into your folder whose photos cover its date; or, taken during a trip, into a new folder like "2018-01-29 Toronto" (place from GPS, looked up on OpenStreetMap); or, taken around home, into one folder per month, like "2018-03 Springfield"; or, for a scan named like "Lake Garda 1994 10.jpg", into your folder with that title.
- **Videos** (`videos_split = yes`) go into `Videos/<event>/RAW/<day>/`, named by their recording date and time when the name or the clip says it.
- **Unclear** cases (bursts, an original whose edit is in your folder, photos in an album) stay where they are and are listed for you.
- **Leftovers** (`Thumbs.db`, sidecar and cache files, empty files) are removed. When nothing is left, the import folder itself goes.

**Phone backups** (`backup_folders`): only clear duplicates of photos already in your folders are removed. Nothing else is touched.

**An old phone's backup** (`phone_folders`): sorted out once like a camera import, camera photos and collages only; screenshots, downloads and app folders go to the holding folder.

**Scan dates** (`dates`, then `fixdates`): photos dated more than a year after the date in their folder's name get that date. "YYYY-MM-DD …" gives that day; "YYYY-MM …" and "YYYY …" give the earliest date of photos in that folder already dated in that month or year, else the 1st or `year_only_date`. Ranges ("2015-2023 …") are left alone. The time of day is kept. Exceptions per folder in `[dates]`. The image itself is never re-saved: only the date is written, and every file is read back afterwards.

| Command ending | What it does |
|---|---|
| `scan --user alice` | read-only; `report.html` and `plan.csv` |
| `apply --user alice --test` | one change of each kind |
| `apply --user alice` | all changes from the last scan |
| `undo --user alice` | reverses the last run |
| `discard --user alice` | files named like `discard` out of Photos (not in albums, not in `keep_as_is`) |
| `putback --user alice` | phone-backup files in the holding folder that aren't clearly in your folders go back |
| `dates --user alice` | read-only; `dates.html` and `dates.csv` |
| `fixdates --user alice --test` / `fixdates --user alice` | the date fix, one photo of each kind / all |

Do the date fix **after** the tidy-up: changing dates first would stop duplicates from matching. The first scan reads every photo and takes a few minutes per 10,000 files; later scans only read new or changed files.

## The catalog

`catalog.py` writes web pages into `Catalog` in your home folder: **Events** (every event with its Photos folder, album, video footage, film and Premiere project, with thumbnails), **Cookbook** (your own Markdown pages from `Cookbook` in your home folder) and **Scripts** (each script's version, last run and latest report). Run it daily from Task Scheduler. To open the pages in a browser, serve the folder read-only with the small nginx container in `docker-compose.yml`: in **Container Manager → Project → Create**, point it at a folder holding the file, fill in your values (the comments in the file say how), and build. Then open `http://<your NAS>:8095`.

## Privacy

- With `place_names = yes`, the rounded coordinates (about 1 km) of photos going into new trip folders are sent to OpenStreetMap's Nominatim service, at most one request per second, each place cached. `place_names = no` keeps everything on the NAS.
- Nothing else leaves the NAS.

## Good to know

- **Cloud Sync:** if Cloud Sync copies your photos to another cloud, changed files (a date fix) are synced again; moves and renames are passed on.
- **Hyper Backup** backs up the changed files again.
- **The Synology Photos app on the phone** may notice that backed-up photos were removed on the NAS and offer to delete them on the phone too. Choose ignore to keep them there.
- **Synology Photos may take a few minutes** to show changed dates and moved photos.

## Limitations

- Synology Photos' internal API (`synowebapi`) is undocumented. A DSM or Synology Photos update can change it. If a script can't check the albums, `apply` refuses to run.
- The scripts can't see what a photo shows. Photos of old prints taken during a trip look like trip photos. Look at the report before you apply.
- Bursts are told apart only by sub-seconds, file name or the camera's preview inside. Otherwise they're listed for you.
- Date fixes work for JPEG and TIFF. PNG, HEIC and videos are listed, not changed.

## License

MIT, see `LICENSE` at the top of the repository.
