# RBAC Implementation Status & Next Steps

## ✅ Completed (Phase 1)

### 1. Database Models
- ✅ Created `App` model for application grouping
- ✅ Enhanced `Role` model with:
  - `role_type` (global/app_scoped)
  - `app_id` for app-scoped roles
  - `ui_config` for UI behavior
- ✅ Added `playbook_apps` association table
- ✅ Updated `init_db()` with default roles:
  - super_admin
  - viewer
  - operator
  - playbook_runner
  - admin (legacy)
  - user (legacy)

### 2. Permission System (`app/auth/rbac.py`)
- ✅ Created `Permissions` class with all permission constants
- ✅ Implemented permission checking functions:
  - `has_permission(username, permission)`
  - `has_app_access(username, app_name)`
  - `get_user_permissions(username)`
  - `get_user_apps(username)`
  - `get_user_ui_config(username)`
- ✅ Created FastAPI dependencies:
  - `require_permission(permission)`
  - `require_any_permission(permissions)`
  - `require_app_access(app_name)`
- ✅ Implemented audit logging for permission denials
- ✅ Created role templates (ROLE_TEMPLATES dict)
- ✅ Added `create_app_role()` helper function

### 3. RBAC Management API (`app/api/rbac_api.py`)
- ✅ App management endpoints:
  - `GET /api/rbac/apps` - List apps
  - `POST /api/rbac/apps` - Create app
  - `GET /api/rbac/apps/{app_name}` - Get app details
  - `PUT /api/rbac/apps/{app_name}` - Update app
  - `DELETE /api/rbac/apps/{app_name}` - Delete app
- ✅ Role management endpoints:
  - `GET /api/rbac/roles` - List all roles
  - `GET /api/rbac/roles/templates` - Get role templates
  - `POST /api/rbac/roles/app/{app_name}/create` - Create app roles
- ✅ User role assignment endpoints:
  - `POST /api/rbac/users/assign-roles` - Assign roles to user
  - `GET /api/rbac/users/{username}/permissions` - Get user permissions
  - `GET /api/rbac/me` - Get current user's RBAC info
- ✅ Playbook-app assignment endpoints:
  - `POST /api/rbac/playbooks/assign-app` - Assign playbooks to app
  - `GET /api/rbac/playbooks/{playbook_name}/app` - Get playbook's app

### 4. Integration
- ✅ Registered RBAC router in `main.py`
- ✅ Added `/rbac` page route

---

## ⏳ Remaining Work (Phase 2)

### 1. Apply Permission Checks to Existing Endpoints

**Priority: CRITICAL**

Need to add `Depends(require_permission(...))` to existing endpoints:

#### Playbooks API (`app/api/playbooks.py`)
```python
# Example:
@router.get("/playbooks")
async def list_playbooks(
    username: str = Depends(require_permission(Permissions.PLAYBOOKS_READ))
):
    ...

@router.post("/playbooks")
async def create_playbook(
    username: str = Depends(require_permission(Permissions.PLAYBOOKS_CREATE))
):
    ...

@router.delete("/playbooks/{name}")
async def delete_playbook(
    name: str,
    username: str = Depends(require_permission(Permissions.PLAYBOOKS_DELETE))
):
    ...
```

#### Vault API
- Add `require_permission(Permissions.VAULT_READ)` to read endpoints
- Add `require_permission(Permissions.VAULT_EDIT)` to write endpoints

#### Settings API
- Add `require_permission(Permissions.SETTINGS_READ)` to read endpoints
- Add `require_permission(Permissions.SETTINGS_EDIT)` to write endpoints

#### Users API
- Add `require_permission(Permissions.USERS_READ)` to list/get endpoints
- Add `require_permission(Permissions.USERS_CREATE)` to create endpoint
- Add `require_permission(Permissions.USERS_EDIT)` to update endpoint
- Add `require_permission(Permissions.USERS_DELETE)` to delete endpoint

#### Approvals API
- Add `require_permission(Permissions.APPROVALS_READ)` to read endpoints
- Add `require_permission(Permissions.APPROVALS_MANAGE)` to write endpoints

### 2. App-Level Filtering

**Add to playbook list endpoint:**
```python
@router.get("/playbooks")
async def list_playbooks(
    username: str = Depends(require_permission(Permissions.PLAYBOOKS_READ)),
    db: Session = Depends(get_db_session)
):
    permissions = get_user_permissions(username, db)
    
    # Super admin sees all playbooks
    if Permissions.ALL in permissions:
        playbooks = scanner.get_all_playbooks()
    else:
        # Filter by app access
        user_apps = get_user_apps(username, db)
        all_playbooks = scanner.get_all_playbooks()
        
        # Filter playbooks by app
        filtered = []
        for pb in all_playbooks:
            pb_app = get_playbook_app(pb.name, db)  # Need to implement
            if pb_app and pb_app['name'] in user_apps:
                filtered.append(pb)
        
        playbooks = filtered
    
    return playbooks
```

