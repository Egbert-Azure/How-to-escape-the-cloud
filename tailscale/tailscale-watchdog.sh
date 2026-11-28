#!/bin/sh
# tailscale-watchdog.sh 1.1.1 - Egbert H. Schroeer, 31 Oct 2026
# Keeps Tailscale on a Synology NAS working. Task Scheduler, user root.
#
#   (no word)  every 10 or 15 minutes: is Tailscale running and logged in, and does
#              traffic to the tailnet go through tailscale0? (If not, the console
#              shows "connected" but nothing gets through: tailscale/tailscale#22090.)
#              Repair: configure-host + restart (tailscale.com/kb/1131/synology),
#              at most every 30 minutes. After 3 failed repairs: reboot, at most
#              once a day. REBOOT=no switches the reboot off.
#   weekly     update Tailscale, configure-host + restart (needed after every
#              update), then hand Tailscale's certificate to DSM.
# Emails only on problems and changes (exit 1). Log: logs/tailscale-watchdog.log

MODE="${1:-check}"
REBOOT="${REBOOT:-yes}"
TS="${TS:-/var/packages/Tailscale/target/bin/tailscale}"
LOGDIR="${LOGDIR:-/volume1/logs}"
STEP="${STEP:-5}"
PATH="$PATH:/sbin:/usr/sbin:/bin:/usr/bin:/usr/syno/sbin:/usr/syno/bin:/usr/local/bin"
[ -d "$LOGDIR" ] || LOGDIR="$(cd "$(dirname "$0")" && pwd)"
LOG="$LOGDIR/tailscale-watchdog.log"
ST="$LOGDIR/tailscale-watchdog.state"
LOCK="$LOGDIR/tailscale-watchdog.lock"
REPAIR_EVERY=1500        # runs every 10 or 15 minutes: a repair at most every 30
REPAIRS_BEFORE_REBOOT=3
REBOOT_EVERY=86400       # at most one reboot a day
QUIET_AFTER_BOOT=600     # let the boot-up task finish first
NO_REBOOT_BEFORE=1800    # never reboot within 30 minutes of a boot

NOW="${NOW:-$(date +%s)}"
UP="${UPTIME:-$(cut -d. -f1 /proc/uptime 2>/dev/null)}"
case "$UP" in ''|*[!0-9]*) UP=999999 ;; esac
EMAIL=0

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" | tee -a "$LOG"; }
finish() {
  tail -n 2000 "$LOG" > "$LOG.tmp" 2>/dev/null && mv "$LOG.tmp" "$LOG"
  exit "$1"
}
get() {
  v=$(sed -n "s/^$1=//p" "$ST" 2>/dev/null | tail -n 1)
  case "$v" in ''|*[!0-9]*) v=0 ;; esac
  echo "$v"
}
put() {
  { grep -v "^$1=" "$ST" 2>/dev/null; echo "$1=$2"; } > "$ST.tmp" && mv "$ST.tmp" "$ST"
}
limited() {  # so a hung Tailscale can't hang this task
  if command -v timeout >/dev/null 2>&1; then timeout 30 "$@"; else "$@"; fi
}
lock() {  # one run at a time; a lock older than 15 minutes is left over
  if ! mkdir "$LOCK" 2>/dev/null; then
    AGE=$(( $(date +%s) - $(stat -c %Y "$LOCK" 2>/dev/null || echo 0) ))
    [ "$AGE" -lt 900 ] && return 1
    rmdir "$LOCK" 2>/dev/null
    mkdir "$LOCK" 2>/dev/null || return 1
  fi
  trap 'rmdir "$LOCK" 2>/dev/null' EXIT
}
online() {  # is the internet up? (if not, there is nothing to repair)
  command -v ping >/dev/null 2>&1 || command -v curl >/dev/null 2>&1 || return 0
  ping -c 1 -W 5 1.1.1.1 >/dev/null 2>&1 && return 0
  ping -c 1 -W 5 8.8.8.8 >/dev/null 2>&1 && return 0
  curl -s -o /dev/null -m 10 https://login.tailscale.com >/dev/null 2>&1
}

