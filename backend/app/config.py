from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    database_url: str = "postgresql+asyncpg://serverferry:change-me@127.0.0.1:5440/serverferry"
    # Comma separated CIDRs, IPs, host names or wildcards.
    allowed_hosts: str = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
    # Extra browser origins, besides the one the request itself came to.
    allowed_origins: str = ""
    # Names this app is reached by (SITE_HOST). IP addresses and localhost always work. Protects against
    # DNS rebinding, where a hostile site points its own name at this app.
    site_hosts: str = ""
    cookie_secure: bool = False
    cookie_name: str = "serverferry_session"

    @property
    def session_cookie(self) -> str:
        """With HTTPS browsers only take a `__Host-` cookie from this very host. So another site under the same domain cannot
        give somebody a session that it knows, and then use the connections they open in it."""
        return f"__Host-{self.cookie_name}" if self.cookie_secure else self.cookie_name

    login_failure_limit: int = 3
    login_failure_window_seconds: int = 600
    challenge_timeout_seconds: int = 60
    # Defaults; both can be changed in the admin panel (services/runtime.py).
    session_grace_seconds: int = 600
    idle_timeout_seconds: int = 1800

    default_project_name: str = ""  # `docker compose -p`, see schemas.RuntimeSettings; also in the admin panel

    # Only used to create the admin account the first time.
    admin_username: str = "admin"
    admin_password: SecretStr = SecretStr("")
    admin_session_seconds: int = 8 * 3600
    user_session_seconds: int = 12 * 3600

    # Per SSH connection. OpenSSH allows 10 by default (MaxSessions).
    interactive_channels: int = 5
    command_channels: int = 3

    registry_cache_seconds: int = 45
    health_timeout_seconds: int = 90
    backups_to_keep: int = 20
    service_mapping_path: Path = Path(__file__).parent.parent / "config" / "service_mapping.json"


settings = Settings()
