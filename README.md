# Ansible Playbook Manager

A full-stack web application for managing and executing Ansible playbooks through a user-friendly web interface. Built with FastAPI (backend) and Jinja2/HTML + Bootstrap (frontend).

## Latest Updates (October 2026)

**Playbook page**
- New two-column workspace: **Variables** on the left (about 75%, scrolls on its own); **Run Settings** and **Execution Options** on the right, with **Execute** and **Schedule** always in view.
- **Targets** has no default and is required: every run (and schedule) must choose Localhost, All hosts, a group or specific hosts. Choosing *Host group…* or *Specific hosts…* without picking one is also refused, because it would otherwise run on every host.
- **Inventory** picks the source first (*Playbook* or *Master*) and then the inventory file, on one line. There is no file browsing: the server finds the INI/YAML files that actually contain an inventory and lists them with their host counts. Only discovered files can be chosen, for runs and for schedules.
- **Targets**: choosing *Host group…* or *Specific hosts…* opens a floating picker under the Targets row, with a search box and each host's user, address and SSH/WinRM/Local type. The pencil button reopens it. Hover the ⓘ next to *Targets* to see the selected hosts with address, user, port and connection type. Only these connection keys are read from the inventory, `group_vars` and `host_vars`; passwords and keys are never sent to the browser, and vault-encrypted files are skipped.
- A line under the inventory row shows which folder the chosen file is in, e.g. `playbooks/oci_deploy_instance/inventory.ini` or `inventory/hosts.yml`.
- **Operation Mode** has its own bar above the variables, shown as segmented buttons. Fields can be tied to one or more modes, so only the fields that matter for the selected mode are shown.
- The variables form is grouped into collapsible sections, with consistent widths, a filter box, required/missing counters and help on hover. Passwords and secret keys are always masked.
- A floating **execution console** shows live output (SSE, resumes after reconnects), with auto-scroll, *jump to latest*, minimise, cancel and log download.
  - Several runs at once appear as tabs. Runs you start in another browser tab or page are added within about 15 seconds.
  - Minimised consoles (playbook runs and the pip / Galaxy operation log) collapse into one **task bubble** in the bottom-right corner. Its badge shows the number of running tasks, and clicking it lists them, or opens the task directly when there is only one.

**Inventory Manager** (`/inventory`)
- **Layout:** group tree on the left (about a third of the width) and details on the right.
  - Group details have tabs for Hosts, Group Variables, Child Groups and Summary.
  - Host details have tabs for Overview, Host Variables and Groups.
  - An editor below shows either the selected item's lines (Visual Editor) or the whole file (Raw INI / YAML), with line numbers, syntax highlighting, error markers and a full-screen mode.
- **Operations:** create, rename, duplicate and delete groups; create, edit, duplicate and delete hosts; assign hosts to groups; edit group and host variables; bulk remove, assign and delete; Import / Upload; Export / Download; Sync; switch between the master and per-playbook inventories, or create and delete a playbook inventory.
- **Safe editing:**
  - Edits change only the affected lines, so comments and ordering are kept.
  - The tree and the Raw editor stay in sync while you type.
  - Syntax is checked in the browser and again on the server before saving.
  - Each save sends the version it started from; if the file changed in the meantime, the server refuses it (HTTP 409) and you can reload or explicitly overwrite.
  - Every save is backed up to `.backups/`.
  - Deleting a group or host that a playbook names in `hosts:` requires typing its name.
- **Secrets:** secret-looking variables are masked in forms and in the Visual Editor.
- **Status:** host status is shown as *Unknown* because it has not been tested from the UI.
- **YAML inventories** can be viewed and edited in Raw YAML; the tree is read-only for them.

