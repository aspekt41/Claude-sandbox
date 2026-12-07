#!/bin/sh
# Rebuild the example PDFs: paper-encode and paper-decode, each encoded as
# it is and after compressing it with 7-Zip. Needs 7z and the Courier 10
# Pitch Type 1 font (Debian/Ubuntu: apt install 7zip xfonts-scalable).
set -eu
cd "$(dirname "$0")"
FONT=${FONT:-/usr/share/fonts/X11/Type1/c0419bt_.pfb}
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

for script in paper-encode paper-decode; do
    cp "../$script" "$WORK/$script"
    # -mt*=off leaves out timestamps, so the archive is reproducible.
    (cd "$WORK" && 7z a -t7z -mx=9 -mtm=off -mtc=off -mta=off "$script.7z" "$script" >/dev/null)
    for file in "$script" "$script.7z"; do
        rm -f "$file.pdf"
        python3 ../paper-encode "$WORK/$file" -o "$WORK/$file.txt"
        python3 text-to-pdf "$WORK/$file.txt" -o "$file.pdf" --font "$FONT"
        pages=$(python3 -c 'import sys; print(open(sys.argv[1]).read().count("\f") + 1)' "$WORK/$file.txt")
        printf '%-16s %6d bytes  %2d pages  %6d-byte PDF\n' "$file" \
            "$(wc -c < "$WORK/$file")" "$pages" "$(wc -c < "$file.pdf")"
    done
done
