#!/usr/bin/env bash
# Cut the short example clips the feature pages play out of the finished demo films, with their
# posters. The demo films are read, never rewritten. Run from the repository root.
set -euo pipefail

films=docs-site/static/demo/films
clips=docs-site/static/demo/examples
posters=docs-site/static/img/examples
mkdir -p "$clips" "$posters"

# cut NAME FILM START SECONDS POSTER_AT CRF: times in seconds, the poster's inside the clip.
cut() {
  ffmpeg -nostdin -v error -y -ss "$3" -i "$films/$2.mp4" -t "$4" -vf scale=960:-2 \
    -c:v libx264 -crf "$6" -preset veryslow -pix_fmt yuv420p -c:a aac -b:a 96k \
    -movflags +faststart -map_metadata -1 -fflags +bitexact -flags:v +bitexact -flags:a +bitexact \
    "$clips/$1.mp4"
  ffmpeg -nostdin -v error -y -ss "$5" -i "$clips/$1.mp4" -frames:v 1 -q:v 4 "$posters/$1.jpg"
}

cut two-portraits season 88 8.6 4 25
cut joins-on-the-beat season 13.6 9.6 1 23
cut dip-around-a-map album 26.6 9.8 7 28
cut album-as-a-trip album 0 8 2 28
cut ending monthly_highlights 62.4 4.5 2 23
