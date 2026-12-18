#!/bin/sh
# Install ACE Music V1 Flash into .venv-flash and fetch the weights this host loads.
#
# `make install-flash` runs this from a checkout. Without a checkout, point FLASH_RAW at the
# raw files of a branch and pipe it in (the Flash probe pods do):
#   FLASH_RAW=https://raw.githubusercontent.com/<owner>/<repo>/<branch> \
#     python3 -c "import os, urllib.request as u; u.urlretrieve(os.environ['FLASH_RAW'] + '/scripts/install_flash.sh', '/tmp/install_flash.sh')" && sh /tmp/install_flash.sh
#
# What it adds on NVIDIA hosts, each from a failure on a real card (see flash_plan.py):
#   - the `pytorch` extra only, so no vLLM: Flash then runs its captured-graph runtime;
#   - torch 2.14.1 (cu126) on Pascal and Volta, whose kernels the default wheel lacks;
#   - a `cc` wrapper (the ziglang package) for Triton, which the worker uses when the host has no C compiler.
set -eu

REF="${FLASH_REF:-v0.3.1}"
VENV="${FLASH_VENV:-.venv-flash}"
MODELS="${ACEMUSIC_MODELS_DIR:-$HOME/.local/share/acemusic/models}"
TOOLS="$VENV/flash"
GEN=src/immich_memories/audio/generators
FILES="$GEN/flash_plan.py $GEN/flash_worker.py scripts/fetch_flash_weights.py scripts/flash_probe.py"

# A pip-installed uv lands in ~/.local/bin for a non-root user, which is not on PATH, so run it
# as a module whenever it is not already a command.
if command -v uv >/dev/null 2>&1; then
  UV=uv
else
  python3 -m pip install --quiet uv
  UV="python3 -m uv"
fi
$UV venv --python 3.12 --allow-existing "$VENV"
mkdir -p "$TOOLS"
for file in $FILES; do
  if [ -f "$file" ]; then
    cp "$file" "$TOOLS/"
  else
    python3 -c "import sys, urllib.request as u; u.urlretrieve(sys.argv[1], sys.argv[2])" \
      "$FLASH_RAW/$file" "$TOOLS/$(basename "$file")"
  fi
done

if [ "$(uname -s)" = Darwin ]; then
  EXTRAS=mlx
  FLASH_LM_FOLDER=lm-mlx-4bit
  FLASH_TORCH_SPEC=''
  FLASH_TORCH_INDEX=''
else
  EXTRAS=pytorch
  PLAN=$(python3 "$TOOLS/flash_plan.py" shell) || exit 1
  eval "$PLAN"
fi

if [ -n "$FLASH_TORCH_SPEC" ]; then
  $UV pip install --python "$VENV/bin/python" "$FLASH_TORCH_SPEC" \
    --index-url "$FLASH_TORCH_INDEX" --extra-index-url https://pypi.org/simple \
    --index-strategy unsafe-best-match
fi
$UV pip install --python "$VENV/bin/python" \
  "acemusic[$EXTRAS] @ https://github.com/ACE-Music/ACE-Music-V1-Flash/archive/refs/tags/$REF.tar.gz" \
  'huggingface_hub>=0.30'

if [ "$EXTRAS" = pytorch ]; then
  # Always, not only when the host has no compiler today: the worker uses this wrapper only
  # when no cc, gcc or clang is on PATH and CC is unset.
  $UV pip install --python "$VENV/bin/python" ziglang
  printf '#!/bin/sh\nexec "$(dirname "$0")/python" -m ziglang cc "$@"\n' > "$VENV/bin/cc"
  chmod +x "$VENV/bin/cc"
fi

"$VENV/bin/python" -I "$TOOLS/fetch_flash_weights.py" "$MODELS" "$FLASH_LM_FOLDER"
"$VENV/bin/python" -I -c "import acemusic.pipeline; print('ACE Music V1 Flash imports OK')"
