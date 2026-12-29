"""Sensor entities for AirScan to Paperless-ngx."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.const import EntityCategory

from . import AirScanConfigEntry, ScanToPaperlessRuntime, signal_state_updated
from .const import STEP_IDLE, STEP_SCANNING, STEP_WAITING_FOR_NEW_PAGE, STEP_UPLOADING


@dataclass(frozen=True, kw_only=True)
class AirScanSensorDescription(SensorEntityDescription):
    """Describe an AirScan to Paperless-ngx sensor."""

    value_fn: Callable[[ScanToPaperlessRuntime], str | int | None]


SENSOR_DESCRIPTIONS: tuple[AirScanSensorDescription, ...] = (
    AirScanSensorDescription(
        key="scanner_name",
        translation_key="scanner_name",
        icon="mdi:scanner",
        value_fn=lambda rt: rt.scanner_name,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AirScanSensorDescription(
        key="current_step",
        translation_key="current_step",
        icon="mdi:progress-clock",
        value_fn=lambda rt: rt.current_step,
        device_class=SensorDeviceClass.ENUM,
        options=[STEP_IDLE, STEP_SCANNING, STEP_WAITING_FOR_NEW_PAGE, STEP_UPLOADING],
    ),
    AirScanSensorDescription(
        key="pending_count",
        translation_key="pending_count",
        icon="mdi:tray-full",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda rt: rt.get_pending_count(),
    ),
    AirScanSensorDescription(
        key="total_scanned",
        translation_key="total_scanned",
        icon="mdi:file-document-plus-outline",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda rt: rt.total_scanned,
    ),
    AirScanSensorDescription(
        key="total_sent",
        translation_key="total_sent",
        icon="mdi:cloud-check-outline",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda rt: rt.total_sent,
    ),
    AirScanSensorDescription(
        key="paperless_version",
        translation_key="paperless_version",
        icon="mdi:tag-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda rt: rt.paperless_version,
    ),
    AirScanSensorDescription(
        key="escl_version",
        translation_key="escl_version",
        icon="mdi:file-document-check-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda rt: rt.escl_version,
    ),
)


async def async_setup_entry(
        hass: HomeAssistant,
        entry: AirScanConfigEntry,
        async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up AirScan sensors."""
    runtime = entry.runtime_data
    async_add_entities(
        AirScanSensor(entry, runtime, description) for description in SENSOR_DESCRIPTIONS
    )


class AirScanSensor(SensorEntity):
    """Representation of an AirScan to Paperless-ngx sensor."""

    _attr_has_entity_name = True
    entity_description: AirScanSensorDescription

    def __init__(
            self,
            entry: AirScanConfigEntry,
            runtime: ScanToPaperlessRuntime,
            description: AirScanSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        self.entity_description = description
        self._runtime = runtime
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = runtime.get_device_info()

    @property
    def native_value(self) -> str | int | None:
        """Return the current sensor value."""
        return self.entity_description.value_fn(self._runtime)

    async def async_added_to_hass(self) -> None:
        """Subscribe to state updates when added to HA."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_state_updated(self._runtime.entry_id),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        """Refresh device info and entity state."""
        self._attr_device_info = self._runtime.get_device_info()
        self.async_write_ha_state()