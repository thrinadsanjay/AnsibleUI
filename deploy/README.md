# Ansible UI

A web UI for Ansible: run playbooks against inventories, schedule jobs, keep execution history,
and manage users with role-based access control. Ansible runs inside the container (local mode),
or on an Ansible server over SSH (remote mode, set up in the application).

This branch (`main`) is the **release**: only what is needed to run the published image,
written by CI from the `Development` branch. The source code, Dockerfile and development notes
are on [`Development`](https://github.com/thrinadsanjay/AnsibleUI/tree/Development).

## Requirements

* Docker Engine with the Compose plugin (rootful or rootless)

## Install

```bash
git clone --depth 1 --branch main https://github.com/thrinadsanjay/AnsibleUI.git ansibleui
cd ansibleui
cp .env.example .env
sed -i "s/^SECRET_KEY=.*/SECRET_KEY=$(openssl rand -hex 32)/" .env
sed -i "s/^ADMIN_PASSWORD=.*/ADMIN_PASSWORD=$(openssl rand -hex 12)/" .env
chmod 600 .env
docker compose up -d
```

Open `http://127.0.0.1:8088` and sign in as `admin` with the `ADMIN_PASSWORD` from `.env`.

Ansible runs as the container's root user: with rootless Docker that is your own account, with
the system Docker it is real root. Give it SSH keys only for the machines it should manage.

## Settings (`.env`)

| Variable | Default | Meaning |
| --- | --- | --- |
| `SECRET_KEY` | (required) | Session signing key (`openssl rand -hex 32`) |
| `ADMIN_PASSWORD` | (required) | Password of the first administrator, created on the first start |
| `ADMIN_USERNAME` | `admin` | Name of the first administrator |
| `BIND_ADDRESS`, `WEB_PORT` | `127.0.0.1`, `8088` | Address and port of the web UI |
| `APP_NAME` | `Ansible Playbook Manager` | Title shown in the UI |
| `SESSION_EXPIRE_MINUTES` | `60` | Sign-in session lifetime |
| `ANSIBLE_TIMEOUT` | `300` | Seconds before a playbook run is stopped |
| `OAUTH_*` | off | Single sign-on with an OAuth/OIDC provider (also in Settings) |

The UI listens on `127.0.0.1` by default. To reach it from other computers, put a reverse proxy
with TLS in front of it, or set `BIND_ADDRESS=0.0.0.0` on a trusted network.

## Data and backups

| Volume | Contents |
| --- | --- |
| `ansible_data` | playbooks, roles, inventories, variables, vaults |
| `app_data` | SQLite database (users, history, schedules), SSH known_hosts, installed Python packages |
| `app_config` | settings file, notification settings, licence |

Back up a volume with
`docker run --rm -v ansibleui_app_data:/data -v "$PWD":/backup busybox tar czf /backup/app_data.tgz -C /data .`

## Upgrade

```bash
git pull
docker compose pull
docker compose up -d
```

Each commit on `main` pins the image by digest, so `git pull` decides exactly what runs.
