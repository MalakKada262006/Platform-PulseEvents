#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

SETUP_ONLY=0
if [[ "${1:-}" == "--setup-only" ]]; then
  SETUP_ONLY=1
fi

echo ""
echo "========================================================================"
echo "  PulseEvents - Automatic Setup & Launch Script (macOS / Linux)"
echo "========================================================================"
echo ""

echo "[Step 1/7] Checking Python 3.10+ installation..."
PYTHON_CMD=""
for cmd in python3 python; do
  if command -v "$cmd" >/dev/null 2>&1; then
    if "$cmd" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
      PYTHON_CMD="$cmd"
      break
    fi
  fi
done

if [[ -z "$PYTHON_CMD" ]]; then
  echo "[ERROR] Python 3.10 or newer was not found."
  echo ""
  echo "Install Python 3 first:"
  echo "  - macOS (Homebrew): brew install python"
  echo "  - Ubuntu / Debian : sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
  echo "Then re-run: ./start.sh"
  exit 1
fi
echo "[OK] Found $("$PYTHON_CMD" --version) ($PYTHON_CMD)"
echo ""

echo "[Step 2/7] Preparing isolated virtual environment (.venv)..."
VENV_PY=".venv/bin/python"
if [[ -x "$VENV_PY" ]]; then
  echo "[OK] Virtual environment already exists."
else
  echo "[INFO] Creating .venv..."
  "$PYTHON_CMD" -m venv .venv
  echo "[OK] Virtual environment created."
fi
echo ""

echo "[Step 3/7] Downloading and installing required libraries (requirements.txt)..."
"$VENV_PY" -m pip install --upgrade pip --quiet >/dev/null 2>&1 || true
"$VENV_PY" -m pip install -r requirements.txt
echo "[OK] All dependencies installed."
echo ""

echo "[Step 4/7] Configuring SQLite database (migrations)..."
"$VENV_PY" manage.py migrate --noinput
echo "[OK] Database schema ready."
echo ""

echo "[Step 5/7] Setting up default themes, user accounts, and events..."
"$VENV_PY" manage.py bootstrap_app --skip-ml
echo ""

echo "[Step 6/7] Preparing AI recommendation model..."
"$VENV_PY" manage.py bootstrap_app --only-ml
echo ""

if [[ "$SETUP_ONLY" == "1" ]]; then
  echo "[DONE] Setup complete! Run ./start.sh to launch PulseEvents."
  exit 0
fi

echo "[Step 7/7] Starting PulseEvents web server..."
PORT="$("$VENV_PY" -c '
import socket
for p in (8000, 8001, 8002, 8080):
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", p))
            print(p)
            break
        except OSError:
            pass
else:
    print(8000)
')"

if [[ "$PORT" != "8000" ]]; then
  echo "[INFO] Port 8000 is already in use; using port $PORT instead."
fi

URL="http://127.0.0.1:${PORT}/"
echo ""
echo "========================================================================"
echo "  PulseEvents is starting at: ${URL}"
echo "  Admin Dashboard :          ${URL}manage/"
echo "  SQLite Viewer   :          ${URL}db/"
echo ""
echo "  Demo Account    : demo@pulseevents.com  / demo1234"
echo "  Admin Account   : admin@pulseevents.com / admin1234"
echo ""
echo "  Press Ctrl+C in this terminal to stop the server."
echo "========================================================================"
echo ""

(
  sleep 2
  if command -v open >/dev/null 2>&1; then
    open "$URL" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$URL" >/dev/null 2>&1 || true
  fi
) &

exec "$VENV_PY" manage.py runserver "127.0.0.1:${PORT}"
