"""
Inventory API endpoints.
Handles inventory parsing and host/group retrieval.
"""

from typing import List, Dict, Any, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel

from ..auth.middleware import get_current_user

router = APIRouter(prefix="/api/inventory", tags=["inventory"])

# Parser instance will be set by main app
parser = None


def set_parser(p):
    """Set the parser instance from main app."""
    global parser
    parser = p


class Host(BaseModel):
    """Host response model."""
    name: str
    variables: Dict[str, str] = {}


class HostGroup(BaseModel):
    """Host group response model."""
    name: str
    hosts: List[str] = []
    children: List[str] = []
    host_count: int = 0


class InventoryResponse(BaseModel):
    """Full inventory response model."""
    hosts: List[Host]
    groups: List[HostGroup]


@router.get("", response_model=InventoryResponse)
async def get_inventory(user: str = Depends(get_current_user)):
    """
    Get the full inventory with all hosts and groups.
    """
    if parser is None:
        raise HTTPException(status_code=500, detail="Inventory parser not initialized")
    
    try:
        inventory_data = parser.to_dict()
        return inventory_data
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error parsing inventory: {str(e)}")


@router.get("/hosts", response_model=List[Host])
async def list_hosts(user: str = Depends(get_current_user)):
    """
    List all hosts in the inventory.
    """
    if parser is None:
        raise HTTPException(status_code=500, detail="Inventory parser not initialized")
    
    try:
        return parser.get_all_hosts()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting hosts: {str(e)}")


@router.get("/groups", response_model=List[HostGroup])
async def list_groups(user: str = Depends(get_current_user)):
    """
    List all groups in the inventory.
    """
    if parser is None:
        raise HTTPException(status_code=500, detail="Inventory parser not initialized")
    
    try:
        return parser.get_all_groups()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting groups: {str(e)}")


@router.get("/groups/{group_name}/hosts", response_model=List[str])
async def get_group_hosts(group_name: str, user: str = Depends(get_current_user)):
    """
    Get all hosts in a specific group (including child groups).
    """
    if parser is None:
        raise HTTPException(status_code=500, detail="Inventory parser not initialized")
    
    try:
        hosts = parser.get_hosts_in_group(group_name)
        if not hosts and group_name not in [g["name"] for g in parser.get_all_groups()]:
            raise HTTPException(status_code=404, detail=f"Group '{group_name}' not found")
        return hosts
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting group hosts: {str(e)}")


@router.get("/refresh")
async def refresh_inventory(user: str = Depends(get_current_user)):
    """
    Refresh the inventory by re-parsing the file.
    """
    global parser
    
    if parser is None:
        raise HTTPException(status_code=500, detail="Inventory parser not initialized")
    
    try:
        # Re-initialize the parser to reload the file
        from ..core import InventoryParser
        from ..config import get_settings
        
        settings = get_settings()
        parser = InventoryParser(settings.inventory_path)
        
        return {
            "message": "Inventory refreshed",
            "host_count": len(parser.hosts),
            "group_count": len(parser.groups)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error refreshing inventory: {str(e)}")
