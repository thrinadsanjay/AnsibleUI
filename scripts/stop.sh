#!/bin/bash
# Stop script for AnsibleUI

echo "=== Stopping AnsibleUI ==="

# Try to stop via systemd first (user service)
systemctl --user stop ansibleui 2>/dev/null && echo "Stopped via systemd" && exit 0

# Otherwise kill main.py launcher and any uvicorn worker processes
PIDS=$(pgrep -f "app/main\.py|uvicorn app\.main:app")

if [ -n "$PIDS" ]; then
    echo "Stopping processes: $PIDS"
    kill $PIDS 2>/dev/null
    sleep 2
    # Force kill if still running
    kill -9 $PIDS 2>/dev/null
    echo "Application stopped"
else
    echo "No running AnsibleUI process found"
fi
