#!/usr/bin/env bash
# Installs mlhs (or updates it) for the current user, from this checkout:
#   ~/.mlhs/venv            a virtual environment with a copy of mlhs and its libraries (nothing
#                           system-wide); mlhs runs from there, not from this checkout
#   ~/.local/bin/mlhs       the command, linked from the venv
# Run it again after `git pull`: it copies the new code over the old. pip uses your own pip
# configuration (a company index or proxy in ~/.config/pip/pip.conf or PIP_INDEX_URL / HTTPS_PROXY).
#
#   ./install.sh [--python /path/to/python3]
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
home=${MLHS_HOME:-$HOME/.mlhs}
bin=$HOME/.local/bin
python=""

while (( $# )); do
  case $1 in
    --python) python=${2:?--python needs a path}; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "install.sh: unknown option $1" >&2; exit 2 ;;
  esac
done

ok_python() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; }

if [[ -z "$python" ]]; then
  for candidate in python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null && ok_python "$(command -v "$candidate")"; then
      python=$(command -v "$candidate"); break
    fi
  done
fi
[[ -n "$python" ]] && ok_python "$python" || {
  echo "install.sh: needs Python 3.11 or newer (found none; pass --python /path/to/python3)" >&2; exit 1; }

[[ -f "$here/pyproject.toml" && -d "$here/src/mlhs" ]] || {
  echo "install.sh: run it from mlhs's checkout (pyproject.toml and src/mlhs next to it)" >&2; exit 1; }

mkdir -p "$home" "$bin"
chmod 700 "$home"
if [[ ! -x "$home/venv/bin/python" ]] || ! ok_python "$home/venv/bin/python"; then
  echo "creating $home/venv with $python"
  rm -rf "$home/venv"
  "$python" -m venv "$home/venv"
fi
"$home/venv/bin/python" -m pip install --quiet --upgrade pip
# The libraries and mlhs, then mlhs again: the code of this checkout replaces the copy even when the
# version number is the same
"$home/venv/bin/python" -m pip install --quiet "$here"
"$home/venv/bin/python" -m pip install --quiet --no-deps --force-reinstall "$here"
rm -rf "$here/build" "$here/src/mlhs.egg-info"      # what building left in the checkout

ln -sf "$home/venv/bin/mlhs" "$bin/mlhs"

echo "installed: $(cd "$home" && "$home/venv/bin/python" -c 'import mlhs, sys; print("mlhs in", mlhs.__path__[0], "on Python", sys.version.split()[0])')"
case ":$PATH:" in
  *":$bin:"*) ;;
  *) echo "add $bin to PATH, e.g. in ~/.bashrc or ~/.zshrc:  export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac
if [[ ! -f "$home/config.yaml" ]]; then
  echo "next: mlhs init    (asks for the router, models, folders, Jira, Confluence; again to change them)"
fi
