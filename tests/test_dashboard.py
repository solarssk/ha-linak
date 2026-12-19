"""Dashboard registration uses no Bluetooth hardware."""

from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
import pytest

from custom_components.ha_linak import async_setup


async def test_bundled_card(hass: HomeAssistant) -> None:
    """Register only the packaged file with a content-specific URL."""
    manager = frontend.UrlManager(Mock(), [])
    hass.data[frontend.DATA_EXTRA_MODULE_URL] = manager
    path = (
        Path(__file__).parents[1]
        / "custom_components/ha_linak/frontend/linak-desk-card.js"
    )
    content = await hass.async_add_executor_job(path.read_bytes)
    url = "/ha_linak/linak-desk-card.js"
    with patch.object(hass, "http", AsyncMock()) as http:
        assert await async_setup(hass, {})
        http.async_register_static_paths.assert_awaited_once_with(
            [StaticPathConfig(url, str(path), False)]
        )
    assert manager.urls == {f"{url}?v={sha256(content).hexdigest()[:16]}"}


async def test_headless(hass: HomeAssistant) -> None:
    """The frontend is optional."""
    with patch.object(hass, "http", AsyncMock()) as http:
        assert await async_setup(hass, {})
        http.async_register_static_paths.assert_not_awaited()


@pytest.mark.parametrize("error", [OSError, RuntimeError, ValueError])
async def test_failed_registration(hass: HomeAssistant, error: type[Exception]) -> None:
    """A missing file or route conflict cannot disable desk entities."""
    manager = frontend.UrlManager(Mock(), [])
    hass.data[frontend.DATA_EXTRA_MODULE_URL] = manager
    with patch.object(hass, "http", AsyncMock()) as http:
        http.async_register_static_paths.side_effect = error
        assert await async_setup(hass, {})
    assert not manager.urls