### 3. Frontend Updates

#### A. Update Base Template (`app/templates/base.html`)

**Add RBAC data to context:**
```javascript
// In <script> block
const userPermissions = {{ user_permissions|tojson }};
const userApps = {{ user_apps|tojson }};
const uiConfig = {{ ui_config|tojson }};
const userRoles = {{ user_roles|tojson }};
```

**Hide navbar for runner roles:**
```html
{% if ui_config.get('show_navbar', True) %}
<!-- Existing navbar code -->
{% else %}
<!-- Minimal header with logo only -->
<nav class="navbar navbar-dark bg-dark">
    <div class="container-fluid">
        <span class="navbar-brand">Ansible Playbook Manager</span>
        <span class="badge bg-secondary">{{ user }}</span>
    </div>
</nav>
{% endif %}
```

**Filter navigation items:**
```html
{% if 'vault:read' in user_permissions or '*' in user_permissions %}
<li class="nav-item">
    <a class="nav-link" href="/vault">Vault</a>
</li>
{% endif %}

{% if 'settings:read' in user_permissions or '*' in user_permissions %}
<li class="nav-item">
    <a class="nav-link" href="/settings">Settings</a>
</li>
{% endif %}

{% if 'users:read' in user_permissions or '*' in user_permissions %}
<li class="nav-item">
    <a class="nav-link" href="/users">Users</a>
</li>
{% endif %}

{% if 'roles:manage' in user_permissions or '*' in user_permissions %}
<li class="nav-item">
    <a class="nav-link" href="/rbac">RBAC</a>
</li>
{% endif %}
```

#### B. Update Template Globals (`app/main.py`)

```python
def _template_globals():
    """Return global context for all templates."""
    from app.auth.rbac import get_user_permissions, get_user_apps, get_user_ui_config
    from sqlalchemy.orm import Session
    
    user = request.session.get("user")
    db = SessionLocal()
    
    try:
        return {
            "user_permissions": list(get_user_permissions(user, db)) if user else [],
            "user_apps": list(get_user_apps(user, db)) if user else [],
            "ui_config": get_user_ui_config(user, db) if user else {},
            "user_roles": get_user_roles(user, db) if user else []
        }
    finally:
        db.close()
```

#### C. Disable Buttons Based on Permissions

**In playbook.html:**
```html
<!-- Edit button -->
{% if 'playbooks:edit' in user_permissions or '*' in user_permissions %}
<button class="btn btn-primary" onclick="editPlaybook()">Edit</button>
{% else %}
<button class="btn btn-primary" disabled title="Permission denied">Edit</button>
{% endif %}

<!-- Delete button -->
{% if 'playbooks:delete' in user_permissions or '*' in user_permissions %}
<button class="btn btn-danger" onclick="deletePlaybook()">Delete</button>
{% else %}
<button class="btn btn-danger" disabled title="Permission denied">Delete</button>
{% endif %}

<!-- Run button -->
{% if 'playbooks:execute' in user_permissions or '*' in user_permissions %}
<button class="btn btn-success" onclick="runPlaybook()">Run</button>
{% else %}
<button class="btn btn-success" disabled title="Permission denied">Run</button>
{% endif %}
```

#### D. Add Role Badges

```html
<!-- In navbar -->
<div class="dropdown">
    <a class="nav-link dropdown-toggle" href="#" role="button" data-bs-toggle="dropdown">
        {{ user }}
        {% for role in user_roles %}
        <span class="badge bg-info ms-1">{{ role }}</span>
        {% endfor %}
    </a>
</div>
```

### 4. Create RBAC Admin UI (`app/templates/rbac.html`)

Need to create a comprehensive admin interface with:

1. **Apps Management Tab**
   - List all apps
   - Create new app
   - Edit app (name, description, icon, color)
   - Assign playbooks to app
   - View app statistics

2. **Roles Management Tab**
   - List all roles (global + app-scoped)
   - View role permissions
   - Create app-scoped roles
   - View users assigned to each role

3. **User Roles Tab**
   - List all users
   - Assign/remove roles from users
   - View user's permissions
   - Test permission checking

