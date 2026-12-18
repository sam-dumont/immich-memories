"""`scripts/install_flash.sh` runs on bare hosts (a slim image, a non-root user) before the app."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "install_flash.sh"


def test_the_script_parses_as_posix_sh():
    assert subprocess.run(["sh", "-n", str(SCRIPT)], check=False).returncode == 0


def test_uv_is_never_called_by_a_bare_name_so_a_pip_installed_one_off_path_still_runs():
    # WHY: `pip install uv` as a non-root user puts it in ~/.local/bin, which is not on PATH; the
    # script died with "uv: not found" on a cluster pod. Every call goes through $UV.
    calls = [
        line
        for line in SCRIPT.read_text().splitlines()
        if re.match(r"\s*uv\s", line) and not line.lstrip().startswith("#")
    ]

    assert calls == []
    assert 'UV="python3 -m uv"' in SCRIPT.read_text()


def test_the_script_fetches_its_helpers_without_curl_or_git():
    text = SCRIPT.read_text()

    assert "curl" not in text
    assert "git clone" not in text and "git+" not in text


def test_zig_is_installed_for_every_nvidia_install_not_only_when_the_host_lacks_a_compiler_today():
    # WHY: Triton (the int4 path) needs a C compiler at run time, and a container image can lose
    # its gcc after install; the worker only uses the wrapper when the host has no compiler.
    text = SCRIPT.read_text()
    block = text.split('if [ "$EXTRAS" = pytorch ]')[1].split("fetch_flash_weights")[0]

    assert "command -v" not in block
    assert "ziglang" in block and '"$VENV/bin/cc"' in block
