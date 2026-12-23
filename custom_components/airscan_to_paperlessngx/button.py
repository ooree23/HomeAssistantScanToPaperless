"""Button entity for AirScan to Paperless-ngx."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirScanConfigEntry
from .const import DEFAULT_NAME, DOMAIN, SERVICE_SCAN


async def async_setup_entry(
        hass: HomeAssistant,
        entry: AirScanConfigEntry,
        async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up AirScan button entity."""
    async_add_entities([AirScanTriggerButton(entry)])


class AirScanTriggerButton(ButtonEntity):
    """Button that triggers the airscan_to_paperlessngx.scan service."""

    _attr_has_entity_name = True
    _attr_name = "Scanner 1 page"
    _attr_icon = "mdi:scanner"

    def __init__(self, entry: AirScanConfigEntry) -> None:
        """Initialize the button."""
        self._attr_unique_id = f"{entry.entry_id}_scan_button"
        self._attr_device_info = entry.runtime_data.get_device_info()

    async def async_press(self) -> None:
        """Call the scan service when pressed."""
        await self.hass.services.async_call(
            DOMAIN,
            SERVICE_SCAN,
            blocking=True,
        )