#!/bin/sh
# tvshows-empty.sh 1.0.1 - Egbert H. Schroeer
#
# Folders in video/Media/TV Shows that no longer hold any video file
# (the episodes were watched and deleted, the folders stayed behind).
#
#   list    writes them to tvshows-empty.txt next to this script. Changes nothing.
#   delete  checks again and removes exactly the folders that still hold no video.
#
# A folder with a video file anywhere inside is never touched. A folder that
# can't be read completely counts as "has content" and is left alone.
# Synology's hidden @eaDir folders don't count as content.

VERSION="1.0.1"
ROOT="${TVSHOWS_ROOT:-/volume1/video/Media/TV Shows}"
HERE=$(cd "$(dirname "$0")" && pwd)
REPORT="$HERE/tvshows-empty.txt"
MODE="${1:-list}"

case "$MODE" in
    list|delete) ;;
    *) echo "usage: tvshows-empty.sh list|delete"; exit 2 ;;
esac

if [ ! -d "$ROOT" ]; then
    echo "not found: $ROOT"
    exit 1
fi

# true only when the folder holds no video file and find read all of it
no_video() {
    res=$(find "$1" -name '@eaDir' -prune -o -type f \( \
        -iname '*.mp4' -o -iname '*.mkv' -o -iname '*.avi' -o -iname '*.m4v' \
        -o -iname '*.ts' -o -iname '*.m2ts' -o -iname '*.mts' -o -iname '*.mpg' \
        -o -iname '*.mpeg' -o -iname '*.vob' -o -iname '*.wmv' -o -iname '*.asf' \
        -o -iname '*.mov' -o -iname '*.webm' -o -iname '*.flv' -o -iname '*.f4v' \
        -o -iname '*.divx' -o -iname '*.3gp' -o -iname '*.ogv' -o -iname '*.rm' \
        -o -iname '*.rmvb' -o -iname '*.iso' -o -iname '*.dv' \) -print 2>/dev/null; echo "rc=$?")
    [ "$res" = "rc=0" ]
}

# other files left inside (subtitles, .nfo, .DS_Store ...), @eaDir not counted:
# their number, and the names of the first three
others() {
    files=$(find "$1" -name '@eaDir' -prune -o -type f -print 2>/dev/null)
    if [ -z "$files" ]; then
        echo "0 other files"
        return
    fi
    n=$(printf '%s\n' "$files" | wc -l | tr -d ' ')
    names=$(printf '%s\n' "$files" | head -n 3 | while IFS= read -r f; do printf '%s, ' "${f##*/}"; done)
    names="${names%, }"
    [ "$n" -gt 3 ] && names="$names, ..."
    echo "$n other files: $names"
}

TMP=$(mktemp)
trap 'rm -f "$TMP"' EXIT

# series folders without any video; else their season folders without any video
find "$ROOT" -mindepth 1 -maxdepth 1 -type d ! -name '@eaDir' | sort | while IFS= read -r show; do
    if no_video "$show"; then
        echo "$show" >> "$TMP"
    else
        find "$show" -mindepth 1 -maxdepth 1 -type d ! -name '@eaDir' | sort | while IFS= read -r season; do
            if no_video "$season"; then
                echo "$season" >> "$TMP"
            fi
        done
    fi
done

{
    echo "tvshows-empty $VERSION $MODE  $(date '+%Y-%m-%d %H:%M')"
    echo "Folder: $ROOT"
    echo ""
    found=0
    gone=0
    failed=0
    while IFS= read -r d; do
        [ -n "$d" ] || continue
        found=$((found + 1))
        rel="${d#"$ROOT"/}"
        n=$(others "$d")
        if [ "$MODE" = "delete" ]; then
            if no_video "$d" && rm -rf "$d" 2>/dev/null && [ ! -e "$d" ]; then
                gone=$((gone + 1))
                echo "removed  $rel/  ($n)"
            else
                failed=$((failed + 1))
                echo "KEPT     $rel/  (could not remove, or a video arrived)"
            fi
        else
            echo "empty    $rel/  ($n)"
        fi
    done < "$TMP"
    echo ""
    if [ "$MODE" = "delete" ]; then
        echo "Removed $gone folders, kept $failed."
    else
        echo "$found folders without any video. Nothing changed."
        [ "$found" -gt 0 ] && echo "To remove them: end the task's command with 'delete' instead of 'list', Run, then set it back to 'list'."
    fi
} > "$REPORT"

cat "$REPORT"
exit 0
