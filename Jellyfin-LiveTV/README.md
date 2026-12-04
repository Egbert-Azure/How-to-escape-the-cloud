# German live TV in Jellyfin

German channels, live, in Jellyfin's **Live TV**, with a program guide, and you can record from the guide. The streams are the broadcasters' own free ones; no subscription, no tuner hardware. There are two channel lists:

- [`deutsch.m3u`](deutsch.m3u): eight channels that play outside Germany without a VPN (tested from the US, November 2026).
- [`deutsch-vpn.m3u`](deutsch-vpn.m3u): 19 channels, with ZDF, Das Erste, 3sat, arte and the regional programs, in their Germany versions. They need a German internet address. The Container Manager project [`germany-tv/`](../germany-tv/) gets one through a VPN, for its own containers only; the rest of the NAS stays on your own connection.

For channels in neither list, record with YouTV, see [`tv/`](../tv/).

Author: Egbert H. Schroeer · License: MIT · deutsch.m3u 1.3 · deutsch-vpn.m3u 4.0.1

## Without a VPN: deutsch.m3u

1. **File Station:** create `video/LiveTV` and put [`deutsch.m3u`](deutsch.m3u) there. Any folder Jellyfin can read will do.
2. **Jellyfin → profile icon → Dashboard → Live TV → Tuner Devices → +**: type **M3U Tuner**, file `/volume1/video/LiveTV/deutsch.m3u` → Save. "Tuner" only means the channel source; there is no device. Jellyfin in a container: the path inside the container.
3. **TV Guide Data Providers → + → XMLTV**: `https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz`, tick **Enable for all tuner devices** → Save.
4. **Dashboard → Live TV → Refresh Guide Data.**
5. **Dashboard → Users →** each user → **Allow Live TV access**.
6. **Watch:** home page → **Live TV** → Channels or Guide. Works in the Jellyfin apps on TVs too.
7. **Record:** in the **Guide**, click the program → **Record**.

### The channels

| # | Channel | Guide id | Link from |
|---|---|---|---|
| 1 | tagesschau24 | `tagesschau24.de` | Free-TV, iptv-org |
| 2 | WELT | `WELT.de` | kodinerds-iptv |
| 3 | DW English | none (not in DE1) | kodinerds-iptv, DW's own server |
| 4 | WDR | `WDR.de` | iptv-org, worldwide feed |
| 5 | NDR International | `NDR.de` | Free-TV, iptv-org |
| 6 | hr-fernsehen | `HR.de` | iptv-org |
| 7 | BR Fernsehen | `BR.de` | iptv-org |
| 8 | ARD-alpha | `ARD.alpha.de` | iptv-org |

A program the broadcaster has no rights for abroad can show a notice instead of the show. Sport does come through: a biathlon race recorded from the guide in November 2026 played in full.

### Not in the list, and why

- **ZDF, ZDFneo, ZDFinfo, 3sat, phoenix, KiKA, arte, MDR, RBB, SWR, SR:** only in Germany (arte: Germany and France). They are in `deutsch-vpn.m3u`.
- **Das Erste:** plays without sound. Its sound is a separate stream, and Jellyfin can't join picture and sound from two streams. Through Threadfin, in `deutsch-vpn.m3u`, it plays with sound.
- **Euronews:** a YouTube stream; Jellyfin can't play it.
- **DW in German:** no 24/7 German channel since January 2024.
- **Sport on ZDF or Das Erste:** those channels aren't in the list. Use `deutsch-vpn.m3u`, record with YouTV (you can watch while it records), or watch Eurovision Sport (free, English).
- **Never a VPN for the whole NAS** (DSM → Network → VPN profiles): all its traffic would go through Germany, mail and Tailscale included. germany-tv puts only its own containers behind the VPN.

## With germany-tv: deutsch-vpn.m3u

Jellyfin doesn't fetch these streams itself. Threadfin, in the germany-tv project, fetches them through the VPN and passes them on. Jellyfin gets one tuner and one guide from Threadfin, for all 19 channels.

