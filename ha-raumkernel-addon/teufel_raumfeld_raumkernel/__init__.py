"""The Teufel Raumfeld (Raumkernel Addon) integration."""

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant

from .api import RaumfeldApiClient
from .bridge import SonosBridgeManager
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.MEDIA_PLAYER, Platform.BUTTON, Platform.NUMBER, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Teufel Raumfeld (Raumkernel Addon) from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    host = entry.data[CONF_HOST]
    port = entry.data[CONF_PORT]

    client = RaumfeldApiClient(host, port)

    # Connect in background to avoid blocking startup
    entry.async_create_background_task(
        hass, client.connect(), "teufel_raumfeld_raumkernel_connect"
    )

    hass.data[DOMAIN][entry.entry_id] = client

    bridge = SonosBridgeManager(hass, entry, client)
    await bridge.async_load()
    hass.data.setdefault(f"{DOMAIN}_bridge", {})[entry.entry_id] = bridge

    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(
        hass, entry, PLATFORMS
    ):
        client = hass.data[DOMAIN].pop(entry.entry_id)
        await client.close()
        bridge = hass.data.get(f"{DOMAIN}_bridge", {}).pop(entry.entry_id, None)
        if bridge:
            bridge.async_unload()

    return unload_ok


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when the Sonos bridge selection changes."""
    await hass.config_entries.async_reload(entry.entry_id)
