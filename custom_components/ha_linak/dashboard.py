"""Expose the bundled dashboard card once per Home Assistant instance."""

from hashlib import sha256
import logging
from pathlib import Path

from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
_CARD = Path(__file__).parent / "frontend" / "linak-desk-card.js"
_URL = f"/ha_linak/{_CARD.name}"


def _module_url() -> str:
    """Invalidate browser caches when the card changes."""
    return f"{_URL}?v={sha256(_CARD.read_bytes()).hexdigest()[:16]}"


async def async_register_card(hass: HomeAssistant) -> None:
    """Skip headless installs and keep entities available on asset failures."""
    if frontend.DATA_EXTRA_MODULE_URL not in hass.data:
        return
    try:
        url = await hass.async_add_executor_job(_module_url)
        await hass.http.async_register_static_paths(
            [StaticPathConfig(_URL, str(_CARD), False)]
        )
        frontend.add_extra_js_url(hass, url)
    except OSError, RuntimeError, ValueError:
        _LOGGER.exception("Could not register the LINAK dashboard card")