1. **Set up [`germany-tv/`](../germany-tv/)**: Container Manager project, ExpressVPN or NordVPN; its file says how. Keep it running: all live TV goes through it.
2. **File Station:** put [`deutsch-vpn.m3u`](deutsch-vpn.m3u) into `video/LiveTV`. In Threadfin this folder is `/livetv`.
3. **Threadfin**, `http://<your NAS>:34400/web`, in this order (the guide first, so Threadfin maps the channels by itself):
   - **Settings:** EPG Source `XEPG` · Number of Tuners `3` · FFmpeg Options `-hide_banner -loglevel error -i [URL] -c copy -f mpegts pipe:1` · HTTP Threadfin Domain: your NAS's address → **Save**.
   - **XMLTV → New:** name `DE1`, file `https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz` → **Save**. The guide is large; loading takes a minute or two.
   - **Playlist → New → M3U:** name `deutsch-vpn`, file `/livetv/deutsch-vpn.m3u`, Buffer `FFmpeg`, Tuner / Streams `3` → **Save** → **Update**.
   - **Mapping:** 19 channels, each active with `DE1`. A channel that isn't active: click it → **Active** on → **XMLTV File** `DE1` → **XMLTV Channel** its id → **Done** → **Save**.
4. **Jellyfin → Dashboard → Live TV:**
   - **Tuner Devices → + → M3U Tuner:** `http://<your NAS>:34400/m3u/threadfin.m3u`, simultaneous stream limit `3` → **Save**.
   - **TV Guide Data Providers → + → XMLTV:** `http://<your NAS>:34400/xmltv/threadfin.xml` → **Save**.
   - Coming from `deutsch.m3u`: delete its tuner and the DE1 guide, so one tuner and one guide are left.
   - **Refresh Guide Data.**
5. **Check:** ZDF plays. Threadfin → **Log** shows `Buffer:true [ffmpeg]`. While a channel plays, **Dashboard → Activity** does not say *Transcoding*.

### The channels

| # | Channel | Guide id |
|---|---|---|
| 1 | tagesschau24 | `tagesschau24.de` |
| 2 | WELT | `WELT.de` |
| 3 | WDR (Lokalzeit Münsterland) | `WDR.de` |
| 5 | NDR Niedersachsen | `NDR.de` |
| 6 | hr-fernsehen | `HR.de` |
| 7 | BR Fernsehen | `BR.de` |
| 8 | ARD-alpha | `ARD.alpha.de` |
| 9 | one | `ONE.de` |
| 11 | Das Erste | `Das.Erste.de` |
| 12 | ZDF | `ZDF.de` |
| 13 | 3sat | `3sat.de` |
| 14 | ZDFneo | `ZDFneo.de` |
| 15 | ZDFinfo | `ZDFinfo.de` |
| 16 | phoenix | `PHOENIX.de` |
| 17 | KiKA | `KIKA.de` |
| 18 | arte | `ARTE.de` |
| 19 | MDR Sachsen | `MDR.de` |
| 20 | rbb Berlin | `RBB.de` |
| 22 | SR Fernsehen | `SWR/SR.de` |

All links from kodinerds-iptv, the Germany versions. WDR, NDR, BR, MDR and rbb come in regional versions; kodinerds has the other regions, so pick yours.

### Why these settings

| Setting | Why |
|---|---|
| Buffer `FFmpeg` on the playlist | Without a buffer Threadfin only passes the link on, and Jellyfin fetches the stream with your own address, outside Germany. Threadfin sets the buffer per playlist; Settings has no buffer choice. |
| FFmpeg Options `-c copy` | Takes the best picture and sound once and passes them on unchanged. Threadfin's newer default fetches every picture quality of a channel at once and re-encodes the sound. |
| HTTP Threadfin Domain | Threadfin writes this address into the channel links for Jellyfin. Without it, it uses the address of whoever asked last. |
| EPG Source `XEPG` | Threadfin's default `PMS` has no guide and no channel list of its own. |
| Guide before playlist | Threadfin maps a new channel to the guide by itself, and switches it on, when its tvg-id matches a guide that is already loaded. |
| One tuner, one guide from Threadfin | Threadfin's channel list and guide use its own ids, so Jellyfin needs Threadfin's guide, not DE1. Threadfin takes the programs from DE1. |
| 3 tuners | e.g. two TVs and one recording at the same time |

