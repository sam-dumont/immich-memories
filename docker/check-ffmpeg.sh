#!/bin/sh
# Fail the image build unless its FFmpeg is the version, and has the parts, the app renders with.
#
# The app image and the CUDA image both run this: a film made by the render worker has to look
# like one made by the app, and an FFmpeg one release behind framed iPhone clips differently
# (#3247). Moving to another FFmpeg means changing VERSION here, which moves both.
set -eu
VERSION=7.1

found="$(ffmpeg -version | awk 'NR == 1 { print $3 }')"
case "$found" in
    "$VERSION" | "$VERSION".* | "$VERSION"-*) ;;
    *) echo "check-ffmpeg: FFmpeg $found, expected $VERSION" >&2; exit 1 ;;
esac

encoders="$(ffmpeg -hide_banner -encoders | awk '{ print $2 }')"
filters="$(ffmpeg -hide_banner -filters | awk '{ print $2 }')"
hwaccels="$(ffmpeg -hide_banner -hwaccels)"

missing=""
need() { # need KIND LIST NAME...
    kind="$1" list="$2"
    shift 2
    for name in "$@"; do
        printf '%s\n' "$list" | grep -qx "$name" || missing="$missing $kind:$name"
    done
}
need encoder "$encoders" libx264 libx265 prores_ks h264_nvenc hevc_nvenc aac
need filter "$filters" scale_cuda hwupload hwdownload libplacebo zscale tonemap crop gblur \
    normalize overlay drawtext tpad loudnorm sidechaincompress alimiter acrossfade
need hwaccel "$hwaccels" cuda vulkan

[ -z "$missing" ] || { echo "check-ffmpeg: FFmpeg $found lacks$missing" >&2; exit 1; }
echo "check-ffmpeg: FFmpeg $found"
