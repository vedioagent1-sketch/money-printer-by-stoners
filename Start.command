#!/bin/bash
# Mac: double-click to open the Money Printer dashboard (it starts it first if needed).
cd "$(dirname "$0")" || exit 1
exec bash ./start.sh
