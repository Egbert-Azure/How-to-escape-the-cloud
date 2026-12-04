# How to escape the cloud

The scripts and Task Scheduler tasks from the book *Unshittification – how to escape the cloud* by Egbert H. Schroeer: a private cloud on a Synology NAS with DSM 7, for mail, photos, contacts, passwords and TV. One folder per step of the book, plus the Container Manager projects from *Twist and Tweaks*.

| Book | Folder | What it does |
|---|---|---|
| Step 4 | [`tailscale/`](tailscale/) | Keeps Tailscale on the NAS working: boot-up task, watchdog, weekly update with the certificate |
| Step 6 | [`mail/`](mail/) | Finds the old mail addresses still set anywhere on the NAS |
| Step 7 | [`photocleanup/`](photocleanup/) | Tidies a photo library after leaving a cloud: imports, duplicates, scan dates, photos and videos, albums, a final check |
| Step 7 | [`onthisday/`](onthisday/) | A daily "On this day" email for Synology Photos, and a "What's new" email for the albums |
| Step 8 | [`contacts/`](contacts/) | Merges duplicate contacts in a vCard export before the import |
| Step 9 | [`passwords/`](passwords/) | Combines password exports into one Bitwarden import file |
| Step 10 | [`tv/`](tv/) | FileBot for TV recordings, a daily check, and a cleanup of empty series folders |
| Step 10 | [`Jellyfin-LiveTV/`](Jellyfin-LiveTV/) | German live TV in Jellyfin: the channel lists and how to set them up |
| Twist and Tweaks | [`germany-tv/`](germany-tv/) | German TV through a VPN for one Container Manager project only: Threadfin for live TV, MeTube for Mediathek downloads; ExpressVPN or NordVPN |
| Twist and Tweaks | [`homepage/`](homepage/) | A start page with a tile for every app on the NAS |
| | [`cwa/`](cwa/) | Calibre-Web Automated: the ebook library in the browser |

Each folder's README says what the scripts do, which tasks to create, and the full commands. The container folders explain themselves in their `docker-compose.yml`.

## Use them

1. **Download:** Code → Download ZIP, or clone the repository.
2. **Copy one folder to the NAS**, into a folder only administrators can change, e.g. `Scripts/<folder>` in your home folder. Most scripts run as root, so no folder other users can write to.
3. **Settings:** copy `….conf.example` to `….conf` next to the scripts and fill it in. Settings belong there, not in the scripts.
4. **Create the task** as the folder's README says (**Control Panel → Task Scheduler**), with the full command on one line.
5. **Start read-only:** every script that changes something has a read-only scan, a dry run or a list first, then a test run, then the real run, and an undo.
6. **Containers:** first create every folder the `docker-compose.yml` names (File Station → `docker`); Container Manager only starts a project when they exist. Then **Container Manager → Project → Create**, paste the file, and replace the values in angle brackets.

Read a script before you run it as root. Python scripts use only the standard library built into DSM 7; the shell scripts only what DSM brings.

## Change them

MIT license: use them, change them, pass them on. If you change a script, raise its version line, so you always know which one runs.

Tested on a Synology DS218+ with DSM 7. Synology Photos' internal API, which several scripts use, is undocumented; a DSM or Synology Photos update can change it.

## Credits

- [Marius Hosting](https://mariushosting.com): guides for nearly everything you can run on a Synology NAS. The FileBot setup in `tv/` and Threadfin in `germany-tv/` follow his.
- [Gluetun](https://github.com/qdm12/gluetun): the VPN container in `germany-tv/`.
- Tailscale's guide for Synology: [tailscale.com/kb/1131/synology](https://tailscale.com/kb/1131/synology).

## License

MIT, see [`LICENSE`](LICENSE). © 2026 Egbert H. Schroeer
