# Cleanup script for AnsibleUI
# Removes Python cache files and other temporary files

APP_DIR="/home/svcansadmin/Application/AnsibleUI"

echo "=== AnsibleUI Cleanup Script ==="

# Stop the service if running
echo "Stopping AnsibleUI service..."
sudo systemctl stop ansibleui 2>/dev/null || true

# Remove Python cache directories
echo "Removing Python cache files..."
find "$APP_DIR" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null
find "$APP_DIR" -type f -name "*.pyc" -delete 2>/dev/null
find "$APP_DIR" -type f -name "*.pyo" -delete 2>/dev/null

# Remove .pytest_cache if exists
rm -rf "$APP_DIR/.pytest_cache" 2>/dev/null

# Remove any .pyc files in hidden directories
find "$APP_DIR" -name "*.pyc" -delete 2>/dev/null

echo "Cleanup complete!"
echo ""
echo "To restart the application, run:"
echo "  sudo systemctl start ansibleui"
echo "  # OR"
echo "  ./scripts/start.sh"
