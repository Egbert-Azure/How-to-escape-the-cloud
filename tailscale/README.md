# Tailscale on the NAS

Tailscale is the only way in from outside: phones and laptops reach the NAS over your tailnet, and nothing is opened on the router. Install **Tailscale** from Package Center and sign in. Three Task Scheduler tasks keep it working: two one-liners and a watchdog script.

Author: Egbert H. Schroeer · License: MIT · tailscale-watchdog.sh 1.1.1

All three run as user **root**. In each task's settings, tick **Send run details by email** and **Send run details only when the script terminates abnormally**: you hear about problems, not about every run.

## Tailscale outbound

**Control Panel → Task Scheduler → Create → Triggered Task → User-defined script**, event **Boot-up**. It lets the NAS itself reach the tailnet (Tailscale's Synology guide, [tailscale.com/kb/1131/synology](https://tailscale.com/kb/1131/synology)):

```
/var/packages/Tailscale/target/bin/tailscale configure-host; synosystemctl restart pkgctl-Tailscale.service
```

## Tailscale Watchdog

Sometimes Tailscale shows "connected" but nothing gets through (tailscale/tailscale#22090). The watchdog checks that Tailscale runs, is logged in, and that traffic to the tailnet really goes through its own connection (`tailscale0`). If not, it repairs with the same two commands as the boot-up task, at most every 30 minutes. If three repairs don't help, it reboots the NAS: at most once a day, never in the first 30 minutes after a boot. It stays quiet for the first 10 minutes after a boot, and waits when the internet is down. If Tailscale is logged out or its key expired, it only reports: a restart can't fix that.

1. Create a shared folder `logs` that only administrators can read (the log goes there; without it, next to the script).
2. Copy `tailscale-watchdog.sh` into a folder only administrators can change, e.g. `Scripts/tailscale` in your home folder.
3. **Create → Scheduled Task → User-defined script**, daily, first run 00:00, every 15 minutes, last run 23:45:

```
/bin/sh /volume1/homes/<admin>/Scripts/tailscale/tailscale-watchdog.sh
```

Without the reboot: `REBOOT=no /bin/sh /volume1/homes/<admin>/Scripts/tailscale/tailscale-watchdog.sh`. Every run writes one line to `logs/tailscale-watchdog.log`; it emails only on problems and changes.

## Tailscale Update

**Create → Scheduled Task → User-defined script**, weekly, e.g. Sunday 03:05 (between two watchdog runs):

```
/var/packages/Tailscale/target/bin/tailscale update --yes; /var/packages/Tailscale/target/bin/tailscale configure-host; synosystemctl restart pkgctl-Tailscale.service; sleep 60; /var/packages/Tailscale/target/bin/tailscale configure synology-cert
```

An update undoes configure-host, so it runs again after it. The last command hands Tailscale's certificate (Let's Encrypt, for the NAS's tailnet name) to DSM. It lasts 90 days now and gets shorter from 2027; a weekly run catches every renewal. Apps that reach the NAS by that name over HTTPS, e.g. the Bitwarden apps for a Vaultwarden on the NAS, need it.

The watchdog's `weekly` word (`tailscale-watchdog.sh weekly`) does the same with a log line. Use one or the other, not both.

## Good to know

- Switch off key expiry for the NAS in the Tailscale admin console (Machines → the NAS → Disable key expiry), so it never drops off.
- Package Center may show an old Tailscale version after `tailscale update`. That's expected.
- What the watchdog can't fix: the NAS frozen, or no power or internet at home.
