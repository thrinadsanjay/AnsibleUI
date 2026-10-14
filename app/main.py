"""
Ansible Playbook Manager - Main Application.

A FastAPI-based web application for managing and executing Ansible playbooks
through a user-friendly web interface.
"""

import os
import sys
from pathlib import Path
from contextlib import asynccontextmanager

# ---------------------------------------------------------------------------
# Package-path fix: allow running as  python app/main.py  (adds project root
# to sys.path so relative imports resolve correctly without -m).  When run
# via  python -m app.main  this block is a no-op because the package is
# already on the path.
# ---------------------------------------------------------------------------
_file   = Path(__file__).resolve()
_appdir = _file.parent          # …/AnsibleUI/app
_root   = _appdir.parent        # …/AnsibleUI
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from fastapi import FastAPI, Request, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from .config import get_settings
from .core import InventoryParser, PlaybookScanner, PlaybookExecutor, RemoteExecutor, settings_manager
from .core.role_scanner import RoleScanner
from .auth import AuthMiddleware, get_current_user
from .auth.middleware import get_user_context
from .auth.routes import router as auth_router, set_templates
from .auth.keycloak_routes import router as oauth_router, legacy_router as keycloak_legacy_router
from .auth.models import init_db
from .api import playbooks_router, inventory_router, executor_router, settings_router
from .api.schedules import router as schedules_router
from .api.notification import router as notification_router
from .api.users import router as users_router
from .api.roles import router as roles_router, set_scanner as set_role_scanner
from .api.variables import router as variables_router
from .api.inventory_manager import router as inventory_manager_router
from .api.logs import router as logs_router
from .api.insights import router as insights_router
from .api.approvals import router as approvals_router
from .api.license import router as license_router
from .api.vault_ansible import router as vault_router
from .api.connections import router as connections_router
from .api.proxies import router as proxies_router
from .api.packages import router as packages_router
from .api.galaxy import router as galaxy_router
from .api.admin_jobs import router as admin_jobs_router
from .api.credentials import router as credentials_router
from .api.network import router as network_router
from .api.secrets import router as secrets_router
from .core.executor import recover_interrupted_executions
from .core.streaming import begin_shutdown as _end_live_streams


def _install_stream_shutdown_hook() -> None:
    """
    uvicorn waits for all open connections before it exits; live SSE streams
    (execution console, pip/galaxy logs) never close on their own, so a restart
    would hang until the process is killed. End them as soon as SIGTERM/SIGINT
    arrives. uvicorn binds ``Server.handle_exit`` after importing the app, so
    patching it here takes effect.
    """
    try:
        import uvicorn.server
    except ImportError:
        return
    original = getattr(uvicorn.server.Server, "handle_exit", None)
    if original is None or getattr(original, "_ends_live_streams", False):
        return

    def handle_exit(self, sig, frame):
        _end_live_streams()
        return original(self, sig, frame)

    handle_exit._ends_live_streams = True
    uvicorn.server.Server.handle_exit = handle_exit


_install_stream_shutdown_hook()
from .api.playbooks import set_scanner
from .core.playbook_mapping_sync import sync_scanned_playbook_mappings
from .api.inventory import set_parser
from .api.executor import set_executor
from .core.licensing import LicenseManager, FEATURE_LABELS, ALL_FEATURES
from .core.ansible_vault import set_vault_remote_executor


# Get the application directory
APP_DIR = Path(__file__).parent

