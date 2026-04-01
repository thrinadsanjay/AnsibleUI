# Ansible Playbook Manager - Dockerfile
# Multi-stage build for optimized image size

FROM python:3.11-slim as builder

# Set build-time variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy and install Python dependencies
COPY requirements.txt .
RUN pip wheel --no-cache-dir --wheel-dir /build/wheels -r requirements.txt --trusted-host files.pythonhosted.org --trusted-host pypi.org --trusted-host pypi.python.org


# Final stage
FROM python:3.11-slim

LABEL maintainer="AnsibleUI" \
      description="Web-based Ansible Playbook Manager" \
      version="1.0.0"

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    # Application defaults
    APP_NAME="Ansible Playbook Manager" \
    DEBUG=false \
    BASE_PATH=/ansible_data \
    PLAYBOOKS_DIR=playbooks \
    INVENTORY_FILE=inventory/inventory.ini \
    GROUP_VARS_FILE=vars/group_vars.yml \
    SESSION_EXPIRE_MINUTES=60 \
    ANSIBLE_TIMEOUT=300

WORKDIR /app

# Install runtime dependencies including Ansible
RUN apt-get update && apt-get install -y --no-install-recommends \
    openssh-client \
    sshpass \
    git \
    curl \
    && pip install --no-cache-dir ansible ansible-core \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /ansible_data/playbooks /ansible_data/inventory /ansible_data/vars \
    && mkdir -p /root/.ssh \
    && chmod 700 /root/.ssh

# Copy wheels from builder and install
COPY --from=builder /build/wheels /wheels
RUN pip install --no-cache-dir /wheels/* && rm -rf /wheels

# Copy application code
COPY app/ /app/app/

# Create non-root user (optional - comment out if running Ansible requires root)
# RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app /ansible_data
# USER appuser

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# Run the application
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
