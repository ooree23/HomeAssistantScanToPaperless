"""AirScan (eSCL) to Paperless-ngx integration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    ServiceCall,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store

from .const import (
    CONF_AUTO_INSTALL_SENTENCES,
    CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE,
    CONF_CONTENT_TYPE,
    CONF_PAPERLESS_HOST,
    CONF_PAPERLESS_PORT,
    CONF_PAPERLESS_SERVER_TRACKER,
    CONF_PAPERLESS_SSL,
    CONF_SCANNER_HOST,
    CONF_SCANNER_TRACKER,
    CONTENT_TYPE_OPTIONS,
    DEFAULT_CONTENT_TYPE,
    DEFAULT_NAME,
    DEFAULT_PAPERLESS_PORT,
    DEFAULT_PAPERLESS_SSL,
    DOMAIN,
    PENDING_DIR_NAME,
    RETRY_INTERVAL,
    SERVICE_PARAM_PAGES,
    SERVICE_RETRY_PENDING,
    SERVICE_SCAN,
    STEP_IDLE,
    STEP_SCANNING,
    STEP_UPLOADING,
    STORAGE_VERSION,
)
from .intent import async_setup_intents
from .services.custom_sentences_installer import (
    async_install_sentences,
    async_uninstall_sentences,
)
from .services.escl_client import (
    DEFAULT_ESCL_VERSION,
    EsclScannerClient,
)
from .services.paperless_client import PaperlessClient

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.IMAGE,
    Platform.SELECT,
    Platform.UPDATE,
    Platform.SWITCH,
]

ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_DELAY_SECONDS = "delay_seconds"

DEFAULT_PAGES = 1
DEFAULT_DELAY_SECONDS = 15

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
SCAN_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): selector.ConfigEntrySelector(
            selector.ConfigEntrySelectorConfig(integration=DOMAIN)
        ),
        vol.Optional(SERVICE_PARAM_PAGES, default=DEFAULT_PAGES): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=50)
        ),
        vol.Optional(ATTR_DELAY_SECONDS, default=DEFAULT_DELAY_SECONDS): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=300)
        ),
    }
)
RETRY_PENDING_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): selector.ConfigEntrySelector(
            selector.ConfigEntrySelectorConfig(integration=DOMAIN)
        ),
    }
)


def _clean_host(raw_host: str | None) -> str | None:
    """Normalize an IP address or hostname/domain string."""
    if not raw_host:
        return None
    cleaned = raw_host.strip()
    if not cleaned:
        return None
    if "://" in cleaned:
        parsed = urlparse(cleaned)
        if parsed.hostname:
            return parsed.hostname
    return cleaned.split("/")[0].strip() or None


def _normalize_content_type(value: Any) -> str:
    """Return a valid eSCL ContentType value."""
    if isinstance(value, str) and value in CONTENT_TYPE_OPTIONS:
        return value
    return DEFAULT_CONTENT_TYPE


def signal_state_updated(entry_id: str) -> str:
    """Return dispatcher signal name for a config entry."""
    return f"{DOMAIN}_state_updated_{entry_id}"


@dataclass
class ScanToPaperlessRuntime:
    """Runtime coordinator for AirScan to Paperless-ngx."""

    hass: HomeAssistant
    entry_id: str
    session: aiohttp.ClientSession
    scanner_tracker: str | None
    scanner_host: str | None
    paperless_server_tracker: str | None
    paperless_host: str | None
    pending_dir: Path
    store: Store[dict[str, int]]
    scanner_client: EsclScannerClient
    paperless_client: PaperlessClient
    content_type: str = DEFAULT_CONTENT_TYPE
    scanner_name: str = "AirScanner (eSCL)"
    printer_mac: str | None = None
    paperless_server_mac: str | None = None
    paperless_version: str | None = None
    escl_version: str = DEFAULT_ESCL_VERSION
    current_step: str = STEP_IDLE
    total_scanned: int = 0
    total_sent: int = 0
    icon_uri: str | None = None
    resolution: str = "300x300"
    supported_resolutions: list[str] = field(default_factory=lambda: ["300x300"])

    def _get_paperless_url(self) -> str | None:
        """Build the Paperless-ngx web UI URL if host/IP is available."""
        server_host = self._get_paperless_host()
        if not server_host:
            return None

        use_ssl = bool(getattr(self.paperless_client, "ssl", DEFAULT_PAPERLESS_SSL))
        port = int(getattr(self.paperless_client, "port", DEFAULT_PAPERLESS_PORT))
        scheme = "https" if use_ssl else "http"

        default_port = 443 if use_ssl else 80
        host_part = server_host if port == default_port else f"{server_host}:{port}"
        return f"{scheme}://{host_part}"

    def get_device_info(self) -> DeviceInfo:
        """Build DeviceInfo with hardware (printer) and software (Paperless version)."""
        connections: set[tuple[str, str]] = set()
        if self.printer_mac:
            connections.add((dr.CONNECTION_NETWORK_MAC, self.printer_mac.lower()))
        # if self.paperless_server_mac:
        #    connections.add((dr.CONNECTION_NETWORK_MAC, self.paperless_server_mac.lower()))

        return DeviceInfo(
            identifiers={(DOMAIN, self.entry_id)},
            connections=connections,
            name=DEFAULT_NAME,
            manufacturer=None,
            model=self.scanner_name,
            hw_version=self.scanner_name,
            sw_version=f"Paperless {self.paperless_version}" if self.paperless_version else None,
            configuration_url=self._get_paperless_url(),
        )

    def get_pending_count(self) -> int:
        """Count PDF files waiting in the pending folder."""
        return self.paperless_client.get_pending_count()

    def _notify_state_changed(self) -> None:
        """Notify all listening entities that state values changed."""
        self._sync_device_registry()
        async_dispatcher_send(self.hass, signal_state_updated(self.entry_id))

    def _set_step(self, step: str) -> None:
        """Update current step and notify sensors."""
        self.current_step = step
        self._notify_state_changed()

    async def _save_counters(self) -> None:
        """Persist scan and upload counters to HA storage."""
        await self.store.async_save(
            {
                "total_scanned": self.total_scanned,
                "total_sent": self.total_sent,
            }
        )

    def _get_entity_ip(self, entity_id: str | None) -> str | None:
        """Extract IP address from a device_tracker entity if available."""
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return None
        for attr in ("ip_address", "ip", "host"):
            ip_val = state.attributes.get(attr)
            if isinstance(ip_val, str) and ip_val.strip():
                return ip_val.strip()
        return None

    def _get_entity_mac(self, entity_id: str | None) -> str | None:
        """Extract MAC address from a device_tracker entity if available."""
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return None
        for attr in ("mac_address", "mac"):
            mac_val = state.attributes.get(attr)
            if isinstance(mac_val, str) and mac_val.strip():
                return mac_val.strip().lower().replace("-", ":")
        return None

    def _get_scanner_host(self) -> str | None:
        """Resolve printer IP or domain/hostname."""
        if self.scanner_host:
            return _clean_host(self.scanner_host)
        return self._get_entity_ip(self.scanner_tracker)

    def _get_paperless_host(self) -> str | None:
        """Resolve Paperless server IP or domain/hostname."""
        if self.paperless_host:
            return _clean_host(self.paperless_host)
        return self._get_entity_ip(self.paperless_server_tracker)

    def _sync_paperless_ip(self) -> str | None:
        """Sync Paperless client host/IP and return it."""
        server_host = self._get_paperless_host()
        self.paperless_client.set_server_ip(server_host)
        return server_host

    async def async_refresh_scanner_name(self) -> None:
        """Refresh scanner name, eSCL version, and MAC address from tracker/eSCL."""
        scanner_host = self._get_scanner_host()
        if not scanner_host:
            return

        changed = False

        new_mac = self._get_entity_mac(self.scanner_tracker)
        if new_mac and new_mac != self.printer_mac:
            self.printer_mac = new_mac
            changed = True

        new_paperless_mac = self._get_entity_mac(self.paperless_server_tracker)
        if new_paperless_mac and new_paperless_mac != self.paperless_server_mac:
            self.paperless_server_mac = new_paperless_mac
            changed = True

        new_name, detected_version = await self.scanner_client.async_get_scanner_details(
            scanner_host
        )
        if new_name and new_name != self.scanner_name:
            self.scanner_name = new_name
            changed = True

        if self.scanner_client.icon_uri and self.scanner_client.icon_uri != self.icon_uri:
            self.icon_uri = self.scanner_client.icon_uri
            _LOGGER.debug(f"Go image uri : {self.icon_uri}")
            changed = True

        if detected_version and detected_version != self.escl_version:
            self.escl_version = detected_version
            self.scanner_client.set_scan_settings(version=detected_version)

        new_resolutions = list(self.scanner_client.supported_resolutions)
        if new_resolutions and new_resolutions != self.supported_resolutions:
            self.supported_resolutions = new_resolutions
            changed = True

        if self.scanner_client.resolution and self.scanner_client.resolution != self.resolution:
            self.resolution = self.scanner_client.resolution
            changed = True

        if changed:
            self._notify_state_changed()

    async def async_refresh_paperless_version(self) -> None:
        """Refresh Paperless-ngx version if available."""
        self._sync_paperless_ip()
        version = await self.paperless_client.async_fetch_version()
        if version and version != self.paperless_version:
            self.paperless_version = version
            self._notify_state_changed()

    async def async_refresh_tracker_info(self) -> None:
        """Refresh scanner and Paperless info when trackers become available or change."""
        await self.async_refresh_scanner_name()
        await self.async_refresh_paperless_version()
        self._notify_state_changed()

    async def async_scan_and_send(
            self,
            *,
            pages: int = DEFAULT_PAGES,
            delay_seconds: float = DEFAULT_DELAY_SECONDS,
    ) -> None:
        """Scan 1 or more pages via eSCL and send PDF(s) to Paperless-ngx."""
        scanner_host = self._get_scanner_host()
        if not scanner_host:
            source_desc = self.scanner_tracker or self.scanner_host or "inconnu"
            raise HomeAssistantError(
                f"Impossible de récupérer l'adresse de l'imprimante via '{source_desc}'."
            )

        await self.async_refresh_scanner_name()

        self._set_step(STEP_SCANNING)
        try:
            merged_pdf, pages_count = await self.scanner_client.async_scan_merged_pdf(
                scanner_host,
                max_pages=pages,
                inter_page_delay_s=delay_seconds,
                version=self.escl_version,
                content_type=self.content_type,
                on_step_change=self._set_step,
            )
        except Exception:
            self._set_step(STEP_IDLE)
            raise

        self.total_scanned += pages_count
        await self._save_counters()
        self._notify_state_changed()

        server_host = self._sync_paperless_ip()
        if not server_host:
            await self.paperless_client.async_save_pending_pdf(
                merged_pdf, reason="paperless_ip_unavailable"
            )
            self._set_step(STEP_IDLE)
            self._notify_state_changed()
            raise HomeAssistantError(
                "Adresse du serveur Paperless indisponible : le PDF a été mis en attente locale."
            )

        self._set_step(STEP_UPLOADING)
        try:
            sent = await self.paperless_client.async_upload_pdf(merged_pdf)
        finally:
            self._set_step(STEP_IDLE)

        if self.paperless_client.last_version:
            self.paperless_version = self.paperless_client.last_version

        if not sent:
            await self.paperless_client.async_save_pending_pdf(
                merged_pdf, reason="paperless_upload_failed"
            )
            self._notify_state_changed()
            raise HomeAssistantError(
                "Échec de l'envoi vers Paperless-ngx : le PDF a été mis en attente locale."
            )

        self.total_sent += 1
        await self._save_counters()
        self._notify_state_changed()

    async def async_retry_pending(self) -> None:
        """Retry sending any locally queued PDFs to Paperless-ngx."""
        server_host = self._sync_paperless_ip()
        if not server_host:
            await self.paperless_client.async_refresh_pending_count()
            self._notify_state_changed()
            return

        self._set_step(STEP_UPLOADING)
        try:
            sent_count = await self.paperless_client.async_retry_pending()
        finally:
            self._set_step(STEP_IDLE)

        if self.paperless_client.last_version:
            self.paperless_version = self.paperless_client.last_version

        if sent_count > 0:
            self.total_sent += sent_count
            await self._save_counters()
        self._notify_state_changed()

    def _sync_device_registry(self) -> None:
        """Push updated DeviceInfo attributes to Home Assistant's device registry."""
        dev_reg = dr.async_get(self.hass)
        info = self.get_device_info()
        dev_reg.async_get_or_create(
            config_entry_id=self.entry_id,
            **info.as_dict(),
        )


