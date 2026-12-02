#!/usr/bin/env bash
# Money Printer by Stoners - start the dashboard (if it is not running yet) and open it in your browser.
#   Linux:  ./start.sh          Mac: double-click Start.command (it runs this file)
# The engine that makes the videos is started from the dashboard (My channel, or Engine & settings).
cd "$(dirname "$0")/work/agency_management" || exit 1
PY="../comic_pipeline/.venv/bin/python"
[ -x "$PY" ] || { echo "Not installed yet - run ./install.sh first (Mac: double-click Install.command)."; exit 1; }
PORT="${DASHBOARD_PORT:-8765}"
"$PY" dashboard.py --ensure-owner-key           # only if there is no key yet: makes and shows one
if ! curl -s -o /dev/null "http://127.0.0.1:$PORT/login"; then
  DASHBOARD_PORT="$PORT" nohup "$PY" dashboard.py >> dashboard.log 2>&1 &
  for _ in 1 2 3 4 5 6 7 8 9 10; do curl -s -o /dev/null "http://127.0.0.1:$PORT/login" && break; sleep 1; done
fi
URL="http://127.0.0.1:$PORT"
echo "Dashboard: $URL"
[ -n "${NO_OPEN:-}" ] && exit 0
if [ "$(uname)" = Darwin ]; then open "$URL"
elif command -v xdg-open >/dev/null; then xdg-open "$URL" >/dev/null 2>&1
else echo "Open $URL in your browser."; fi
exit 0