**Form Builder (Schema Builder)**
- A list-and-editor layout covering Basics, Value, Help, Layout (group, width, required, advanced) and Visibility rules.
- **Show in Operation Mode** chips per field, plus rules with the `is`, `is not`, `is one of` and `is none of` operators.
- **Display names for options:** the small *Display names* switch on a select field lets each option show a friendly name (e.g. *Oracle Linux 9.8*) while the playbook still receives the value (e.g. the OCI image OCID). *Paste a list…* adds many at once, one per line: `Name = value`, tab, `|` or `,`; an OCID on the left is detected and swapped. Saved as `options: [{value: …, label: …}]`.
- Saving keeps every schema key the builder does not edit (`metadata`, `ai_configuration`, uploads and so on).

**Settings (admin)**: new **Python Packages**, **Roles & Collections**, **Credentials & Files** (with an OCI setup wizard) and **Network & DNS** tabs. Network & DNS sets the container's DNS servers, search domains and resolver options; changes are tested, backed up and audited, and a floating **Operation log** window for installs. See [docs/ADMIN_FEATURES.md](docs/ADMIN_FEATURES.md).

**Everywhere**
- All notifications pop up under the navbar bell, and the bell keeps a history that shows which playbook or page each one came from.
- Redesigned light and dark themes that keep the brand red.
- Secrets are redacted from logs, history, API responses and live output.

### Earlier (May 2026)

- Centralized color and theme variables in `app/static/css/core/themes.css` with light and dark mode token groups.
- Refactored shared layout into HTML partials for navbar, header, and footer in `app/templates/components/layout/`.
- Added a reusable application footer to the base layout.
- Completed Playbook page componentization using include-based partials in `app/templates/components/playbook/`.
- Reorganized templates and styles into subfolders (`pages/`, `auth/`, `components/`, `core/`, `pages/`).

## Features

- 🔐 **Secure Authentication**: Session-based authentication with bcrypt password hashing
- 🔑 **Keycloak SSO**: Optional integration with Keycloak for Single Sign-On
- 👥 **User Management**: Create and manage local users with role-based access
- 📚 **Dynamic Playbook Discovery**: Automatically scans and lists available playbooks
- 🎛️ **Dynamic Form Generation**: Generate input forms based on `ui_schema.yml` definitions
- 🖥️ **Inventory Management**: Parse and display hosts and groups; discover per-playbook INI/YAML inventories
- ▶️ **Playbook Execution**: Execute playbooks with custom variables and target selection
- 🌐 **Remote Execution**: Execute playbooks on remote Ansible control nodes via SSH
- 📊 **Execution History**: Track and view past playbook executions
- 📡 **Live Output**: Floating execution console with streaming logs and cancel
- 🧩 **Admin Tools**: Manage pip packages, Galaxy roles/collections and credential files from the UI
- 🎨 **Modern UI**: Clean, responsive dashboard with Bootstrap 5, light and dark themes

## Project Structure

```
AnsibleUI/
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI application entry point
│   ├── config.py            # Configuration management
│   ├── auth/                # Authentication module
│   │   ├── __init__.py
│   │   ├── middleware.py    # Auth middleware
│   │   ├── routes.py        # Login/logout routes
│   │   └── utils.py         # Password hashing, session management
│   ├── api/                 # API endpoints
│   │   ├── __init__.py
│   │   ├── executor.py      # Playbook execution API
│   │   ├── inventory.py     # Inventory API
│   │   └── playbooks.py     # Playbooks API
│   ├── core/                # Core modules
│   │   ├── __init__.py
│   │   ├── executor.py      # Playbook executor
│   │   ├── inventory_parser.py  # Inventory file parser
│   │   └── playbook_scanner.py  # Playbook directory scanner
│   ├── static/              # Static assets
│   │   ├── css/
│   │   │   ├── core/
│   │   │   │   ├── themes.css
│   │   │   │   └── layout.css
│   │   │   └── pages/
│   │   │       └── playbook.css
│   │   └── js/
│   │       ├── main.js
│   │       ├── playbook.js
│   │       ├── playbook-metadata.js
│   │       └── schema-builder.js
│   └── templates/           # Jinja2 templates
│       ├── base.html
│       ├── pages/
│       ├── auth/
│       └── components/
├── playbooks/               # Ansible playbooks directory
│   ├── inventory.ini        # Inventory file
│   ├── vars/
│   │   └── group_vars.yml
│   └── <playbook_name>/     # Each subdirectory is a playbook
│       ├── main.yml         # Main playbook entry
│       └── ui_schema.yml    # UI form schema (optional)
├── .env                     # Environment variables
├── .env.example             # Example environment file
├── requirements.txt         # Python dependencies
└── README.md
```

