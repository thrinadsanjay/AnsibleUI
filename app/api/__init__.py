"""
API module for the Ansible Playbook Manager.
"""

from .playbooks import router as playbooks_router
from .inventory import router as inventory_router
from .executor import router as executor_router
from .settings import router as settings_router

__all__ = ["playbooks_router", "inventory_router", "executor_router", "settings_router"]