# Global instances
scanner: PlaybookScanner = None
role_scanner: RoleScanner = None
parser: InventoryParser = None
executor: PlaybookExecutor = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager for startup/shutdown events."""
    global scanner, role_scanner, parser, executor
    
    settings = get_settings()

    # ── License validation ────────────────────────────────────────────────────
    lm = LicenseManager.get()
    lm.load()
    app.state.license_manager = lm
    print(f"License: {lm.status.message}")

    # Initialize database
    print("Initializing database...")
    init_db()
    print("Database initialized with default roles")

    # SSH known_hosts lives in the data volume (config/ansible.cfg: trust on first use, survives re-created containers)
    try:
        _ssh_dir = Path(os.environ.get("DB_DIR", "./data")).resolve() / "ssh"
        _ssh_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(_ssh_dir, 0o700)
    except OSError as exc:
        print(f"Could not prepare {_ssh_dir}: {exc}")

    # Python packages installed from Settings live in the data volume (survive re-created containers)
    try:
        from .core import ansible_env as _aenv
        print(f"Persistent Python packages: {_aenv.enable_persistent_packages()}")
    except Exception as exc:
        print(f"Could not enable persistent Python packages: {exc}")

    # Runs that were active when the server stopped can no longer be followed
    interrupted = recover_interrupted_executions()
    if interrupted:
        print(f"Marked {interrupted} interrupted execution(s) as terminated")

    # DNS settings kept from Settings → Network & DNS (Docker / Proxmox rebuild resolv.conf)
    try:
        from .core import dns_config
        dns_status = dns_config.reapply_saved()
        if dns_status:
            print(dns_status)
    except Exception as exc:          # never block start-up on this
        print(f"Could not re-apply kept DNS settings: {exc}")
    
    # Load settings from settings_manager (database) first, fall back to .env
    ui_settings = settings_manager.get()
    
    # If remote mode with a saved connection, sync jump host settings from database
    if ui_settings.execution_mode == "remote" and ui_settings.remote_connection_id:
        from .auth.models import SavedConnection, SavedProxy, SessionLocal
        with SessionLocal() as session:
            conn = session.query(SavedConnection).filter_by(id=ui_settings.remote_connection_id).first()
            if conn:
                print(f"[Startup] Syncing remote connection ID {ui_settings.remote_connection_id} with jump host settings")
                proxy = None
                if conn.proxy_id:
                    proxy = session.query(SavedProxy).filter_by(id=conn.proxy_id).first()

                manual_jump_host = (conn.jump_host or "").strip()
                jump_host = manual_jump_host or (proxy.host if proxy else "")

                ui_settings.remote_use_jump_host = bool(conn.use_jump_host or jump_host)
                ui_settings.remote_jump_host = jump_host
                ui_settings.remote_jump_port = conn.jump_port or (proxy.port if proxy else 22) or 22
                ui_settings.remote_jump_user = conn.jump_user or (proxy.username if proxy else "") or ""
                ui_settings.remote_jump_auth_type = conn.jump_auth_type or (proxy.auth_type if proxy else "key") or "key"
                ui_settings.remote_jump_key_path = conn.jump_key_path or (proxy.key_path if proxy else "") or ""
                ui_settings.remote_jump_key_content = conn.jump_key_content or (proxy.key_content if proxy else "") or ""
                ui_settings.remote_jump_password = conn.jump_password or (proxy.password if proxy else "") or ""
    
    # Determine if remote mode is enabled
    # Priority: UI settings (database) > .env file
    is_remote_mode = False
    remote_host = None
    
    if ui_settings.execution_mode == "remote" and ui_settings.remote_host:
        # User has configured remote mode via UI
        is_remote_mode = True
        remote_host = ui_settings.remote_host
        print(f"Using settings from database: REMOTE mode ({remote_host})")
    elif settings.ansible_remote_enabled and settings.ansible_remote_host:
        # Fallback to .env for backward compatibility (first-time setup)
        is_remote_mode = True
        remote_host = settings.ansible_remote_host
        print(f"Using settings from .env: REMOTE mode ({remote_host})")
    else:
        print("Using LOCAL mode")
    
    # Initialize executor first (needed for remote scanning)
    remote_exec = None
    if is_remote_mode:
        print(f"Configuring REMOTE Ansible execution on: {remote_host}")
        try:
            # Use UI settings if available, otherwise fall back to .env
            if ui_settings.execution_mode == "remote":
                remote_exec = RemoteExecutor(
                    host=ui_settings.remote_host,
                    port=ui_settings.remote_port or 22,
                    username=ui_settings.remote_user,
                    key_file=ui_settings.remote_key_path or None,
                    password=ui_settings.remote_password or None,
                    use_jump_host=ui_settings.remote_use_jump_host,
                    jump_host=ui_settings.remote_jump_host or None,
                    jump_port=ui_settings.remote_jump_port or 22,
                    jump_user=ui_settings.remote_jump_user or None,
                    jump_auth_type=ui_settings.remote_jump_auth_type or "key",
                    jump_key_file=ui_settings.remote_jump_key_path or None,
                    jump_key_content=ui_settings.remote_jump_key_content or None,
                    jump_password=ui_settings.remote_jump_password or None,
                    remote_base_path=ui_settings.remote_base_path or settings.ansible_remote_base_path,
                    timeout=ui_settings.ansible_timeout or settings.ansible_timeout,
                    # Pass directory structure settings
                    playbooks_dir=ui_settings.remote_playbooks_dir or "playbooks",
                    roles_dir=ui_settings.remote_roles_dir or "roles",
                    inventory_file=ui_settings.remote_inventory_file or "inventory/inventory.ini",
                    group_vars_file=ui_settings.remote_group_vars_file or "vars/group_vars.yml",
                )
            else:
                # Fallback to .env settings
                remote_exec = RemoteExecutor(
                    host=settings.ansible_remote_host,
                    port=settings.ansible_remote_port,
                    username=settings.ansible_remote_user,
                    key_file=settings.ansible_remote_key_file or None,
                    password=settings.ansible_remote_password or None,
                    remote_base_path=settings.ansible_remote_base_path,
                    timeout=settings.ansible_timeout,
                    # Pass directory structure settings
                    playbooks_dir=settings.playbooks_dir,
                    roles_dir=settings.roles_dir,
                    inventory_file=settings.inventory_file,
                    group_vars_file=settings.group_vars_file,
                )
            # Test connection
            conn_test = remote_exec.test_connection()
            if conn_test["status"] == "connected":
                print(f"Remote Ansible server connected: {conn_test.get('ansible_version', 'unknown')}")
                executor = remote_exec
            else:
                print(f"Warning: Remote connection test failed: {conn_test.get('error', 'unknown error')}")
                print("Falling back to local execution...")
                remote_exec = None
                executor = PlaybookExecutor(
                    playbooks_dir=settings.playbooks_path,
                    inventory_path=settings.inventory_path,
                    timeout=settings.ansible_timeout
                )
        except ImportError as e:
            print(f"Warning: Remote execution unavailable ({e}). Using local execution.")
            remote_exec = None
            executor = PlaybookExecutor(
                playbooks_dir=settings.playbooks_path,
                inventory_path=settings.inventory_path,
                timeout=settings.ansible_timeout
            )
    else:
        print("Configuring LOCAL Ansible execution")
        executor = PlaybookExecutor(
            playbooks_dir=settings.playbooks_path,
            inventory_path=settings.inventory_path,
            timeout=settings.ansible_timeout
        )
    
    # Initialize playbook scanner (local or remote)
    if remote_exec:
        print(f"Scanning REMOTE playbooks: {remote_exec.playbooks_path}")
        scanner = PlaybookScanner(settings.playbooks_path, remote_executor=remote_exec)
    else:
        print(f"Scanning LOCAL playbooks: {settings.playbooks_path}")
        scanner = PlaybookScanner(settings.playbooks_path)
    set_scanner(scanner)
    print(f"Found {len(scanner.playbooks)} playbooks")
    try:
        mapping_sync = sync_scanned_playbook_mappings(scanner)
        print(f"Playbook mapping sync: {mapping_sync}")
    except Exception as e:
        print(f"Warning: playbook mapping sync failed: {e}")
    
    # Initialize role scanner (local or remote)
    if remote_exec:
        print(f"Scanning REMOTE roles: {remote_exec.roles_path}")
        role_scanner = RoleScanner(settings.roles_path, remote_executor=remote_exec)
    else:
        print(f"Scanning LOCAL roles: {settings.roles_path}")
        role_scanner = RoleScanner(settings.roles_path)
    set_role_scanner(role_scanner)
    print(f"Found {len(role_scanner.roles)} roles")
    
    # Initialize inventory parser (local or remote)
    if remote_exec:
        print(f"Parsing REMOTE inventory: {remote_exec.inventory_path}")
        parser = InventoryParser(settings.inventory_path, remote_executor=remote_exec)
        set_parser(parser)
        print(f"Found {len(parser.hosts)} hosts and {len(parser.groups)} groups")
    else:
        try:
            print(f"Parsing LOCAL inventory: {settings.inventory_path}")
            parser = InventoryParser(settings.inventory_path)
            set_parser(parser)
            print(f"Found {len(parser.hosts)} hosts and {len(parser.groups)} groups")
        except FileNotFoundError:
            print(f"Warning: Inventory file not found at {settings.inventory_path}")
            print("Creating empty inventory...")
            # Create default inventory file with localhost properly configured
            settings.inventory_path.parent.mkdir(parents=True, exist_ok=True)
            settings.inventory_path.write_text(
                "# Ansible Inventory\n"
                "[all]\n"
                "localhost ansible_connection=local\n"
            )
            parser = InventoryParser(settings.inventory_path)
            set_parser(parser)
    
    set_executor(executor)
    # Also inject into schedules so scheduled jobs can call the executor
    from .api.schedules import set_executor as set_schedule_executor
    set_schedule_executor(executor)
    from .api.approvals import set_executor as set_approvals_executor
    set_approvals_executor(executor)
    print("Executor initialized")
    
    # Initialize vault manager with remote executor if available
    if remote_exec:
        set_vault_remote_executor(remote_exec)
        print(f"Vault manager configured for REMOTE: {remote_exec.remote_base_path}/vaults")
    else:
        print(f"Vault manager configured for LOCAL: {settings.base_dir}/vaults")
    
    print("Application startup complete!")
    
    yield
    
    # Cleanup on shutdown
    print("Application shutting down...")


# Create FastAPI application
app = FastAPI(
    title="Ansible Playbook Manager",
    description="Web-based interface for managing and executing Ansible playbooks",
    version="1.0.0",
    lifespan=lifespan
)

# Setup templates
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
set_templates(templates)

# Expose globals for Jinja2 templates
_demo_mode      = os.environ.get("DEMO_MODE",       "false").lower() in ("1", "true", "yes")

def _template_globals() -> dict:
    """Return template globals on every render."""
    current_settings = settings_manager.get()
    return {
        # License - always Pro (licensing disabled)
        "license_type":    "pro",
        "license_is_pro":  True,
        "license_status":  {"valid": True, "message": "All Features Enabled"},
        "is_feature":      lambda f: True,  # All features enabled
        "demo_mode":       _demo_mode,
        "show_pro_tools":  True,  # All tools visible
        "NORMAL_FEATURES": ALL_FEATURES,
        "PRO_FEATURES":    ALL_FEATURES,
        "FEATURE_LABELS":  FEATURE_LABELS,
        # Execution mode
        "is_remote_mode":  current_settings.execution_mode == "remote",
        "execution_mode":  current_settings.execution_mode,
        "remote_host":     current_settings.remote_host if current_settings.execution_mode == "remote" else None,
    }

# Patch templates to auto-inject globals on every render
_original_response = templates.TemplateResponse.__func__ if hasattr(templates.TemplateResponse, '__func__') else None

class _GlobalTemplates(templates.__class__):
    def TemplateResponse(self, *args, **kwargs):  # type: ignore[override]
        # args[1] is the context dict when called positionally
        if args and isinstance(args[-1], dict):
            lst = list(args)
            lst[-1] = {**_template_globals(), **lst[-1]}
            args = tuple(lst)
        elif "context" in kwargs:
            kwargs["context"] = {**_template_globals(), **kwargs["context"]}
        return super().TemplateResponse(*args, **kwargs)

templates.__class__ = _GlobalTemplates

# Mount static files
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

# Add middleware (NOTE: Middleware executes in REVERSE order of addition)
# AuthMiddleware needs session, so add it FIRST, then SessionMiddleware
settings = get_settings()
app.add_middleware(AuthMiddleware)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key)

# Include routers
app.include_router(auth_router)
app.include_router(oauth_router)
app.include_router(keycloak_legacy_router)
app.include_router(playbooks_router)
app.include_router(inventory_router)
app.include_router(executor_router)
app.include_router(settings_router)

app.include_router(users_router)
app.include_router(roles_router)
app.include_router(variables_router)
app.include_router(inventory_manager_router)
app.include_router(schedules_router)
app.include_router(notification_router)
app.include_router(logs_router)
app.include_router(insights_router)
app.include_router(approvals_router)
app.include_router(license_router)
app.include_router(vault_router)
app.include_router(connections_router)
app.include_router(proxies_router)
app.include_router(packages_router)
app.include_router(galaxy_router)
app.include_router(admin_jobs_router)
app.include_router(credentials_router)
app.include_router(network_router)
app.include_router(secrets_router)

# RBAC router
from app.api.rbac_api import router as rbac_router
app.include_router(rbac_router)

# Access Control router (unified Groups, Users, Roles)
from app.api.access_control import router as access_control_router
app.include_router(access_control_router)


# ============================================================================
# Web Routes
# ============================================================================

@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, user: str = Depends(get_current_user)):
    """Render the main dashboard."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/dashboard.html",
        {
            "request": request,
            "user": user,
            "user_context": user_context,
            "active_page": "dashboard"
        }
    )


