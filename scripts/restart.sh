#!/bin/bash
# Restart script for AnsibleUI

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== Restarting AnsibleUI ==="

# Stop
"$SCRIPT_DIR/stop.sh"

# Cleanup cache
"$SCRIPT_DIR/cleanup.sh"

# Start
"$SCRIPT_DIR/start.sh"