type AirScanConfigEntry = ConfigEntry[ScanToPaperlessRuntime]


async def _async_reload_entry(hass: HomeAssistant, entry: AirScanConfigEntry) -> None:
    """Reload config entry when configuration data changes."""
    await hass.config_entries.async_reload(entry.entry_id)


def _resolve_target_runtimes(
        hass: HomeAssistant, entry_id: str | None
) -> list[ScanToPaperlessRuntime]:
    """Resolve target runtime(s) for a service call."""
    loaded_entries: list[AirScanConfigEntry] = [
        e
        for e in hass.config_entries.async_loaded_entries(DOMAIN)
        if getattr(e, "runtime_data", None) is not None
    ]
    if not loaded_entries:
        raise ServiceValidationError(
            f"Aucune instance active de {DEFAULT_NAME} n'est configurée."
        )

    if entry_id:
        for entry in loaded_entries:
            if entry.entry_id == entry_id:
                return [entry.runtime_data]
        raise ServiceValidationError(
            f"Entrée de configuration introuvable ou inactive : {entry_id}"
        )

    if len(loaded_entries) == 1:
        return [loaded_entries[0].runtime_data]

    raise ServiceValidationError(
        "Plusieurs instances sont configurées : précisez 'config_entry_id' lors de l'appel du service."
    )


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up component-level resources such as custom Assist sentences and services."""
    hass.data.setdefault(DOMAIN, {}).setdefault("global", {})
    await async_setup_intents(hass)

    async def _handle_scan(call: ServiceCall) -> None:
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        pages = int(call.data.get(SERVICE_PARAM_PAGES, DEFAULT_PAGES))
        delay_seconds = float(call.data.get(ATTR_DELAY_SECONDS, DEFAULT_DELAY_SECONDS))
        for runtime in _resolve_target_runtimes(hass, entry_id):
            await runtime.async_scan_and_send(pages=pages, delay_seconds=delay_seconds)

    async def _handle_retry_pending(call: ServiceCall) -> None:
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        for runtime in _resolve_target_runtimes(hass, entry_id):
            await runtime.async_retry_pending()

    hass.services.async_register(
        DOMAIN,
        SERVICE_SCAN,
        _handle_scan,
        schema=SCAN_SERVICE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RETRY_PENDING,
        _handle_retry_pending,
        schema=RETRY_PENDING_SERVICE_SCHEMA,
    )

    return True


async def async_setup_entry(hass: HomeAssistant, entry: AirScanConfigEntry) -> bool:
    """Set up AirScan to Paperless-ngx from a config entry."""
    session = async_get_clientsession(hass)
    pending_dir = Path(hass.config.path(DOMAIN, PENDING_DIR_NAME))
    store: Store[dict[str, int]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}")
    saved_data = await store.async_load() or {}

    scanner_tracker = entry.data.get(CONF_SCANNER_TRACKER)
    scanner_host = entry.data.get(CONF_SCANNER_HOST)
    paperless_tracker = entry.data.get(CONF_PAPERLESS_SERVER_TRACKER)
    paperless_host = entry.data.get(CONF_PAPERLESS_HOST)
    content_type = _normalize_content_type(
        entry.data.get(CONF_CONTENT_TYPE, DEFAULT_CONTENT_TYPE)
    )

    scanner_client = EsclScannerClient(
        session,
        version=DEFAULT_ESCL_VERSION,
        content_type=content_type,
    )
    paperless_client = PaperlessClient(
        session=session,
        server_ip=None,
        port=entry.data.get(CONF_PAPERLESS_PORT, DEFAULT_PAPERLESS_PORT),
        ssl=entry.data.get(CONF_PAPERLESS_SSL, DEFAULT_PAPERLESS_SSL),
        api_key=entry.data[CONF_API_KEY],
        pending_dir=pending_dir,
    )

    runtime = ScanToPaperlessRuntime(
        hass=hass,
        entry_id=entry.entry_id,
        session=session,
        scanner_tracker=scanner_tracker,
        scanner_host=scanner_host,
        paperless_server_tracker=paperless_tracker,
        paperless_host=paperless_host,
        pending_dir=pending_dir,
        store=store,
        scanner_client=scanner_client,
        paperless_client=paperless_client,
        content_type=content_type,
        total_scanned=int(saved_data.get("total_scanned", 0)),
        total_sent=int(saved_data.get("total_sent", 0)),
    )
    entry.runtime_data = runtime
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    await paperless_client.async_refresh_pending_count()

    await runtime.async_refresh_tracker_info()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    runtime._sync_device_registry()

    tracked_entities = [
        entity_id for entity_id in (scanner_tracker, paperless_tracker) if entity_id
    ]
    if tracked_entities:

        @callback
        def _on_tracker_changed(_event: Event[EventStateChangedData]) -> None:
            """Refresh scanner/Paperless info when tracker entities change."""
            hass.async_create_task(runtime.async_refresh_tracker_info())

        entry.async_on_unload(
            async_track_state_change_event(
                hass,
                tracked_entities,
                _on_tracker_changed,
            )
        )

    @callback
    def _schedule_retry_pending(_now: datetime) -> None:
        """Schedule retry of pending scans safely on the event loop."""
        hass.async_create_task(runtime.async_retry_pending())

    entry.async_on_unload(
        async_track_time_interval(
            hass,
            _schedule_retry_pending,
            RETRY_INTERVAL,
        )
    )

    """Install sentences only if user required it"""
    auto_install_sentences = bool(
        entry.data.get(
            CONF_AUTO_INSTALL_SENTENCES,
            CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE,
        )
    )
    if auto_install_sentences:
        _LOGGER.debug("User allowed auto installing sentences")
        needs_restart = await async_install_sentences(hass)
        hass.data.setdefault(DOMAIN, {}).setdefault("global", {})[
            "needs_restart"
        ] = needs_restart
    else:
        _LOGGER.debug("User didn't allow auto installing sentences")
    runtime._notify_state_changed()

    return True


async def async_unload_entry(hass: HomeAssistant, entry: AirScanConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: AirScanConfigEntry) -> None:
    """Handle removal of a config entry."""
    auto_install_sentences = bool(
        entry.data.get(
            CONF_AUTO_INSTALL_SENTENCES,
            CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE,
        )
    )
    if auto_install_sentences:
        _LOGGER.debug(
            "User allowed auto managing sentences : removing installed custom_sentences."
        )
        await async_uninstall_sentences(hass)
    else:
        _LOGGER.debug(
            "Auto management of sentences disabled : keeping custom_sentences files."
        )

    entry_store: Store[dict[str, int]] = Store(
        hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}"
    )
    await entry_store.async_remove()

    remaining_entries = [
        e for e in hass.config_entries.async_entries(DOMAIN) if e.entry_id != entry.entry_id
    ]
    if not remaining_entries:
        sentence_store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}_sentences"
        )
        await sentence_store.async_remove()