check() {
  STATE=$(limited "$TS" status --json 2>/dev/null |
          sed -n 's/.*"BackendState": *"\([A-Za-z]*\)".*/\1/p' | head -n 1)
  [ -n "$STATE" ] || STATE="no answer"
  case "$STATE" in
    Running) ;;
    NeedsLogin|NeedsMachineAuth|Stopped)
      KIND=manual
      REASON="Tailscale is $STATE (logged out, key expired or switched off)"
      return 1 ;;
    *)
      KIND=repair
      REASON="Tailscale is not working (state: $STATE)"
      return 1 ;;
  esac
  SELF=$(limited "$TS" ip -4 2>/dev/null | head -n 1)
  PEERS=$(limited "$TS" status 2>/dev/null |
          awk -v self="$SELF" '$1 ~ /^100\./ && $1 != self {print $1}' | head -n 5)
  KIND=repair
  if [ -n "$PEERS" ]; then
    for P in $PEERS; do
      case "$(ip route get "$P" 2>/dev/null)" in
        *"dev tailscale0"*) OKMSG="traffic to $P goes through tailscale0"; return 0 ;;
      esac
    done
    REASON="traffic to the other tailnet devices does not go through tailscale0"
  else
    case "$(ip route show table 52 2>/dev/null)" in
      *"dev tailscale0"*) OKMSG="Tailscale's routes use tailscale0"; return 0 ;;
    esac
    REASON="Tailscale's routes (table 52) don't use tailscale0"
  fi
  return 1
}
wait_ok() {  # give Tailscale up to 90 seconds after a restart
  i=0
  while [ "$i" -lt 18 ]; do
    sleep "$STEP"
    check && return 0
    i=$((i + 1))
  done
  return 1
}
restart_ts() {
  "$TS" configure-host >> "$LOG" 2>&1
  synosystemctl restart pkgctl-Tailscale.service >> "$LOG" 2>&1
}

# ---- weekly: update, configure-host + restart, certificate ----
if [ "$MODE" = weekly ]; then
  n=0
  until lock; do
    n=$((n + 1))
    [ "$n" -ge 30 ] && { log "WEEKLY: another run is still busy - skipped"; finish 1; }
    sleep "$((STEP * 2))"
  done
  OLD=$(limited "$TS" version 2>/dev/null | head -n 1)
  log "WEEKLY: Tailscale $OLD - update, configure-host + restart, certificate"
  "$TS" update --yes >> "$LOG" 2>&1
  NEW=$(limited "$TS" version 2>/dev/null | head -n 1)
  [ "$OLD" != "$NEW" ] && log "Updated: $OLD -> $NEW"
  restart_ts
  if ! wait_ok; then
    log "WEEKLY PROBLEM: $REASON - the 10-minute check takes over"
    finish 1
  fi
  if "$TS" configure synology-cert >> "$LOG" 2>&1; then
    log "WEEKLY OK: Tailscale $NEW, certificate handed to DSM, $OKMSG"
    finish 0
  fi
  log "WEEKLY PROBLEM: the certificate could not be handed to DSM (see the lines above)"
  finish 1
elif [ "$MODE" != check ]; then
  echo "usage: tailscale-watchdog.sh [weekly]"
  exit 2
fi

# ---- every 10 or 15 minutes: check ----
[ "$UP" -lt "$QUIET_AFTER_BOOT" ] && exit 0
lock || { log "Another run is busy - skipped"; finish 0; }

if check; then
  if [ "$(get after_reboot)" = 1 ]; then
    put after_reboot 0; put repairs 0; put reported 0
    log "OK again after the watchdog's reboot: $OKMSG"
    finish 1
  fi
  if [ "$(get repairs)" -gt 0 ] || [ "$(get reported)" = 1 ]; then
    put repairs 0; put reported 0
    log "RECOVERED: $OKMSG"
    finish 1
  fi
  log "OK: $OKMSG"
  finish 0
fi

log "PROBLEM: $REASON"
if [ "$(get after_reboot)" = 1 ]; then
  put after_reboot 0
  log "Still failing after the watchdog's reboot."
  EMAIL=1
fi

if ! online; then
  log "The internet is down as well - nothing to repair, waiting."
  finish "$EMAIL"
fi

if [ "$KIND" = manual ]; then
  [ "$(get reported)" = 1 ] && finish "$EMAIL"
  put reported 1
  log "Not repairing: a restart can't fix this. Check Tailscale on the NAS and in the admin console."
  finish 1
fi

if [ $((NOW - $(get last_repair))) -lt "$REPAIR_EVERY" ]; then
  log "Last repair was less than 30 minutes ago - waiting."
  finish "$EMAIL"
fi

REPAIRS=$(( $(get repairs) + 1 ))
put repairs "$REPAIRS"
put last_repair "$NOW"

if [ "$REPAIRS" -gt "$REPAIRS_BEFORE_REBOOT" ] && [ "$REBOOT" = yes ] &&
   [ "$UP" -ge "$NO_REBOOT_BEFORE" ] && [ $((NOW - $(get last_reboot))) -ge "$REBOOT_EVERY" ]; then
  put last_reboot "$NOW"
  put after_reboot 1
  log "REBOOTING the NAS: $REPAIRS_BEFORE_REBOOT repairs did not help (last resort, at most once a day)."
  rmdir "$LOCK" 2>/dev/null
  sync
  reboot
  finish 1
fi

log "Repair $REPAIRS: configure-host + restart (Tailscale's Synology fix)"
restart_ts
if wait_ok; then
  put repairs 0; put reported 0
  log "REPAIRED: $OKMSG"
  finish 1
fi
log "STILL FAILING after repair $REPAIRS: $REASON - next try in 30 minutes."
[ "$REPAIRS" -eq 1 ] && EMAIL=1
finish "$EMAIL"
