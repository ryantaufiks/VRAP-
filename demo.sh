#!/bin/sh
# Dashboard dengan data contoh di http://127.0.0.1:8470 (Ctrl+C untuk berhenti).
cd "$(dirname "$0")" && exec python3 -B -c "from vrap.server_cli import main; main()" dashboard --demo "$@"
