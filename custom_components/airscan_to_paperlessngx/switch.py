"""Switch entities for AirScan to Paperless-ngx configuration."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirScanConfigEntry, ScanToPaperlessRuntime, signal_state_updated
from .const import (
    CONF_AUTO_INSTALL_SENTENCES,
    CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE,
)


async def async_setup_entry(
        hass: HomeAssistant,
        entry: AirScanConfigEntry,
        async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up AirScan config switches."""
    runtime = entry.runtime_data
    async_add_entities([AutoInstallSentencesSwitch(entry, runtime)])


class AutoInstallSentencesSwitch(SwitchEntity):
    """Two-way bound config switch for CONF_AUTO_INSTALL_SENTENCES."""

    _attr_has_entity_name = True
    _attr_translation_key = "auto_install_sentences"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
            self,
            entry: AirScanConfigEntry,
            runtime: ScanToPaperlessRuntime,
    ) -> None:
        """Initialize the switch."""
        self._entry = entry
        self._runtime = runtime
        self._attr_unique_id = f"{entry.entry_id}_{CONF_AUTO_INSTALL_SENTENCES}"
        self._attr_device_info = runtime.get_device_info()

    @property
    def is_on(self) -> bool:
        """Return current setting value from config entry."""
        return bool(
            self._entry.data.get(
                CONF_AUTO_INSTALL_SENTENCES,
                CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE,
            )
        )

    async def _set_value(self, value: bool) -> None:
        """Persist value to config entry and notify entities."""
        if self.is_on != value:
            self.hass.config_entries.async_update_entry(
                self._entry,
                data={**self._entry.data, CONF_AUTO_INSTALL_SENTENCES: value},
            )
        self._runtime._notify_state_changed()

    async def async_turn_on(self, **kwargs: object) -> None:
        """Enable auto install sentences."""
        await self._set_value(True)

    async def async_turn_off(self, **kwargs: object) -> None:
        """Disable auto install sentences."""
        await self._set_value(False)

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
        """Refresh state and device info."""
        self._attr_device_info = self._runtime.get_device_info()
        self.async_write_ha_state()