#!/usr/bin/env bash
# Pakai: ./install_ubuntu.sh
set -euo pipefail
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
trap 'echo "Instalasi gagal. Periksa pesan di atas dan koneksi internet." >&2' ERR

if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
  echo "Jangan pakai sudo di depan. Jalankan ./install_ubuntu.sh; sudo akan diminta bila perlu." >&2
  exit 1
fi
SUDO=""
[ "$(id -u)" -eq 0 ] || SUDO="sudo"
if ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
  $SUDO apt-get update
  $SUDO apt-get install -y python3 python3-venv
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "Butuh Python 3.10 atau lebih baru (Ubuntu 22.04+)." >&2
  exit 1
fi

[ -x .venv/bin/python ] && .venv/bin/python -m pip --version >/dev/null 2>&1 || python3 -m venv --clear .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install --with-deps chromium
chmod +x adradar
echo "Selesai. Mulai dengan: ./adradar start"
