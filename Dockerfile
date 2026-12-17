# ============================================================
# Ansible UI — Multi-stage Docker Build
# ============================================================
# Stage 1: compile Python wheels
FROM automationbuilder/ansible-orchestrator-ui:base@sha256:15ba51bb5ad1fa4833d837fbc05d22c0f9e3d27cdddc961b506041d0cbf452c3 AS builder
#FROM python:3.11.15 AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

# Build-time deps (gcc needed by cryptography, paramiko, bcrypt)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libffi-dev \
    libssl-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip wheel --no-cache-dir --wheel-dir /build/wheels -r requirements.txt


# ============================================================
# Stage 2: production image
# ============================================================
FROM automationbuilder/ansible-orchestrator-ui:base@sha256:15ba51bb5ad1fa4833d837fbc05d22c0f9e3d27cdddc961b506041d0cbf452c3
#FROM python:3.11.15

# Build arguments for CI/CD versioning
ARG VERSION=2.0.0
ARG BUILD_DATE=""
ARG GIT_SHA=""

LABEL maintainer="AnsibleUI" \
      description="Web-based Ansible Playbook Manager" \
      version="${VERSION}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.source="https://github.com/thrinadsanjay/AnsibleUI"

# ── Environment defaults ─────────────────────────────────────
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    # PYTHONPATH lets  uvicorn app.main:app  resolve correctly
    PYTHONPATH=/app \
    # Application defaults (all overridable via docker-compose env:)
    APP_NAME="Ansible Playbook Manager" \
    DEBUG=false \
    #SECRET_KEY="change-this-in-production" \
    BASE_PATH=/ansible_data \
    PLAYBOOKS_DIR=playbooks \
    ROLES_DIR=roles \
    INVENTORY_FILE=inventory/inventory.ini \
    GROUP_VARS_FILE=vars/group_vars.yml \
    SESSION_EXPIRE_MINUTES=60 \
    ANSIBLE_TIMEOUT=300 \
    #ANSIBLE_HOST_KEY_CHECKING=False \
    # SQLite database directory
    DB_DIR=/app/data

WORKDIR /app

# ── Runtime system packages + Ansible ───────────────────────
RUN apt-get update && apt-get install -y --no-install-recommends \
    openssh-client \
    sshpass \
    git \
    curl \
    && pip install --no-cache-dir ansible ansible-core \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# ── Install Python dependencies from builder wheels ─────────
COPY --from=builder /build/wheels /wheels
RUN pip install --no-cache-dir /wheels/* && rm -rf /wheels

# ── Create persistent-data directories ──────────────────────
# /ansible_data  — playbooks, inventory, vars, roles, vaults
# /app/data      — SQLite database
# /app/config    — license file (license.json), notification config
# /root/.ssh     — SSH keys for Ansible remote execution
RUN mkdir -p \
    /ansible_data/playbooks \
    /ansible_data/inventory \
    /ansible_data/vars \
    /ansible_data/roles \
    /ansible_data/vaults \
    /app/data \
    /app/config \
    /root/.ssh \
    && chmod 700 /root/.ssh

# ── Copy application code ────────────────────────────────────
COPY app/ /app/app/

# ── Expose port ──────────────────────────────────────────────
EXPOSE 8888

# ── Health check ─────────────────────────────────────────────
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD curl -f http://localhost:8888/health || exit 1

# ── Entrypoint ───────────────────────────────────────────────
# Use uvicorn directly (no --reload in production).
# Workers=1 ensures a single shared in-memory state (vault sessions,
# scheduler, inventory cache) — scale horizontally via multiple containers.
CMD ["uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8888", \
     "--workers", "1", \
     "--proxy-headers", \
     "--forwarded-allow-ips", "*"]