@app.get("/playbook/{name}", response_class=HTMLResponse)
async def playbook_page(
    request: Request,
    name: str,
    user: str = Depends(get_current_user)
):
    """Render the playbook execution page."""
    global scanner
    
    playbook = scanner.get_playbook(name) if scanner else None
    
    if not playbook:
        return RedirectResponse(url="/", status_code=302)
    
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/playbook.html",
        {
            "request": request,
            "user": user,
            "user_context": user_context,
            "playbook": playbook.to_dict(),
            "active_page": "playbook",
            "active_item": name
        }
    )


@app.get("/role/{name}", response_class=HTMLResponse)
async def role_page(
    request: Request,
    name: str,
    user: str = Depends(get_current_user)
):
    """Render the role detail page."""
    global role_scanner
    
    role = role_scanner.get_role(name) if role_scanner else None
    
    if not role:
        return RedirectResponse(url="/", status_code=302)
    
    return templates.TemplateResponse(
        "pages/role.html",
        {
            "request": request,
            "user": user,
            "role": role.to_dict(),
            "active_page": "role",
            "active_item": name
        }
    )


@app.get("/history", response_class=HTMLResponse)
async def history_page(request: Request, user: str = Depends(get_current_user)):
    """Render the execution history page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/history.html",
        {
            "request": request,
            "user": user,
            "user_context": user_context,
            "active_page": "history"
        }
    )


@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, user: str = Depends(get_current_user)):
    """Render the settings page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/settings.html",
        {
            "request": request,
            "user": user,
            "user_context": user_context,
            "active_page": "settings"
        }
    )


