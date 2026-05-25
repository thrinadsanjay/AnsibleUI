# Ansible Playbook Manager

A full-stack web application for managing and executing Ansible playbooks through a user-friendly web interface. Built with FastAPI (backend) and Jinja2/HTML + Bootstrap (frontend).

## Latest Updates (May 2026)

- Centralized color and theme variables in `app/static/css/core/themes.css` with light and dark mode token groups.
- Refactored shared layout into HTML partials for navbar, header, and footer in `app/templates/components/layout/`.
- Added a reusable application footer to the base layout.
- Completed Playbook page componentization using include-based partials in `app/templates/components/playbook/`.
- Reorganized templates and styles into subfolders (`pages/`, `auth/`, `components/`, `core/`, `pages/`).

## Features

- 🔐 **Secure Authentication**: Session-based authentication with bcrypt password hashing
- � **Keycloak SSO**: Optional integration with Keycloak for Single Sign-On
- 👥 **User Management**: Create and manage local users with role-based access
- 📚 **Dynamic Playbook Discovery**: Automatically scans and lists available playbooks
- 🎛️ **Dynamic Form Generation**: Generate input forms based on `ui_schema.yml` definitions
- 🖥️ **Inventory Management**: Parse and display hosts and groups from inventory files
- ▶️ **Playbook Execution**: Execute playbooks with custom variables and target selection
- 🌐 **Remote Execution**: Execute playbooks on remote Ansible control nodes via SSH
- 📊 **Execution History**: Track and view past playbook executions
- 🎨 **Modern UI**: Clean, responsive dashboard with Bootstrap 5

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
| `number` | Numeric input |
| `select` | Dropdown selection (requires `options`) |
| `checkbox` | Boolean checkbox |
| `textarea` | Multi-line text input |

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

### Execution
- `POST /api/execute` - Execute a playbook
- `GET /api/execute/history` - Get execution history
- `GET /api/execute/history/{id}` - Get execution details
- `DELETE /api/execute/history` - Clear history

## Security Considerations

1. **Change default credentials** - Update `ADMIN_PASSWORD_HASH` in `.env`
2. **Use strong SECRET_KEY** - Generate a secure random key
3. **Enable HTTPS in production** - Set `secure=True` for cookies
4. **Restrict network access** - Use firewall rules appropriately
5. **Audit playbook access** - Monitor execution history

## Development

### Running Tests
```bash
pytest tests/
```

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

## License

MIT License - See LICENSE file for details.

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Submit a pull request

## Support

For issues and feature requests, please create an issue in the repository.
