# Using Local Mode with Docker

The Ansible UI Docker container includes Ansible, allowing you to run playbooks directly inside the container without a separate Ansible server.

## Configuration

### 1. Set Environment Variables

In your `.env` file:

```bash
# Disable remote execution to use local mode
ANSIBLE_REMOTE_ENABLED=false

# Set the base path for Ansible data
BASE_PATH=/ansible_data

# Configure paths (relative to BASE_PATH)
PLAYBOOKS_DIR=playbooks
ROLES_DIR=roles
INVENTORY_FILE=inventory/inventory.ini
GROUP_VARS_FILE=vars/group_vars.yml
```

### 2. Directory Structure

Create your Ansible content in `./ansible_data/`:

```
AnsibleUI/
├── ansible_data/           # Mounted to /ansible_data in container
│   ├── playbooks/          # Your playbooks
│   │   ├── deploy/
│   │   │   ├── main.yml
│   │   │   └── ui_schema.yml  # Optional: UI form definition
│   │   └── setup/
│   │       └── main.yml
│   ├── roles/              # Your Ansible roles
│   ├── inventory/
│   │   └── inventory.ini   # Your inventory file
│   ├── vars/
│   │   └── group_vars.yml  # Group variables
│   └── vaults/             # Ansible vault files
└── data/                   # SQLite database (execution history, users)
    └── ansible_ui.db
```

### 3. Example Inventory File

Create `./ansible_data/inventory/inventory.ini`:

```ini
[local]
localhost ansible_connection=local

[webservers]
web1.example.com
web2.example.com

[databases]
db1.example.com ansible_user=dbadmin
```

### 4. Restart Container

After creating/updating files:

```bash
docker compose restart
```

## Data Persistence

All data is now stored on the host filesystem:

- **Execution History**: `./data/ansible_ui.db` (SQLite database)
- **Playbooks & Inventory**: `./ansible_data/`
- **Configuration**: `./config/`

Your data will persist across:
- Container restarts (`docker compose restart`)
- Container rebuilds (`docker compose down && docker compose up`)
- Container recreation (`docker compose up --force-recreate`)

**Note**: Only deleting these directories or running `docker volume prune` will remove your data.

## Using Localhost Target

When running playbooks in local mode, you can easily target localhost:

1. **Add to inventory**: Include `localhost ansible_connection=local` in your inventory
2. **Select in UI**: Choose "Localhost" from the Target Type dropdown
3. **Execute**: The playbook runs directly on the container

## SSH to Remote Hosts

To SSH from the container to remote hosts:

1. **Add SSH keys**: Mount your SSH key in docker-compose.yml
   ```yaml
   volumes:
     - ~/.ssh/id_rsa:/root/.ssh/id_rsa:ro
   ```

2. **Configure inventory**: Add SSH connection details
   ```ini
   [servers]
   remote1 ansible_host=192.168.1.10 ansible_user=admin
   ```

3. **Use SSH agent**: Or set `ansible_ssh_private_key_file` in inventory

## Switching Between Local and Remote Mode

You can switch modes by updating `.env`:

```bash
# Switch to REMOTE mode
ANSIBLE_REMOTE_ENABLED=true
ANSIBLE_REMOTE_HOST=ansible-server.example.com
ANSIBLE_REMOTE_USER=ansible

# Restart to apply
docker compose restart
```

The UI will show:
- **Local** badge: Running inside container
- **Remote** badge: Running on remote Ansible server