## Installation

### Prerequisites

- Python 3.9+
- Ansible installed on the system
- pip package manager

### Setup

1. **Clone or navigate to the project directory**:
   ```bash
   cd AnsibleUI
   ```

2. **Create a virtual environment**:
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

4. **Configure environment variables**:
   ```bash
   cp .env.example .env
   # Edit .env with your settings
   ```

5. **Generate a new admin password hash** (optional):
   ```python
   from passlib.context import CryptContext
   pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
   print(pwd_context.hash("your-new-password"))
   ```

6. **Run the application**:
   ```bash
   # Development mode
   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
   
   # Or using the built-in runner
   python -m app.main
   ```

7. **Access the application**:
   Open http://localhost:8000 in your browser.
   
   Default credentials:
   - Username: `admin`
   - Password: `admin123`

## Configuration

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `APP_NAME` | Application name | Ansible Playbook Manager |
| `DEBUG` | Enable debug mode | false |
| `SECRET_KEY` | Secret key for sessions | (required) |
| `PLAYBOOKS_DIR` | Path to playbooks directory | ./playbooks |
| `INVENTORY_FILE` | Path to inventory file | ./playbooks/inventory.ini |
| `GROUP_VARS_FILE` | Path to group vars file | ./playbooks/vars/group_vars.yml |
| `SESSION_EXPIRE_MINUTES` | Session timeout in minutes | 60 |
| `ADMIN_USERNAME` | Default admin username | admin |
| `ADMIN_PASSWORD_HASH` | Bcrypt hash of admin password | (required) |
| `ANSIBLE_TIMEOUT` | Playbook execution timeout | 300 |

### Keycloak SSO Configuration

To enable Keycloak Single Sign-On:

1. **Create a client in Keycloak**:
   - Navigate to your Keycloak realm
   - Create a new client (e.g., `ansible-ui`)
   - Set "Client authentication" to ON (confidential)
   - Add valid redirect URI: `http://your-app-url/auth/keycloak/callback`

2. **Configure environment variables**:
   ```bash
   KEYCLOAK_ENABLED=true
   KEYCLOAK_SERVER_URL=https://keycloak.example.com
   KEYCLOAK_REALM=master
   KEYCLOAK_CLIENT_ID=ansible-ui
   KEYCLOAK_CLIENT_SECRET=your-client-secret
   ```

3. **Or configure via Settings page**:
   - Navigate to Settings → Keycloak SSO Settings
   - Enable Keycloak and fill in the configuration
   - Test connection and save

Users can then login with either local credentials or Keycloak SSO.

## Creating Playbooks

### Playbook Structure

Each playbook should be in its own subdirectory under `playbooks/`:

```
playbooks/
└── my_playbook/
    ├── main.yml         # Main playbook (required)
    ├── ui_schema.yml    # UI form definition (optional)
    └── other_tasks.yml  # Additional playbook files
```

### UI Schema Definition

Create a `ui_schema.yml` file to define the form fields for your playbook:

```yaml
description: "Description of what this playbook does"

fields:
  - name: variable_name
    type: text           # text, number, select, checkbox, textarea
    label: "Display Label"
    required: true
    default: "default value"
    placeholder: "Placeholder text"
    description: "Help text for the field"
    options:             # Only for select type
      - option1
      - option2

actions:                 # Optional quick action buttons
  - name: action_name
    label: "Button Label"
    playbook_file: specific_playbook.yml
    icon: play-fill      # Bootstrap icon name
    confirm: true
    confirm_message: "Are you sure?"
```

### Supported Field Types

