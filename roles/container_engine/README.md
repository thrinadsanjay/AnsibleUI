# Container Engine Role

Ansible role to install and configure **Docker** or **Podman** container engine on Linux servers.

## Features

- **User Choice**: Install either Docker CE or Podman based on `container_engine` variable
- **Multi-Distribution**: Supports RHEL/CentOS/Rocky/Alma 8/9 and Ubuntu/Debian
- **Docker Compose**: Optionally installs Docker Compose or podman-compose
- **Security**: Configures proper user groups and permissions
- **Verification**: Includes post-installation verification tests

## Requirements

- Ansible 2.9+
- Target: RHEL/CentOS/Rocky 8+, Ubuntu 20.04+, or Debian 11+
- Root/sudo access on target hosts

## Role Variables

### Main Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `container_engine` | `docker` | Engine to install: `docker` or `podman` |
| `container_user` | `{{ ansible_user }}` | User to add to docker group |
| `add_user_to_docker_group` | `true` | Add user to docker group |
| `start_service_on_boot` | `true` | Enable service at boot |

### Docker-Specific Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `docker_edition` | `ce` | Docker edition (ce or ee) |
| `docker_version` | `latest` | Docker version to install |
| `docker_compose_install` | `true` | Install Docker Compose |
| `docker_compose_version` | `2.24.0` | Docker Compose version |

### Podman-Specific Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `podman_install_compose` | `true` | Install podman-compose |
| `podman_docker_alias` | `true` | Create docker alias for podman |

## Usage Examples

### Install Docker (Default)

```yaml
- hosts: servers
  become: true
  roles:
    - role: container_engine
```

### Install Podman

```yaml
- hosts: servers
  become: true
  roles:
    - role: container_engine
      vars:
        container_engine: podman
```

### Install Docker with Specific User

```yaml
- hosts: servers
  become: true
  roles:
    - role: container_engine
      vars:
        container_engine: docker
        container_user: deployer
        docker_compose_version: "2.24.0"
```

### Via Command Line

```bash
# Install Docker
ansible-playbook site.yml -e "container_engine=docker"

# Install Podman
ansible-playbook site.yml -e "container_engine=podman"
```

## Tasks Overview

1. **Validation**: Validates container_engine choice
2. **Cleanup**: Removes old/conflicting packages (optional)
3. **Repository Setup**: Configures official repos (Docker) or uses distro repos (Podman)
4. **Installation**: Installs container engine packages
5. **Configuration**: Sets up daemon configs, groups, and users
6. **Service**: Enables and starts the container service
7. **Verification**: Tests the installation with hello-world container

## Handlers

| Handler | Description |
|---------|-------------|
| `Restart Docker` | Restarts Docker daemon |
| `Restart Podman Socket` | Restarts Podman socket |
| `Reload systemd` | Reloads systemd daemon |

## Post-Installation Notes

### Docker
After installation, users added to the docker group may need to **log out and back in** for group membership to take effect.

### Podman
Podman is rootless by default. The role configures:
- System-wide podman.socket for root
- User-level podman.socket for non-root users
- Optional docker command alias

## Testing

```bash
# Verify Docker
docker run --rm hello-world
docker compose version

# Verify Podman
podman run --rm hello-world
podman-compose --version
```

## License

MIT

## Author

Created for Ansible Playbook Manager UI
