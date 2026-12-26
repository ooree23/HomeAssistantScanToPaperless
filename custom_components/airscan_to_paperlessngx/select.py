"""Select entity for AirScan content type configuration."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirScanConfigEntry, ScanToPaperlessRuntime, signal_state_updated
from .const import CONTENT_TYPE_OPTIONS, CONF_CONTENT_TYPE


async def async_setup_entry(
        hass: HomeAssistant,
        entry: AirScanConfigEntry,
        async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up AirScan content type select entity."""
    runtime = entry.runtime_data
    async_add_entities([
        AirScanContentTypeSelect(entry, runtime),
        AirScanResolutionSelect(entry, runtime),
    ])


class AirScanContentTypeSelect(SelectEntity):
    """Configurable content type for eSCL scan jobs."""

    _attr_has_entity_name = True
    _attr_translation_key = "content_type"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(CONTENT_TYPE_OPTIONS)

    def __init__(
            self,
            entry: AirScanConfigEntry,
            runtime: ScanToPaperlessRuntime,
    ) -> None:
        """Initialize the select entity."""
        self._entry = entry
        self._runtime = runtime
        self._attr_unique_id = f"{entry.entry_id}_content_type"
        self._attr_device_info = runtime.get_device_info()

    @property
    def current_option(self) -> str | None:
        """Return currently selected content type."""
        return self._runtime.content_type

    async def async_select_option(self, option: str) -> None:
        """Update content type on runtime and eSCL client."""
        if option not in CONTENT_TYPE_OPTIONS:
            return
        self._runtime.content_type = option
        self._runtime.scanner_client.set_scan_settings(content_type=option)
        if self._entry.data.get(CONF_CONTENT_TYPE) != option:
            self.hass.config_entries.async_update_entry(
                self._entry,
                data={**self._entry.data, CONF_CONTENT_TYPE: option},
            )
        self._runtime._notify_state_changed()

    async def async_added_to_hass(self) -> None:
        """Subscribe to state updates."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_state_updated(self._runtime.entry_id),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        """Refresh state."""
        self._attr_device_info = self._runtime.get_device_info()
        self.async_write_ha_state()


class AirScanResolutionSelect(SelectEntity):
    """Configurable resolution from eSCL SupportedResolutions."""

    _attr_has_entity_name = True
    _attr_translation_key = "resolution"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
            self,
            entry: AirScanConfigEntry,
            runtime: ScanToPaperlessRuntime,
    ) -> None:
        """Initialize the resolution select entity."""
        self._entry = entry
        self._runtime = runtime
        self._attr_unique_id = f"{entry.entry_id}_resolution"
        self._attr_device_info = runtime.get_device_info()

    @property
    def options(self) -> list[str]:
        """Return resolutions reported by the scanner."""
        return self._runtime.supported_resolutions or ["300x300"]

    @property
    def current_option(self) -> str | None:
        """Return currently selected resolution."""
        return self._runtime.resolution

    async def async_select_option(self, option: str) -> None:
        """Update resolution on runtime and eSCL client."""
        if option not in self.options:
            return
        self._runtime.resolution = option
        self._runtime.scanner_client.set_scan_settings(resolution=option)
        self._runtime._notify_state_changed()

    async def async_added_to_hass(self) -> None:
        """Subscribe to state updates."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_state_updated(self._runtime.entry_id),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        """Refresh options and state."""
        self._attr_device_info = self._runtime.get_device_info()
        self.async_write_ha_state()