@app.get("/users", response_class=HTMLResponse)
async def users_page(request: Request, user: str = Depends(get_current_user)):
    """Render the user management page."""
    return templates.TemplateResponse(
        "pages/users.html",
        {
            "request": request,
            "user": user,
            "active_page": "users"
        }
    )


@app.get("/access-control", response_class=HTMLResponse)
async def access_control_page(request: Request, user: str = Depends(get_current_user)):
    """Render the unified Access Control management page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/access_control.html",
        {
            "request": request,
            "user": user,
            "user_context": user_context,
            "active_page": "access_control"
        }
    )


@app.get("/rbac", response_class=HTMLResponse)
async def rbac_page(request: Request, user: str = Depends(get_current_user)):
    """Render the RBAC management page."""
    return templates.TemplateResponse(
        "pages/rbac.html",
        {
            "request": request,
            "user": user,
            "active_page": "rbac"
        }
    )


@app.get("/roles", response_class=HTMLResponse)
async def roles_page(request: Request, user: str = Depends(get_current_user)):
    """Render the Ansible roles listing page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/roles_page.html",
        {
            "request": request,
            "user": user,
            "user_context": user_context,
            "active_page": "roles"
        }
    )


@app.get("/variables", response_class=HTMLResponse)
async def variables_page(request: Request, user: str = Depends(get_current_user)):
    """Render the global variables management page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/variables.html",
        {
            "request": request,
            "user": user,
            "user_context": user_context,
            "active_page": "variables"
        }
    )


@app.get("/inventory", response_class=HTMLResponse)
async def inventory_page(request: Request, user: str = Depends(get_current_user)):
    """Render the inventory management page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/inventory.html",
        {
            "request": request,
            "user": user,
            "user_context": user_context,
            "active_page": "inventory"
        }
    )