### Good to know

- **Every tvg-id only once.** Threadfin matches channels by tvg-id; two channels with the same id become one. DE1 has one guide for WDR and one for SWR and SR together, so the list has one WDR, and SR without SWR.
- **Channel numbers stay** once Threadfin has seen a channel. Add new channels at free numbers (4, 10, 21) instead of renumbering.
- **A channel stops playing:** its link has changed. Put the new link from kodinerds-iptv into `deutsch-vpn.m3u`, upload it over the old one → Threadfin → **Playlist →** `deutsch-vpn` → **Update** → **Package Center → Jellyfin → Stop → Run** → **Refresh Guide Data**. Without the restart, Jellyfin keeps asking for the old address; Threadfin's log then shows `EC: 1203`.
- **Stutter when a channel starts:** the buffers fill up first; after a few seconds it runs smoothly. To avoid it: Threadfin → Settings → **Buffer Size** `4 MB`. The channel then starts a few seconds later.
- **Das Erste:** its sound comes as a separate stream. FFmpeg in Threadfin joins picture and sound, which Jellyfin alone can't, so it plays with sound here.
- **Series recordings:** ARD and ZDF take turns with many sports events, so record on all channels and add a few minutes after the end. The guide's times are estimates, and Jellyfin stops when the guide says.
- **germany-tv stopped or the VPN down:** no channel plays and recordings fail; films, series and the Mediathek libraries are not affected. Fallback: Jellyfin's tuner back to `deutsch.m3u` with the DE1 guide (the 8 channels above).

## Where the links come from

- **Free-TV/IPTV**, list *germany* ([github.com/Free-TV/IPTV](https://github.com/Free-TV/IPTV)): only free, official channels. Ⓖ = blocked outside the country.
- **iptv-org**, `streams/de.m3u` ([github.com/iptv-org/iptv](https://github.com/iptv-org/iptv)): a large list. Tags *[Geo-blocked]* and *[Not 24/7]*.
- **kodinerds-iptv** ([github.com/jnk22/kodinerds-iptv](https://github.com/jnk22/kodinerds-iptv)) and **josxha/german-tv-m3u**: made for viewers in Germany, no blocking marks. Their ARD/ZDF links are the Germany-only ones; `deutsch-vpn.m3u` takes its links from kodinerds.
- **Guide ids:** epgshare01 DE1, [epg_ripper_DE1.txt](https://epgshare01.online/epgshare01/epg_ripper_DE1.txt). Double entries in it don't matter.

The lists don't always agree. What counts is a test from your own network. Quick test: VLC on a computer at home → **Open Network** → the link. For `deutsch.m3u`, turn off any VPN on that computer first, or the test says nothing about the NAS. For `deutsch-vpn.m3u`, test with a VPN to Germany on.

## Add or change a channel

Each channel is two lines in the list:

```
#EXTINF:-1 tvg-id="<guide id>" tvg-chno="<number>" group-title="Deutsch",<name>
<stream link>
```

- **`deutsch.m3u`, a channel stops playing:** its link has changed. Look for the channel in the lists above, put the new link into `deutsch.m3u`, copy it over the old one → **Dashboard → Live TV → Refresh Guide Data**.
- **`deutsch-vpn.m3u`:** see *Good to know* above.
- **Old names or double channels after a change:** delete the tuner, add it again with the same path → **Refresh Guide Data**.
- **No guide for a channel:** its `tvg-id` must be written exactly as in the DE1 list.
- **Check a channel:** while it plays, **Dashboard → Activity** should not say *Transcoding*.
