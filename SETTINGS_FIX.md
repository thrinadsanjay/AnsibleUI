# Settings Mode Switching - Fixed Issues

## Problems Identified

### 1. Settings UI Not Actually Applying Changes
**Issue**: The Settings page had a "Save Settings" button that only saved to database but didn't apply the changes. The `/api/settings/apply` endpoint existed in the backend but was never called.

**Symptom**: 
- User changes from local → remote in UI → works partially
- User changes from remote → local in UI → doesn't work, still shows remote playbooks
- Header badge doesn't update without manual page refresh
- Message said "Restart app to apply changes"

### 2. Dual Configuration Systems
**Issue**: There were TWO separate configuration systems that didn't communicate:
1. `.env` file → `config.py` Settings → read at startup in `main.py`
2. Settings UI → `settings_manager.py` → JSON config file → runtime only

**Symptom**:
- Settings changed in UI didn't persist across container restarts
- Container restart always read `.env` file, ignoring saved UI settings
- `.env` ANSIBLE_REMOTE_ENABLED seemed to override UI settings

## Solutions Implemented

### 1. Added "Save & Apply" Functionality
**File**: `app/templates/settings.html`

**Changes**:
- Modified `saveSettings()` function to accept `applyImmediately` parameter
- Added new `saveAndApplySettings()` function that:
  1. Saves settings to database (`PUT /api/settings`)
  2. Calls apply endpoint (`POST /api/settings/apply`)
  3. Shows success message with scan results
  4. Auto-reloads the page after 1.5 seconds to update header badge and panels

- Updated button labels:
  - Primary button: **"Save & Apply"** (immediately reconfigures system)
  - Secondary button: **"Save Only"** (saves without applying)

**Code**:
```javascript
async function saveAndApplySettings() {
    await saveSettings(true);
}
```

### 2. Fixed Startup Initialization
**File**: `app/main.py`

**Changes**:
- Modified startup logic to check `settings_manager.get()` FIRST
- Falls back to `.env` only if no UI settings exist (first-time setup)
- Priority order: **UI Database Settings > .env File**

**Code Flow**:
```python
# 1. Load UI settings from database
ui_settings = settings_manager.get()

# 2. Check if remote mode via UI
if ui_settings.execution_mode == "remote" and ui_settings.remote_host:
    # Use UI settings
    is_remote_mode = True
elif settings.ansible_remote_enabled and settings.ansible_remote_host:
    # Fallback to .env (first-time setup)
    is_remote_mode = True
else:
    # Local mode
    is_remote_mode = False
```

### 3. Auto-Refresh After Settings Change
**File**: `app/templates/settings.html`

**Changes**:
- After successful apply, page automatically reloads
- This updates:
  - Header execution mode badge (Remote/Local)
  - Playbooks panel (if on playbooks page)
  - Roles panel (if on roles page)
  - Any other cached data

**Code**:
```javascript
if (applyResult.success) {
    showToast(`Settings applied! Mode: ${applyResult.current_mode}...`, 'success');
    setTimeout(() => location.reload(), 1500);
}
```

## How to Use

### Switching Modes Without Container Restart

1. Go to **Settings** page
2. Select execution mode (Local or Remote)
3. Fill in required fields (if remote: host, user, auth)
4. Click **"Save & Apply"** button
5. Wait for success message showing scanned resources
6. Page will auto-reload with new mode active

### First-Time Setup

**Option A - Via UI (Recommended)**:
1. Start container with default `.env` settings
2. Navigate to Settings page
3. Configure your desired mode
4. Click "Save & Apply"
5. Settings persist across container restarts

**Option B - Via .env File**:
1. Edit `.env` file before starting container
2. Set `ANSIBLE_REMOTE_ENABLED=true/false`
3. Configure other `ANSIBLE_REMOTE_*` variables
4. Start container
5. Settings will be used as initial values (can override via UI later)

## What Changed

| Behavior | Before | After |
|----------|--------|-------|
| **Switching modes** | Required `.env` edit + restart | Click "Save & Apply" in UI |
| **Settings persistence** | .env file only | Database + .env fallback |
| **Apply changes** | Container restart required | Immediate via "Save & Apply" |
| **Header badge update** | Manual page refresh | Auto-reload after 1.5s |
| **Playbooks reload** | Didn't happen | Automatic via page reload |
| **Startup priority** | Always `.env` | UI database > .env |

## Technical Details

### Configuration Priority Flow

```
Container Starts
    ↓
Load UI Settings (settings_manager.get())
    ↓
Check execution_mode in UI settings
    ↓
If "remote" with host configured → Use UI settings
    ↓
Else if ANSIBLE_REMOTE_ENABLED in .env → Use .env settings
    ↓
Else → Local mode with defaults
```

### Apply Endpoint Flow

```
User clicks "Save & Apply"
    ↓
1. Save to database (PUT /api/settings)
    ↓
2. Call apply endpoint (POST /api/settings/apply)
    ↓
3. Backend reinitializes:
   - RemoteExecutor or PlaybookExecutor
   - PlaybookScanner
   - RoleScanner
   - InventoryParser
    ↓
4. Returns scan results:
   - current_mode
   - playbooks_found
   - roles_found
   - hosts_found
    ↓
5. Frontend shows toast and reloads page
```

### Files Modified

1. **app/templates/settings.html**
   - Modified `saveSettings()` to support apply mode
   - Added `saveAndApplySettings()` function
   - Updated button labels and onclick handlers
   - Added auto-reload after successful apply

2. **app/main.py**
   - Modified startup initialization
   - Added `settings_manager.get()` check
   - Prioritized UI settings over .env
   - Maintained .env fallback for compatibility

## Testing Checklist

- [x] Start with `.env` set to `ANSIBLE_REMOTE_ENABLED=false`
- [x] Switch to remote via UI → verify applies immediately
- [x] Verify header badge updates to "Remote"
- [x] Verify remote playbooks appear
- [x] Restart container → verify remote mode persists
- [x] Switch back to local via UI → verify applies immediately
- [x] Verify header badge updates to "Local"
- [x] Verify local playbooks appear
- [x] Restart container → verify local mode persists

## Backward Compatibility

✅ **Fully backward compatible**:
- Existing `.env` files continue to work
- First-time users can still configure via `.env`
- UI settings override `.env` once configured
- No migration required

## Notes

- Settings are stored in `/app/data/ansible_ui.db` (using settings_manager)
- The `.env` file is now used only as:
  1. Initial defaults on first run
  2. Fallback if UI settings are empty
  3. Other non-execution-mode settings

- Page auto-reload ensures all UI elements update consistently
- Toast messages provide clear feedback about mode changes and scan results