@app.get("/schedules", response_class=HTMLResponse)
async def schedules_page(request: Request, user: str = Depends(get_current_user)):
    """Render the schedules page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/schedules.html",
        {"request": request, "user": user, "user_context": user_context, "active_page": "schedules"}
    )


@app.get("/notifications", response_class=HTMLResponse)
async def notifications_page(request: Request, user: str = Depends(get_current_user)):
    """Render the notifications settings page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/notifications.html",
        {"request": request, "user": user, "user_context": user_context, "active_page": "notifications"}
    )


@app.get("/approvals", response_class=HTMLResponse)
async def approvals_page(request: Request, user: str = Depends(get_current_user)):
    """Render the approvals management page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/approvals.html",
        {"request": request, "user": user, "user_context": user_context, "active_page": "approvals"}
    )


@app.get("/vault", response_class=HTMLResponse)
async def vault_page(request: Request, user: str = Depends(get_current_user)):
    """Render the vault management page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/vault.html",
        {"request": request, "user": user, "user_context": user_context, "active_page": "vault"}
    )


@app.get("/profile", response_class=HTMLResponse)
@app.get("/profile/", response_class=HTMLResponse)
async def profile_page(request: Request, user: str = Depends(get_current_user)):
    """Render the current user profile page."""
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "pages/profile.html",
        {"request": request, "user": user, "user_context": user_context, "active_page": "profile"}
    )


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "playbooks_loaded": len(scanner.playbooks) if scanner else 0,
        "hosts_loaded": len(parser.hosts) if parser else 0
    }