4. **Permission Matrix**
   - Visual grid showing which roles have which permissions
   - Quick overview of access levels

### 5. Update Existing Templates for Minimal Mode

**For playbook_runner and app_runner roles:**

- Hide sidebar/navigation
- Show only playbook list
- Single-column layout
- Simplified execution form
- No edit/delete buttons

### 6. Migration Script

Create a script to:
1. Migrate existing users to new RBAC system
2. Assign default app to existing playbooks
3. Convert legacy `is_admin` to `super_admin` role

---

## 📝 Usage Examples

### Assigning Roles via API

```bash
# Create an app
curl -X POST http://localhost:8088/api/rbac/apps \
  -H "Content-Type: application/json" \
  -d '{
    "name": "production",
    "display_name": "Production Environment",
    "description": "Production deployment playbooks",
    "icon": "bi-cloud",
    "color": "danger"
  }'

# Assign playbooks to app
curl -X POST http://localhost:8088/api/rbac/playbooks/assign-app \
  -H "Content-Type: application/json" \
  -d '{
    "playbook_names": ["deploy_prod", "rollback_prod"],
    "app_name": "production"
  }'

# Assign roles to user
curl -X POST http://localhost:8088/api/rbac/users/assign-roles \
  -H "Content-Type: application/json" \
  -d '{
    "username": "john",
    "role_names": ["app_admin:production"]
  }'

# Get user permissions
curl http://localhost:8088/api/rbac/me
```

### Using Permissions in Code

```python
# Require specific permission
@router.get("/sensitive-data")
async def get_sensitive_data(
    username: str = Depends(require_permission(Permissions.VAULT_READ))
):
    return {"data": "sensitive"}

# Require any of multiple permissions
@router.get("/dashboard")
async def get_dashboard(
    username: str = Depends(require_any_permission([
        Permissions.PLAYBOOKS_READ,
        Permissions.HISTORY_READ
    ]))
):
    return {"dashboard": "data"}

# Require app access
@router.get("/app/{app_name}/playbooks")
async def get_app_playbooks(
    app_name: str,
    username: str = Depends(require_app_access())
):
    # app_name is automatically checked
    return {"playbooks": []}

# Manual permission check
if has_permission(username, Permissions.PLAYBOOKS_EDIT):
    # Allow edit
else:
    raise HTTPException(403, "No edit permission")
```

---

## 🔐 Security Considerations

1. **Backend Enforcement is Mandatory**
   - Never rely solely on UI hiding
   - All API endpoints must check permissions
   - Use FastAPI dependencies for consistency

2. **Audit Logging**
   - All permission denials are logged
   - Role assignments are logged
   - App/playbook associations are logged

3. **Default Deny**
   - Users without roles have no permissions
   - Explicit permission grants only

4. **Testing**
   - Test each role type
   - Test app isolation
   - Test permission escalation prevention

---

## 📊 Role Hierarchy

```
super_admin
  └─ Full access to everything

viewer
  └─ Read-only across all apps

operator
  └─ Run playbooks across all apps
  └─ No vault, settings, users access

playbook_runner
  └─ Minimal UI - only playbook execution
  └─ No navigation menu

app_admin:<app_name>
  └─ Full control of specific app's playbooks
  └─ Can run, edit, create within app
  └─ No access to other apps

app_runner:<app_name>
  └─ Minimal UI - only specific app's playbooks
  └─ Can only run, no edit
  └─ No access to other apps
```

---

## 🚀 Next Immediate Steps

1. **Apply permission checks to existing endpoints** (CRITICAL)
2. **Update template globals with RBAC data**
3. **Filter playbook list by app access**
4. **Create rbac.html admin interface**
5. **Test with different role combinations**
6. **Update documentation**

---

## Files Created/Modified

### Created:
- `app/auth/rbac.py` - Permission system
- `app/api/rbac_api.py` - RBAC API endpoints
- `RBAC_IMPLEMENTATION.md` - This file

### Modified:
- `app/auth/models.py` - Added App model, enhanced Role model
- `app/main.py` - Registered RBAC router, added /rbac route

### Still Need to Create:
- `app/templates/rbac.html` - Admin UI
- Migration script for existing users
- Frontend JavaScript for RBAC admin
- Updated base.html with permission checks

---

## Database Schema Changes

Run after restart to create new tables:
```python
from app.auth.models import init_db
init_db()  # Creates apps table, updates roles table
```

The database will now have:
- `apps` table (new)
- `playbook_apps` association table (new)
- `roles` table (enhanced with app_id, role_type, ui_config)
- Existing user_roles, users tables unchanged
