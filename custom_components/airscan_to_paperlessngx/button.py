"""Button entity for AirScan to Paperless-ngx."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirScanConfigEntry
from .const import DOMAIN, SERVICE_PARAM_PAGES, SERVICE_SCAN

SCAN_PAGE_COUNTS: tuple[int, ...] = (1, 2, 3, 4, 5)


async def async_setup_entry(
        hass: HomeAssistant,
        entry: AirScanConfigEntry,
        async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up AirScan button entities."""
    async_add_entities(
        [AirScanTriggerButton(entry, pages) for pages in SCAN_PAGE_COUNTS]
    )


class AirScanTriggerButton(ButtonEntity):
    """Button that triggers the airscan_to_paperlessngx.scan service for N pages."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:scanner"

    def __init__(self, entry: AirScanConfigEntry, pages: int) -> None:
        """Initialize the button."""
        self._pages = pages
        self._attr_name = (
            "Scanner 1 page" if pages == 1 else f"Scanner {pages} pages"
        )
        self._attr_unique_id = (
            f"{entry.entry_id}_scan_button"
            if pages == 1
            else f"{entry.entry_id}_scan_button_{pages}_pages"
        )
        self._attr_device_info = entry.runtime_data.get_device_info()

    async def async_press(self) -> None:
        """Call the scan service when pressed."""
        await self.hass.services.async_call(
            DOMAIN,
            SERVICE_SCAN,
            {SERVICE_PARAM_PAGES: self._pages},
            blocking=True,
        )