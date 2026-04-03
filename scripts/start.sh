#!/bin/bash
# Start script for AnsibleUI

APP_DIR="/home/svcansadmin/Application/AnsibleUI"
VENV_DIR="$APP_DIR/.venv"
LOG_FILE="$APP_DIR/logs/app.log"

# Create logs directory if not exists
mkdir -p "$APP_DIR/logs"

echo "=== Starting AnsibleUI ==="

# Check if virtual environment exists
if [ ! -d "$VENV_DIR" ]; then
    echo "ERROR: Virtual environment not found at $VENV_DIR"
    echo "Please create it with: python3 -m venv $VENV_DIR"
    exit 1
fi

# Activate virtual environment
source "$VENV_DIR/bin/activate"

# Change to app directory
cd "$APP_DIR"

# Clean up any cached Python files first
find "$APP_DIR" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null
find "$APP_DIR" -type f -name "*.pyc" -delete 2>/dev/null

echo "Starting application (auto-reload enabled)..."
echo "Logs: $LOG_FILE"
echo "Press Ctrl+C to stop"
echo ""

# All uvicorn config (port 8888, reload, log level) lives in app/main.py
exec python -m app.main 2>&1 | tee -a "$LOG_FILE"
