# German live TV in Jellyfin

Eight German channels, live, in Jellyfin's **Live TV**, with a program guide, and you can record from the guide. The streams are the broadcasters' own free ones; no subscription, no tuner hardware. All eight play outside Germany (tested from the US, November 2026). For channels not in the list, record with YouTV, see [`tv/`](../tv/).

Author: Egbert H. Schroeer · License: MIT · deutsch.m3u 1.3

## Set it up

1. **File Station:** create `video/LiveTV` and put [`deutsch.m3u`](deutsch.m3u) there. Any folder Jellyfin can read will do.
2. **Jellyfin → profile icon → Dashboard → Live TV → Tuner Devices → +**: type **M3U Tuner**, file `/volume1/video/LiveTV/deutsch.m3u` → Save. "Tuner" only means the channel source; there is no device. Jellyfin in a container: the path inside the container.
3. **TV Guide Data Providers → + → XMLTV**: `https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz`, tick **Enable for all tuner devices** → Save.
4. **Dashboard → Live TV → Refresh Guide Data.**
5. **Dashboard → Users →** each user → **Allow Live TV access**.
6. **Watch:** home page → **Live TV** → Channels or Guide. Works in the Jellyfin apps on TVs too.
7. **Record:** in the **Guide**, click the program → **Record**.

## The channels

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

## Not in the list, and why

- **ZDF, ZDFneo, ZDFinfo, 3sat, phoenix, KiKA, arte, MDR, RBB, SWR, SR:** only in Germany (arte: Germany and France).
- **Das Erste:** plays without sound. Its sound is a separate stream, and Jellyfin can't join picture and sound from two streams.
- **Euronews:** a YouTube stream; Jellyfin can't play it.
- **DW in German:** no 24/7 German channel since January 2024.
- **Sport on ZDF or Das Erste:** those channels aren't in the list. Record with YouTV (you can watch while it records), or watch Eurovision Sport (free, English). A VPN to Germany belongs on the computer you watch on, never on the NAS: all NAS traffic would go through Germany, mail included.

## Where the links come from

- **Free-TV/IPTV**, list *germany* ([github.com/Free-TV/IPTV](https://github.com/Free-TV/IPTV)): only free, official channels. Ⓖ = blocked outside the country.
- **iptv-org**, `streams/de.m3u` ([github.com/iptv-org/iptv](https://github.com/iptv-org/iptv)): a large list. Tags *[Geo-blocked]* and *[Not 24/7]*.
- **kodinerds-iptv** ([github.com/jnk22/kodinerds-iptv](https://github.com/jnk22/kodinerds-iptv)) and **josxha/german-tv-m3u**: made for viewers in Germany, no blocking marks. Their ARD/ZDF links are the Germany-only ones; in Germany you can add many more channels from them.
- **Guide ids:** epgshare01 DE1, [epg_ripper_DE1.txt](https://epgshare01.online/epgshare01/epg_ripper_DE1.txt). Double entries in it don't matter.

The lists don't always agree. What counts is a test from your own network: Jellyfin fetches the streams itself, from your internet address. Quick test: VLC on a computer at home → **Open Network** → the link. Turn off any VPN on that computer first, or the test says nothing about the NAS.

## Add or change a channel

Each channel is two lines in `deutsch.m3u`:

```
#EXTINF:-1 tvg-id="<guide id>" tvg-chno="<number>" group-title="Deutsch",<name>
<stream link>
```

- **A channel stops playing:** its link has changed. Look for the channel in the lists above, put the new link into `deutsch.m3u`, copy it over the old one → **Dashboard → Live TV → Refresh Guide Data**.
- **Old names or double channels after a change:** delete the tuner, add it again with the same path → **Refresh Guide Data**.
- **No guide for a channel:** its `tvg-id` must be written exactly as in the DE1 list.
- **Check a channel:** while it plays, **Dashboard → Activity** should not say *Transcoding*.