| Type | Description |
|------|-------------|
| `text` | Single-line text input |
| `number` | Numeric input (rendered narrow) |
| `select` | Dropdown selection (requires `options`) |
| `checkbox` | On/off toggle |
| `textarea` | Multi-line text input |
| `password` | Masked input, never echoed back; redacted in logs and history. A **Type / Vault** switch lets users pick a secret from an Ansible vault instead; it is decrypted on the server at run time. |
| `vault` | Pick a vault and secret key at run time |
| `public_key` | SSH / PEM public key: **Saved** (from Credentials & Files), **Upload** or **Paste**. The playbook gets the key text, or a file path with `key_format: path`. |
| `private_key` | Private key: Saved, Upload or Paste. By default the playbook gets the path of a 0600 temp file that is deleted after the run; `key_format: content` passes the text instead. Saved private keys never reach the browser. |

### Keys and passwords at run time

The browser sends key and password fields as references (`secret_refs` in `POST /api/execute/async`); the server resolves them:

```json
"secret_refs": {
  "ssh_key_file": {"source": "store",  "id": "app:keys/id_ed25519"},
  "ssh_pub":      {"source": "inline", "content": "ssh-ed25519 AAAA… me@host"},
  "db_password":  {"source": "vault",  "vault": "prod", "key": "db_password", "password": "…"}
}
```

- **Saved keys:** any non-guest user can list them by name, type and fingerprint (`GET /api/secrets/keys`). Only public keys can be read back.
- **Masking:** resolved private keys and passwords are masked in history, status logs, the run log and live output, whatever the variable is called.
- **Schedules:** they can only use saved keys. Vault passwords and pasted keys are never stored in a schedule.

### Layout, help and visibility

Every field also accepts these optional keys (all of them can be edited in the Form Builder):

```yaml
fields:
  - name: operation_mode          # a select with this name becomes the Operation Mode bar
    type: select
    label: Operation Mode
    required: true
    options: [create, update, delete]
    default: create

  - name: image_id                # options with display names: the run form shows the label,
    type: select                  # the playbook receives the value
    options:
      - {value: "ocid1.image.oc1.ap-hyderabad-1.aaaa…", label: "Oracle Linux 9.8"}
      - {value: "ocid1.image.oc1.ap-hyderabad-1.bbbb…", label: "Ubuntu 24.04"}

  - name: shape
    type: text
    label: Shape
    help_text: "Shown when hovering the (i) icon"
    group: Compute                # section in the run form (default: Features / Settings / Options);
                                  # advanced fields with a group get sub-headings inside Advanced
    field_width: small            # small | medium | large
    dependencies:                 # show/hide rules; all "show" rules must match, any matching "hide" rule hides
      - action: show              # show | hide
        source_field: operation_mode
        operator: in              # equals | not_equals | in | not_in
        value: [create, update]   # a list for in / not_in

metadata:
  group_order: [Compute, Networking]   # optional order of the sections
  mode_field: operation_mode           # optional; defaults to "operation_mode"
```

**Operation Mode.** When the schema has a select named `operation_mode` (or the field named in `metadata.mode_field`), the run form shows it as a separate bar of segmented buttons above all other variables, and the field is not repeated in the sections. Fields with a `show` rule on the mode only appear in the matching modes. Hidden fields are not sent to the playbook. In the Form Builder, open a field and use **Visibility rules → Show in Operation Mode** to tick the modes. Ticking every mode (or none) removes the rule.

### Inventory files

The **Inventory** row in Run Settings has two parts:

1. **Source**: *Playbook* (files inside the playbook directory) or *Master* (files next to the configured master inventory). *Playbook* is preselected when the playbook has its own inventory.
2. **File**: the inventory files found in that source. The list contains only files that parse as an INI inventory (`[group]` sections or host lines) or a YAML inventory (`all:` / groups with `hosts` / `children`). Detection rules:
   - The playbook directory and one level of sub-folders are scanned.
   - Hidden and `_`-prefixed entries, role folders (`roles`, `tasks`, `group_vars`, …), playbooks, `vars.yml`, `ui_schema.yml` and `requirements.yml` are skipped.

