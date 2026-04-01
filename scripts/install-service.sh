#!/bin/bash
# Install the systemd user service for AnsibleUI

APP_DIR="/home/svcansadmin/Application/AnsibleUI"
SERVICE_FILE="$APP_DIR/service/ansibleui.service"
USER_SYSTEMD_DIR="$HOME/.config/systemd/user"
VENV_DIR="$APP_DIR/.venv"

echo "=== Installing AnsibleUI User Service ==="

# Step 1: Create virtual environment if not exists
if [ ! -d "$VENV_DIR" ]; then
    echo "Creating virtual environment..."
    python3 -m venv "$VENV_DIR"
    echo "Virtual environment created at $VENV_DIR"
else
    echo "Virtual environment already exists at $VENV_DIR"
fi

# Step 2: Activate venv and install/update requirements
echo "Installing/updating Python packages..."
source "$VENV_DIR/bin/activate"
pip install --upgrade pip
pip install -r "$APP_DIR/requirements.txt"
deactivate
echo "Python packages installed"

# Step 3: Clean up Python cache
echo "Cleaning Python cache..."
find "$APP_DIR" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null
find "$APP_DIR" -type f -name "*.pyc" -delete 2>/dev/null

# Step 4: Create user systemd directory if not exists
mkdir -p "$USER_SYSTEMD_DIR"

# Step 5: Copy service file
cp "$SERVICE_FILE" "$USER_SYSTEMD_DIR/ansibleui.service"
echo "Copied service file to $USER_SYSTEMD_DIR"

# Step 6: Reload systemd user daemon
systemctl --user daemon-reload
echo "Reloaded systemd user daemon"

# Step 7: Enable service to start on login
systemctl --user enable ansibleui
echo "Enabled service"

# Step 8: Enable lingering so service runs even when not logged in
loginctl enable-linger $USER 2>/dev/null || echo "Note: Run 'sudo loginctl enable-linger $USER' to keep service running after logout"

echo ""
echo "=== Installation Complete ==="
echo ""
echo "Commands (no sudo needed):"
echo "  systemctl --user start ansibleui    - Start the service"
echo "  systemctl --user stop ansibleui     - Stop the service"
echo "  systemctl --user restart ansibleui  - Restart the service"
echo "  systemctl --user status ansibleui   - Check status"
echo "  journalctl --user -u ansibleui -f   - View logs"
echo ""
echo "To start now: systemctl --user start ansibleui"
