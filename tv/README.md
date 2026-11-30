# TV recordings on the NAS

Recordings from YouTV land in the shared folder `video/YouTV`. FileBot sorts episodes into `video/Media/TV Shows` and names films `Title (Year)`. A daily check emails you what FileBot couldn't name, and a cleanup removes series folders left empty after you deleted the watched episodes. Plex or Jellyfin show `Media/TV Shows` (shows) and `YouTV` (movies).

Live German TV in Jellyfin, with a channel list and program guide: [`Jellyfin-LiveTV/`](../Jellyfin-LiveTV/).

Author: Egbert H. Schroeer · License: MIT · tvshows-empty.sh 1.0.1

## Install FileBot

FileBot runs as a Docker container, installed as in Marius Hosting's FileBot guide ([mariushosting.com](https://mariushosting.com)), with the automation of the image's own documentation (jlesage/filebot).

1. **File Station:** create the folder `docker/filebot`. Put your FileBot license file (`.psm`) there; FileBot installs it at the start.
2. **Control Panel → Task Scheduler → Create → Scheduled Task → User-defined script**, task `Install FileBot`, user **root**, **Enabled** unticked. Run command, with your values in place of the angle brackets:

```
docker pull jlesage/filebot; docker rm -f -v filebot; docker run -d --name=filebot --restart always -p 5888:5800 -e USER_ID=<user id> -e GROUP_ID=<group id> -e TZ=<time zone> -e AMC_ACTION=move -e AMC_MATCH_MODE=strict -e AMC_LANG=<language> -e AMC_INPUT_STABLE_TIME=600 -e "AMC_MOVIE_FORMAT=/watch/{ny}" -e AMC_CUSTOM_OPTIONS="--def seriesDB=TheTVDB --def clean=n" -v /volume1/docker/filebot:/config:rw -v /volume1/video/YouTV:/watch:rw -v /volume1/video/Media:/output:rw jlesage/filebot
```

3. **Run**. To update FileBot later: **Run** again.
4. Open `http://<your NAS>:5888`: the FileBot page.

| Setting | Why |
|---|---|
| `<user id>` | your DSM user. Find it with a one-off task (user root, Settings: save output results), command `id <your user>`: the uid |
| `<group id>` | a group with Read/Write on `YouTV` and `Media` (e.g. a group `video`); the rights come through the group |
| `<time zone>` | e.g. `America/New_York` |
| `<language>` | the language of the titles, e.g. `English` |
| `docker rm -f -v` | removes the old container and its unnamed volumes; the mapped folders are never touched |
| `AMC_ACTION=move` | the image's default is `test` |
| `AMC_MATCH_MODE=strict` | files FileBot can't match accurately stay in `YouTV` |
| `AMC_INPUT_STABLE_TIME=600` | waits 10 minutes after a file stops changing, so no download in progress is touched |
| `AMC_MOVIE_FORMAT=/watch/{ny}` | films stay in `YouTV` as `Title (Year).mp4`; without it they go to `Media/Movies` |
| `--def seriesDB=TheTVDB` | episodes from TheTVDB, films from TheMovieDB |
| `--def clean=n` | the container passes `clean=y`, which empties the hidden `@eaDir` folders in `YouTV` |
| `--restart always` | starts again after a reboot |

Every move is a line `[MOVE] from […] to […]` in **Container Manager → Container → filebot → Log**, and in `docker/filebot/log/amc.log`. A wrong match: rename the file back to the name in the `from` part and put it back into `YouTV`; FileBot doesn't take it again (it's on its exclude list). Name it by hand in the FileBot page instead.

## YouTV Check

What FileBot leaves in `YouTV` under its download name, you name by hand in the FileBot page. This task tells you when there is something.

**Create → Scheduled Task → User-defined script**, task `YouTV Check`, your own DSM user, daily e.g. 09:00. Tick **Send run details by email** and **Send run details only when the script terminates abnormally**. Run command:

```
find /volume1/video/YouTV -maxdepth 1 -type f \( -iname '*.mp4' -o -iname '*.mkv' \) ! -name '*([0-9][0-9][0-9][0-9]).*' -mmin +120 | grep . && exit 1 || exit 0
```

It lists recordings that have been there for more than 2 hours and don't end in `(Year)`. If there are any, the task "fails" on purpose, so DSM emails you the list. Otherwise it stays quiet.

## TV Shows Cleanup

After you delete watched episodes, their series and season folders stay behind. `tvshows-empty.sh` finds the ones without any video file.

1. Copy `tvshows-empty.sh` into e.g. `Scripts/tv` in your home folder.
2. **Create → Scheduled Task → User-defined script**, task `TV Shows Cleanup`, your own DSM user, **Enabled** unticked. Run command:

```
/bin/sh /volume1/homes/<admin>/Scripts/tv/tvshows-empty.sh list
```

3. **Run**. `tvshows-empty.txt` next to the script lists every folder without a video, with the other files still in it (subtitles, `.DS_Store`). Nothing is changed.
4. To remove them: end the command with `delete` instead of `list`, **Run**, then set it back to `list`. `delete` checks each folder again and removes only folders that still hold no video. A folder it can't read completely is left alone; Synology's hidden `@eaDir` doesn't count as content.

Another folder: `TVSHOWS_ROOT=/volume1/video/Series /bin/sh …/tvshows-empty.sh list`.
