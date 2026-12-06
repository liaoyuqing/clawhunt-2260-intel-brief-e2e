"""Runtime configuration, environment only."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace


def _csv(raw: str) -> tuple[str, ...]:
    return tuple(chunk.strip() for chunk in raw.split(",") if chunk.strip())


@dataclass(frozen=True)
class Settings:
    """Every value comes from the environment; nothing is baked into the image."""

    database_url: str = ""
    redis_url: str = ""
    redis_key_prefix: str = "intel2260"
    storage_backend: str = "fs"
    storage_dir: str = ""
    s3_endpoint: str = ""
    s3_bucket: str = "intel-brief"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    source_site_base_url: str = ""
    model_gateway_base_url: str = ""
    crm_base_url: str = ""
    notifier_base_url: str = ""
    ssrf_allow_hosts: tuple[str, ...] = field(default_factory=tuple)
    ssrf_deny_hosts: tuple[str, ...] = field(default_factory=tuple)
    http_timeout_seconds: float = 5.0
    allow_admin_seed: bool = True
    log_dir: str = ""
    ui_staff_id: str = ""
    ui_supervisor_id: str = ""
    actor_token: str = ""
    bind_host: str = ""
    bind_port: int = 8000

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("DATABASE_URL", ""),
            redis_url=os.environ.get("REDIS_URL", ""),
            redis_key_prefix=os.environ.get("REDIS_KEY_PREFIX", "intel2260"),
            storage_backend=os.environ.get("STORAGE_BACKEND", "fs").lower(),
            storage_dir=os.environ.get("STORAGE_DIR", ""),
            s3_endpoint=os.environ.get("S3_ENDPOINT", ""),
            s3_bucket=os.environ.get("S3_BUCKET", "intel-brief"),
            s3_access_key=os.environ.get("S3_ACCESS_KEY", ""),
            s3_secret_key=os.environ.get("S3_SECRET_KEY", ""),
            source_site_base_url=os.environ.get("SOURCE_SITE_BASE_URL", ""),
            model_gateway_base_url=os.environ.get("MODEL_GATEWAY_BASE_URL", ""),
            crm_base_url=os.environ.get("CRM_BASE_URL", ""),
            notifier_base_url=os.environ.get("NOTIFIER_BASE_URL", ""),
            ssrf_allow_hosts=_csv(os.environ.get("SSRF_ALLOW_HOSTS", "")),
            ssrf_deny_hosts=_csv(os.environ.get("SSRF_DENY_HOSTS", "")),
            http_timeout_seconds=float(os.environ.get("HTTP_TIMEOUT_SECONDS", "5")),
            allow_admin_seed=os.environ.get("ALLOW_ADMIN_SEED", "true").lower() == "true",
            log_dir=os.environ.get("LOG_DIR", ""),
            ui_staff_id=os.environ.get("UI_STAFF_ID", ""),
            ui_supervisor_id=os.environ.get("UI_SUPERVISOR_ID", ""),
            actor_token=os.environ.get("ACTOR_TOKEN", ""),
            bind_host=os.environ.get("BIND_HOST", ""),
            bind_port=int(os.environ.get("BIND_PORT", "8000")),
        )

    def with_overrides(self, **kwargs) -> "Settings":
        return replace(self, **kwargs)

    def redacted(self) -> dict:
        """Settings projection safe to log: credentials are replaced, never echoed."""
        return {
            "database_url": "set" if self.database_url else "unset",
            "redis_url": "set" if self.redis_url else "unset",
            "storage_backend": self.storage_backend,
            "stubs": {
                "source_site": self.source_site_base_url,
                "model_gateway": self.model_gateway_base_url,
                "crm": self.crm_base_url,
                "notifier": self.notifier_base_url,
            },
            "ssrf_allow_hosts": list(self.ssrf_allow_hosts),
            "ssrf_deny_hosts": list(self.ssrf_deny_hosts),
        }
