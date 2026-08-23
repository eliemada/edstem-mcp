"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Region = Literal["us", "eu", "au"]

# Ed consolidated its US and AU instances onto https://edstem.org —
# au.edstem.org now 302-redirects there (dropping the /api path), and Ed's
# settings dashboard lists https://edstem.org as the API base. Only the EU
# instance still lives on its own host.
_REGION_BASE_URLS: dict[Region, str] = {
    "us": "https://edstem.org",
    "eu": "https://eu.edstem.org",
    "au": "https://edstem.org",
}


class Settings(BaseSettings):
    """Server settings sourced from the environment.

    All fields are prefixed with ``ED_`` (e.g. ``ED_API_TOKEN``).
    """

    model_config = SettingsConfigDict(
        env_prefix="ED_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    api_token: str = Field(..., description="Ed API token")
    region: Region = Field("us", description="Ed region (us/eu/au)")
    base_url: str | None = Field(
        None,
        description="Override the API base URL — takes precedence over region.",
    )
    timeout: float = Field(30.0, ge=1.0, le=300.0)
    max_retries: int = Field(3, ge=0, le=10)
    cache_ttl: int = Field(60, ge=0, description="TTL in seconds for user/courses cache.")

    @field_validator("api_token")
    @classmethod
    def _validate_token(cls, v: str) -> str:
        if not v or v.lower() in {"your-token-here", "changeme"}:
            msg = "ED_API_TOKEN is required (get one at https://edstem.org/us/settings/api-tokens)"
            raise ValueError(msg)
        # Reject newlines/whitespace to prevent header injection
        if not re.fullmatch(r"[A-Za-z0-9._\-=+/]+", v.strip()):
            msg = "ED_API_TOKEN contains invalid characters"
            raise ValueError(msg)
        return v.strip()

    @property
    def resolved_base_url(self) -> str:
        if self.base_url:
            return self.base_url.rstrip("/")
        return _REGION_BASE_URLS[self.region]
