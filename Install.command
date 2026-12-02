#!/bin/bash
# Mac: double-click to install Money Printer (first time only: right-click > Open if macOS asks).
cd "$(dirname "$0")" || exit 1
exec bash ./install.sh "$@"
