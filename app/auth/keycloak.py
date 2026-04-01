"""
Keycloak OAuth2/OIDC integration.
Handles authentication with Keycloak identity provider.
"""

import json
from typing import Optional, Dict, Any
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from authlib.integrations.starlette_client import OAuth
from authlib.oidc.core import CodeIDToken
from starlette.config import Config

from ..config import get_settings


@dataclass
class KeycloakConfig:
    """Keycloak configuration settings."""
    enabled: bool = False
    server_url: str = ""  # e.g., https://keycloak.example.com
    realm: str = "master"
    client_id: str = ""
    client_secret: str = ""
    
    # Optional settings
    admin_username: str = ""
    admin_password: str = ""
    verify_ssl: bool = True
    
    @property
    def issuer_url(self) -> str:
        """Get the OIDC issuer URL."""
        return f"{self.server_url}/realms/{self.realm}"
    
    @property
    def auth_url(self) -> str:
        """Get the authorization endpoint."""
        return f"{self.issuer_url}/protocol/openid-connect/auth"
    
    @property
    def token_url(self) -> str:
        """Get the token endpoint."""
        return f"{self.issuer_url}/protocol/openid-connect/token"
    
    @property
    def userinfo_url(self) -> str:
        """Get the userinfo endpoint."""
        return f"{self.issuer_url}/protocol/openid-connect/userinfo"
    
    @property
    def logout_url(self) -> str:
        """Get the logout endpoint."""
        return f"{self.issuer_url}/protocol/openid-connect/logout"
    
    @property
    def jwks_url(self) -> str:
        """Get the JWKS endpoint."""
        return f"{self.issuer_url}/protocol/openid-connect/certs"
    
    @property
    def admin_api_url(self) -> str:
        """Get the admin API URL."""
        return f"{self.server_url}/admin/realms/{self.realm}"
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary (excluding secrets)."""
        return {
            "enabled": self.enabled,
            "server_url": self.server_url,
            "realm": self.realm,
            "client_id": self.client_id,
            "issuer_url": self.issuer_url if self.server_url else "",
            "verify_ssl": self.verify_ssl
        }


class KeycloakClient:
    """
    Keycloak client for OAuth2/OIDC authentication.
    """
    
    def __init__(self, config: KeycloakConfig):
        self.config = config
        self._admin_token: Optional[str] = None
        self._admin_token_expires: Optional[datetime] = None
    
    async def get_authorization_url(self, redirect_uri: str, state: str) -> str:
        """Get the Keycloak authorization URL for login."""
        params = {
            "client_id": self.config.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state
        }
        
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return f"{self.config.auth_url}?{query}"
    
    async def exchange_code(self, code: str, redirect_uri: str) -> Dict[str, Any]:
        """Exchange authorization code for tokens."""
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.post(
                self.config.token_url,
                data={
                    "grant_type": "authorization_code",
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret,
                    "code": code,
                    "redirect_uri": redirect_uri
                }
            )
            
            if response.status_code != 200:
                raise Exception(f"Token exchange failed: {response.text}")
            
            return response.json()
    
    async def refresh_token(self, refresh_token: str) -> Dict[str, Any]:
        """Refresh access token using refresh token."""
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.post(
                self.config.token_url,
                data={
                    "grant_type": "refresh_token",
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret,
                    "refresh_token": refresh_token
                }
            )
            
            if response.status_code != 200:
                raise Exception(f"Token refresh failed: {response.text}")
            
            return response.json()
    
    async def get_userinfo(self, access_token: str) -> Dict[str, Any]:
        """Get user information from Keycloak."""
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.get(
                self.config.userinfo_url,
                headers={"Authorization": f"Bearer {access_token}"}
            )
            
            if response.status_code != 200:
                raise Exception(f"Failed to get user info: {response.text}")
            
            return response.json()
    
    async def validate_token(self, access_token: str) -> Optional[Dict[str, Any]]:
        """Validate access token and return claims if valid."""
        try:
            return await self.get_userinfo(access_token)
        except Exception:
            return None
    
    async def logout(self, refresh_token: str) -> bool:
        """Logout user from Keycloak."""
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.post(
                self.config.logout_url,
                data={
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret,
                    "refresh_token": refresh_token
                }
            )
            return response.status_code == 204
    
    # Admin API methods
    async def _get_admin_token(self) -> str:
        """Get admin access token for Keycloak Admin API."""
        if (self._admin_token and self._admin_token_expires and 
            datetime.now() < self._admin_token_expires):
            return self._admin_token
        
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.post(
                f"{self.config.server_url}/realms/master/protocol/openid-connect/token",
                data={
                    "grant_type": "password",
                    "client_id": "admin-cli",
                    "username": self.config.admin_username,
                    "password": self.config.admin_password
                }
            )
            
            if response.status_code != 200:
                raise Exception(f"Admin authentication failed: {response.text}")
            
            data = response.json()
            self._admin_token = data["access_token"]
            self._admin_token_expires = datetime.now() + timedelta(seconds=data.get("expires_in", 60) - 10)
            
            return self._admin_token
    
    async def get_users(self, search: str = None, max_results: int = 100) -> list:
        """Get users from Keycloak."""
        token = await self._get_admin_token()
        
        params = {"max": max_results}
        if search:
            params["search"] = search
        
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.get(
                f"{self.config.admin_api_url}/users",
                headers={"Authorization": f"Bearer {token}"},
                params=params
            )
            
            if response.status_code != 200:
                raise Exception(f"Failed to get users: {response.text}")
            
            return response.json()
    
    async def get_user(self, user_id: str) -> Dict[str, Any]:
        """Get a specific user from Keycloak."""
        token = await self._get_admin_token()
        
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.get(
                f"{self.config.admin_api_url}/users/{user_id}",
                headers={"Authorization": f"Bearer {token}"}
            )
            
            if response.status_code != 200:
                raise Exception(f"Failed to get user: {response.text}")
            
            return response.json()
    
    async def create_user(
        self,
        username: str,
        email: str,
        password: str,
        first_name: str = "",
        last_name: str = "",
        enabled: bool = True
    ) -> str:
        """Create a new user in Keycloak."""
        token = await self._get_admin_token()
        
        user_data = {
            "username": username,
            "email": email,
            "firstName": first_name,
            "lastName": last_name,
            "enabled": enabled,
            "credentials": [{
                "type": "password",
                "value": password,
                "temporary": False
            }]
        }
        
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.post(
                f"{self.config.admin_api_url}/users",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                },
                json=user_data
            )
            
            if response.status_code != 201:
                raise Exception(f"Failed to create user: {response.text}")
            
            # Get user ID from location header
            location = response.headers.get("Location", "")
            user_id = location.split("/")[-1]
            return user_id
    
    async def update_user(self, user_id: str, user_data: Dict[str, Any]) -> bool:
        """Update a user in Keycloak."""
        token = await self._get_admin_token()
        
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.put(
                f"{self.config.admin_api_url}/users/{user_id}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                },
                json=user_data
            )
            
            return response.status_code == 204
    
    async def delete_user(self, user_id: str) -> bool:
        """Delete a user from Keycloak."""
        token = await self._get_admin_token()
        
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.delete(
                f"{self.config.admin_api_url}/users/{user_id}",
                headers={"Authorization": f"Bearer {token}"}
            )
            
            return response.status_code == 204
    
    async def reset_password(self, user_id: str, new_password: str, temporary: bool = False) -> bool:
        """Reset user password in Keycloak."""
        token = await self._get_admin_token()
        
        async with httpx.AsyncClient(verify=self.config.verify_ssl) as client:
            response = await client.put(
                f"{self.config.admin_api_url}/users/{user_id}/reset-password",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                },
                json={
                    "type": "password",
                    "value": new_password,
                    "temporary": temporary
                }
            )
            
            return response.status_code == 204
    
    async def test_connection(self) -> Dict[str, Any]:
        """Test connection to Keycloak server."""
        try:
            async with httpx.AsyncClient(verify=self.config.verify_ssl, timeout=10) as client:
                # Test OIDC discovery
                response = await client.get(
                    f"{self.config.issuer_url}/.well-known/openid-configuration"
                )
                
                if response.status_code != 200:
                    return {
                        "status": "error",
                        "message": f"Failed to connect: HTTP {response.status_code}"
                    }
                
                config = response.json()
                
                return {
                    "status": "connected",
                    "issuer": config.get("issuer"),
                    "authorization_endpoint": config.get("authorization_endpoint"),
                    "token_endpoint": config.get("token_endpoint")
                }
                
        except Exception as e:
            return {
                "status": "error",
                "message": str(e)
            }


# Global Keycloak client instance
_keycloak_client: Optional[KeycloakClient] = None


def get_keycloak_config() -> KeycloakConfig:
    """Load Keycloak configuration from settings file or environment."""
    from ..config import get_settings
    
    # First check if configured in settings file
    try:
        from ..core.settings_manager import settings_manager
        settings = settings_manager.load()
        
        # If settings file has Keycloak enabled, use it
        if getattr(settings, 'keycloak_enabled', False):
            return KeycloakConfig(
                enabled=True,
                server_url=getattr(settings, 'keycloak_server_url', ''),
                realm=getattr(settings, 'keycloak_realm', 'master'),
                client_id=getattr(settings, 'keycloak_client_id', ''),
                client_secret=getattr(settings, 'keycloak_client_secret', ''),
                admin_username=getattr(settings, 'keycloak_admin_username', ''),
                admin_password=getattr(settings, 'keycloak_admin_password', ''),
                verify_ssl=getattr(settings, 'keycloak_verify_ssl', True)
            )
    except Exception:
        pass
    
    # Fall back to environment variables
    app_settings = get_settings()
    
    return KeycloakConfig(
        enabled=app_settings.keycloak_enabled,
        server_url=app_settings.keycloak_server_url,
        realm=app_settings.keycloak_realm,
        client_id=app_settings.keycloak_client_id,
        client_secret=app_settings.keycloak_client_secret,
        admin_username=app_settings.keycloak_admin_username,
        admin_password=app_settings.keycloak_admin_password,
        verify_ssl=app_settings.keycloak_verify_ssl
    )


def get_keycloak_client() -> Optional[KeycloakClient]:
    """Get or create Keycloak client instance."""
    global _keycloak_client
    
    config = get_keycloak_config()
    
    if not config.enabled:
        return None
    
    if _keycloak_client is None or _keycloak_client.config.server_url != config.server_url:
        _keycloak_client = KeycloakClient(config)
    
    return _keycloak_client


def reset_keycloak_client():
    """Reset Keycloak client (call after config changes)."""
    global _keycloak_client
    _keycloak_client = None