# ============================================================================
# Error Handlers
# ============================================================================

@app.exception_handler(404)
async def not_found_handler(request: Request, exc):
    """Handle 404 errors."""
    current_user = getattr(request.state, "user", "")
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "error.html" if (APP_DIR / "templates" / "error.html").exists() else "pages/dashboard.html",
        {
            "request": request,
            "user": current_user,
            "user_context": user_context,
            "active_page": "",
            "error": "Page not found",
            "status_code": 404
        },
        status_code=404
    )


@app.exception_handler(500)
async def server_error_handler(request: Request, exc):
    """Handle 500 errors."""
    current_user = getattr(request.state, "user", "")
    user_context = get_user_context(request)
    return templates.TemplateResponse(
        "error.html" if (APP_DIR / "templates" / "error.html").exists() else "pages/dashboard.html",
        {
            "request": request,
            "user": current_user,
            "user_context": user_context,
            "active_page": "",
            "error": "Internal server error",
            "status_code": 500
        },
        status_code=500
    )


# ============================================================================
# Entry Point
# ============================================================================

def main():
    """Start the application.

    Run directly:  python app/main.py
    Uvicorn auto-reloads whenever any file inside app/ changes.
    All server configuration lives here — nothing in the service file or
    startup scripts needs to change when you adjust port / log level.
    """
    import uvicorn

    settings = get_settings()

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8888,
        reload=True,
        reload_dirs=[str(APP_DIR)],   # watch only app/ — ignores venv/logs/etc.
        log_level="debug" if settings.debug else "info",
    )


if __name__ == "__main__":
    main()