`inventory.ini`, `inventory.yml` or `hosts` is preferred as the default. The chosen file is sent as `inventory_file`, a path relative to the source. The server only accepts a file that it discovered itself, so a request can never point Ansible at an arbitrary path. An unknown file fails the run before Ansible starts.

## API Endpoints

### Authentication
- `POST /login` - User login
- `GET /logout` - User logout
- `GET /auth/keycloak/login` - Initiate Keycloak SSO login
- `GET /auth/keycloak/callback` - Keycloak OAuth callback
- `GET /auth/keycloak/logout` - Logout from Keycloak
- `GET /auth/keycloak/config` - Get Keycloak configuration status

### Users (Admin only)
- `GET /api/users` - List all users (with pagination)
- `GET /api/users/{id}` - Get user details
- `POST /api/users` - Create new local user
- `PUT /api/users/{id}` - Update user
- `DELETE /api/users/{id}` - Delete user
- `POST /api/users/{id}/password` - Change user password
- `GET /api/users/me` - Get current user info
- `GET /api/users/roles/all` - List available roles

### Playbooks
- `GET /api/playbooks` - List all playbooks
- `GET /api/playbooks/refresh` - Rescan playbooks directory
- `GET /api/playbooks/{name}` - Get playbook schema

### Inventory
- `GET /api/inventory` - Get full inventory
- `GET /api/inventory/hosts` - List all hosts
- `GET /api/inventory/groups` - List all groups
- `GET /api/inventory/refresh` - Reload inventory file
- `GET /api/inventory/master`, `GET /api/inventory/playbook/{name}` - Inventory text, parsed hosts/groups and an `etag`
- `POST /api/inventory/master`, `POST /api/inventory/playbook/{name}` - Save; send `expected_etag` to get 409 instead of overwriting a newer file; 400 with line numbers for syntax errors
- `GET /api/inventory/references?name=` - Playbooks whose plays name a group or host in `hosts:`
- `GET /api/inventory/sources/{playbook}` - Inventory files discovered for a playbook (`playbook`, `master`, `default`)
- `GET /api/inventory/sources/{playbook}/parsed?source=playbook|master&file=…` - Hosts and groups of one discovered file

### Execution
- `POST /api/execute` - Execute a playbook (optional `inventory_file`)
- `POST /api/execute/async` - Start a run and return its `execution_id` (duplicate clicks return the same run)
- `GET /api/execute/stream/{id}` - Live output as Server-Sent Events (supports `Last-Event-ID` resume)
- `POST /api/execute/cancel/{id}` - Cancel a run (stops the whole process group)
- `GET /api/execute/log/{id}/download` - Download the redacted log
- `GET /api/execute/history` - Get execution history
- `GET /api/execute/history/{id}` - Get execution details
- `DELETE /api/execute/history` - Clear history

### Administration (admin only)
- `/api/admin/packages/*` - List, install, upgrade and uninstall Python packages
- `/api/admin/galaxy/*` - Install and remove Galaxy roles and collections
- `/api/admin/credentials/*` - Manage files in allowlisted credential folders; OCI wizard
- `/api/admin/jobs/*` - Status, live stream and cancel for package and Galaxy jobs
- `/api/admin/network/dns` - Resolver settings of the container (GET/PUT, `/test`, `/restore`)

See [docs/ADMIN_FEATURES.md](docs/ADMIN_FEATURES.md) for details.

## Security Considerations

1. **Change default credentials** - Update `ADMIN_PASSWORD_HASH` in `.env`
2. **Use strong SECRET_KEY** - Generate a secure random key
3. **Enable HTTPS in production** - Set `secure=True` for cookies
4. **Restrict network access** - Use firewall rules appropriately
5. **Audit playbook access** - Monitor execution history
6. **Secrets stay hidden** - Password and secret variables are masked in the form. They are redacted from logs, history, API responses and live output, including values echoed by Ansible.
7. **No arbitrary paths** - Credential files are limited to allowlisted roots (no symlinks, no `..`). Inventory files must be discovered by the server.
8. **No arbitrary commands** - Package and Galaxy operations validate names and versions, and run fixed commands without a shell.
9. **No root needed** - The app runs as an unprivileged user. Packages install into the app's environment and Galaxy content into `BASE_PATH/galaxy`.

