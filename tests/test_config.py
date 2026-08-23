"""Settings: region → base URL resolution (issue #2)."""

from __future__ import annotations

import pytest

from edstem_mcp.config import Settings


def _settings(**kwargs) -> Settings:
    return Settings(api_token="test-token", _env_file=None, **kwargs)


@pytest.mark.parametrize(
    ("region", "expected"),
    [
        ("us", "https://edstem.org"),
        ("au", "https://edstem.org"),
        ("eu", "https://eu.edstem.org"),
    ],
)
def test_region_resolves_to_active_api_host(region: str, expected: str) -> None:
    assert _settings(region=region).resolved_base_url == expected


def test_base_url_override_takes_precedence() -> None:
    s = _settings(region="au", base_url="https://custom.example.org/")
    assert s.resolved_base_url == "https://custom.example.org"


def test_default_region_is_us() -> None:
    assert _settings().resolved_base_url == "https://edstem.org"
