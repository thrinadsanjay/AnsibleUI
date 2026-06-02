## 🚀 Overview

This project is a modern web-based control plane for Ansible automation, built with FastAPI and designed for simplicity, security, and scalability.

It provides an intuitive UI to execute Ansible playbooks, manage inventories, and handle sensitive data through Ansible Vault — eliminating the need for direct CLI interaction while preserving full control over automation workflows.

The platform integrates secure SSH-based execution and supports interactive prompts (such as vault and SSH passwords), delivering a seamless experience similar to native Ansible execution.

Packaged as a Docker container, it is lightweight, easy to deploy, and suitable for both development environments and production-grade automation platforms.


## ✨ Key Capabilities

- ▶️ Playbook Execution  
  Trigger and monitor Ansible playbooks directly from the UI  

- 📂 Inventory Management  
  Manage hosts and environments in a centralized interface  

- 🔐 Vault Integration  
  Securely handle secrets with interactive vault password support  

- 🔑 SSH Authentication  
  Support for both key-based and password-based access  

- ⚡ API-Driven Architecture  
  Backend powered by FastAPI for high performance and extensibility  

- 🐳 Containerized Deployment  
  Run anywhere using Docker with minimal setup  


## 🧩 Architecture Overview

- Frontend UI → User interaction and workflow control  
- FastAPI Backend → Handles execution, authentication, and APIs  
- Ansible Engine → Executes playbooks and manages automation  
- SSH Layer → Secure remote connectivity  
- Vault Handling → Secure secrets management  


## 🎯 Designed For

- DevOps teams managing infrastructure at scale  
- Organizations adopting self-service automation  
- Teams transitioning from CLI-based to UI-driven workflows  
- Secure environments requiring controlled access to automation  

## ⚙️ Compose file

```yaml
services:
  ansible-ui:
    image: automationbuilder}/ansible-orchestrator-ui:latest
    container_name: ansible-ui
    restart: unless-stopped

    # Use Local DNS server for resolving Hostname to IP
    dns: 
      - 192.168.0.1

    ports:
      - "8088:8888"

    env_file:
      - .env

    environment:
      # Use SSH key mounted on the container
      - ANSIBLE_REMOTE_KEY_FILE=/root/.ssh/id_rsa
      # Use custom Ansible configuration
      - ANSIBLE_CONFIG=/app/config/ansible.cfg

    volumes:
      # Ansible data — playbooks, inventory, vars, roles, vaults (for local mode)
      - ./ansible_data:/ansible_data

      # SQLite database (users, execution history, schedules)
      - ./data:/app/data

      # Config directory (license, notifications, etc.)
      - ./config:/app/config

      # SSH key for remote Ansible server
      # Mount your SSH private key (update the path to your key location)
      - C:/temp/id_rsa:/root/.ssh/id_rsa:ro

    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8888/health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 20s
```

## 💡 Value Proposition

This project bridges the gap between powerful Ansible automation and user-friendly interfaces, enabling teams to move faster while maintaining security and control.