## Development

### Running Tests
```bash
pip install pytest pytest-asyncio
pytest -q          # uses pytest.ini; the suite is hermetic (temp dirs, fake ansible-playbook)
```

The tests cover:
- input validation;
- secure file access;
- streaming and job management;
- the executor (redaction, cancel, timeout, server restart);
- the API (authentication, RBAC, SSE);
- inventory discovery and operation-mode rules.

### Code Style
```bash
# Format code
black app/

# Check types
mypy app/
```

## Troubleshooting

### Common Issues

1. **"Inventory file not found"**
   - Ensure `INVENTORY_FILE` path is correct in `.env`
   - The application will create an empty inventory if missing

2. **"Playbook not found"**
   - Check that `PLAYBOOKS_DIR` is correct
   - Ensure playbook directory contains a valid `.yml` file

3. **"Authentication failed"**
   - Verify password hash in `.env` matches your password
   - Clear browser cookies and try again

4. **"Execution timeout"**
   - Increase `ANSIBLE_TIMEOUT` for long-running playbooks

5. **"Inventory file not available for this playbook"**
   - The selected file was renamed or removed. Click the refresh button next to *Targets* and pick a file again.
   - A file is only listed if it parses as an inventory; check the INI sections or the YAML `hosts` / `children` keys.

6. **A field is missing from the run form**
   - It probably has a visibility rule for another Operation Mode. Check *Visibility rules* in the Form Builder.

7. **"Host key verification failed"**
   - `config/ansible.cfg` trusts a server's SSH key the first time it is seen and stores it in the data volume (`$DB_DIR/ssh/known_hosts`), so re-created containers keep it.
   - A key that later *changes* is refused. If a server was rebuilt on purpose, delete its line from that file.

8. **`SyntaxError: future feature annotations is not defined` while gathering facts**
   - The target's Python is too old for ansible-core 2.17+ (Oracle Linux 7 ships 3.6).
   - The `python_bootstrap` role (first play of `deploy_fintracker` / `manage_instance`) installs Python 3.8 from Software Collections and uses it.

9. **Credentials tab says a folder is read-only**
   - `~/.oci` or `~/.ssh` may be a read-only mount (for example a bind mount into an LXC container). Use the *Application secret store* instead, or make the mount writable. See [docs/ADMIN_FEATURES.md](docs/ADMIN_FEATURES.md).

## License

MIT License - See LICENSE file for details.

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Submit a pull request

## Support

For issues and feature requests, please create an issue in the repository.

## Releases

`Development` holds the code; `main` holds only the release (`compose.yml`, `.env.example`,
`README.md`, `LICENSE`), written by `.github/workflows/release.yml`:

* every push to `Development` builds `ghcr.io/thrinadsanjay/ansibleui-web` (`:sha-<commit>`,
  `:edge`), then rewrites `main` from `deploy/` with the image pinned by digest;
* a tag `vX.Y.Z` on `Development` also tags the image `X.Y.Z` and `X.Y`.

Edit the release files in `deploy/`, never on `main`. `deploy/render-release.py` renders and
checks them (images pinned by digest, no build, no Docker socket, data in named volumes); the job
summary prints the NexusOS handoff block from `deploy/nexusos.yml`.

The release image keeps its settings file in the `app_config` volume (`ANSIBLE_UI_CONF`); the
development compose file keeps using `app/ansible_ui.conf`. That file is never copied into images.

One-time setup: after the first run, make the package public (GitHub → Packages →
`ansibleui-web` → Package settings → Change visibility → Public) so it can be pulled without
signing in, and allow the workflow to push to `main` if `main` is protected.
