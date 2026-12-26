"""Image entity for AirScan to Paperless-ngx."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.const import EntityCategory

from . import AirScanConfigEntry, ScanToPaperlessRuntime, signal_state_updated

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
        hass: HomeAssistant,
        entry: AirScanConfigEntry,
        async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up AirScan scanner icon image entity."""
    runtime = entry.runtime_data
    async_add_entities([AirScanScannerImage(hass, entry, runtime)])


class AirScanScannerImage(ImageEntity):
    """Representation of the scanner icon from eSCL IconURI."""

    _attr_has_entity_name = True
    _attr_translation_key = "scanner_icon"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
            self,
            hass: HomeAssistant,
            entry: AirScanConfigEntry,
            runtime: ScanToPaperlessRuntime,
    ) -> None:
        """Initialize the image entity."""
        super().__init__(hass)
        self._runtime = runtime
        self._attr_unique_id = f"{entry.entry_id}_scanner_icon"
        self._attr_device_info = runtime.get_device_info()
        self._attr_image_url = runtime.icon_uri
        if runtime.icon_uri:
            self._attr_image_last_updated = datetime.now(timezone.utc)

    async def async_added_to_hass(self) -> None:
        """Subscribe to state updates."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_state_updated(self._runtime.entry_id),
                self._handle_update,
            )
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes for the scanner image entity."""
        attrs: dict[str, Any] = {}
        if self._runtime.icon_uri:
            attrs["icon_uri"] = self._runtime.icon_uri
        return attrs

    @callback
    def _handle_update(self) -> None:
        """Refresh image state when icon_uri changes."""
        self._attr_device_info = self._runtime.get_device_info()
        new_uri = self._runtime.icon_uri
        if new_uri and new_uri != self._attr_image_url:
            self._attr_image_url = new_uri
            self._attr_image_last_updated = datetime.now(timezone.utc)
        elif not new_uri:
            self._attr_image_url = None
        self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        """Download image bytes if needed by Home Assistant."""
        url = self._runtime.icon_uri
        if not url:
            return None
        try:
            async with self._runtime.session.get(url, timeout=10) as resp:
                if resp.status == 200:
                    self._attr_content_type = resp.content_type or "image/png"
                    return await resp.read()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Impossible de télécharger l'icône (%s) : %s", url, err)
        return None