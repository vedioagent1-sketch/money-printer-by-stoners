#!/usr/bin/env bash
# Money Printer by Stoners - install on Linux or Mac (run it again any time: finished steps are kept).
#   Linux:  ./install.sh          Mac: double-click Install.command (it runs this file)
# Installs the Python packages, the free AI models and fonts, makes your dashboard key (shown once - keep it),
# then starts the dashboard and opens it. Everything else happens in the browser, on the "My channel" page.
#   ./install.sh --new-key        make a new dashboard key (the old one stops working)
#   DASHBOARD_PORT=8766 ./install.sh   a second copy on the same computer
cd "$(dirname "$0")" || exit 1
ROOT="$(pwd)"
say() { printf '\n== %s\n' "$*"; }
fail() { printf '\nNOT INSTALLED: %s\n' "$*"; [ -t 0 ] && read -rp "Press Enter to close"; exit 1; }

PY=""
for c in python3.13 python3.12 python3.11 python3.14 python3; do
  command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null && { PY="$c"; break; }
done
if [ -z "$PY" ]; then
  [ "$(uname)" = Darwin ] && fail "Python 3.11 or newer. Install Homebrew (brew.sh), then run:  brew install python@3.12 ffmpeg"
  fail "Python 3.11 or newer. Run:  sudo apt install python3 python3-venv ffmpeg build-essential"
fi
command -v ffmpeg >/dev/null || {
  [ "$(uname)" = Darwin ] && fail "FFmpeg. Run:  brew install ffmpeg"
  fail "FFmpeg. Run:  sudo apt install ffmpeg"
}

VENV="$ROOT/work/comic_pipeline/.venv"
say "1/4 Python environment ($($PY --version))"
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV" || fail "the Python environment. On Ubuntu run:  sudo apt install python3-venv"
"$VENV/bin/python" -m pip install -q --upgrade pip

EXTRA=""
if [ "$(uname)" != Darwin ] && ! command -v nvidia-smi >/dev/null; then
  EXTRA="--extra-index-url https://download.pytorch.org/whl/cpu"     # no NVIDIA card: skip the 3 GB CUDA download
fi
say "2/4 Python packages (a few minutes the first time)"
# pkuseg (needed by the voice) has no ready-made package for every Python: its source build needs numpy and Cython
# first and must see them (no isolated build)
"$VENV/bin/python" -m pip install -q numpy cython "setuptools<81" wheel || fail "the build tools (numpy, Cython)"
"$VENV/bin/python" -m pip install -q --no-build-isolation pkuseg==0.0.25 || fail "pkuseg for the voice (needs a C compiler: sudo apt install build-essential / xcode-select --install)"
"$VENV/bin/python" -m pip install -r requirements.txt $EXTRA || fail "the Python packages (see the messages above)"

say "3/4 Free AI models, voices and fonts (about 3 GB the first time)"
"$VENV/bin/python" work/agency_management/install_assets.py || fail "some downloads - run this installer again, finished downloads are kept"
chmod +x start.sh Start.command Install.command 2>/dev/null

say "4/4 Your dashboard key"
cd "$ROOT/work/agency_management" || exit 1
if [ ! -f dashboard_owner.json ] || [ "${1:-}" = "--new-key" ]; then
  "$VENV/bin/python" dashboard.py --new-owner-key
  echo "   ^ copy this key now - you need it to log in. Lost it? ./install.sh --new-key"
else
  echo "   You already have a key (lost it? ./install.sh --new-key)"
fi

cd "$ROOT" || exit 1
bash ./start.sh
echo; echo "Installed. Next time, start it with:  ./start.sh   (Mac: double-click Start.command)"
[ -t 0 ] && [ -z "${NO_OPEN:-}" ] && read -rp "Press Enter to close"
exit 0
