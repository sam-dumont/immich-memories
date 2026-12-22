#!/usr/bin/env bash
# Free apt's lock after a timed-out install, so the next attempt can run.
#
# `timeout` ends the command it started, not the root apt-get that command left running. One
# stalled mirror then cost every attempt: the first apt-get kept the lock while the retries
# waited for it (Chromium's libraries, main at 3af59fdaf).
set -uo pipefail

for signal in TERM KILL; do
  sudo pkill "-$signal" -x apt-get || break
  for _ in $(seq 1 10); do
    pgrep -x apt-get >/dev/null || break
    sleep 1
  done
done
# A stopped install can leave packages unpacked and not set up; the next one refuses to start.
sudo dpkg --configure -a
