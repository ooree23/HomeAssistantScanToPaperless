"""AirScan (eSCL) to Paperless-ngx integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
from pathlib import Path

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store

from .const import (
    CONF_PAPERLESS_PORT,
    CONF_PAPERLESS_SERVER_TRACKER,
    CONF_PAPERLESS_SSL,
    CONF_PRINTER_TRACKER,
    CONF_SYNC_SCANNER_OCR,
    DEFAULT_NAME,
    DEFAULT_PAPERLESS_PORT,
    DEFAULT_PAPERLESS_SSL,
    DEFAULT_SYNC_SCANNER_OCR,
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
from .services.custom_sentences_installer import install_sentences
from .services.escl_client import EsclScannerClient
from .services.paperless_client import PaperlessClient

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SENSOR]

ATTR_DELAY_SECONDS = "delay_seconds"

DEFAULT_PAGES = 1
DEFAULT_DELAY_SECONDS = 15

SCAN_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Optional(SERVICE_PARAM_PAGES, default=DEFAULT_PAGES): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=50)
        ),
        vol.Optional(ATTR_DELAY_SECONDS, default=DEFAULT_DELAY_SECONDS): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=300)
        ),
    }
)


def signal_state_updated(entry_id: str) -> str:
    """Return dispatcher signal name for a config entry."""
    return f"{DOMAIN}_state_updated_{entry_id}"


@dataclass
class ScanToPaperlessRuntime:
    """Runtime coordinator for AirScan to Paperless-ngx."""

    hass: HomeAssistant
    entry_id: str
    session: aiohttp.ClientSession
    printer_tracker: str
    paperless_server_tracker: str
    pending_dir: Path
    store: Store[dict[str, int]]
    scanner_client: EsclScannerClient
    paperless_client: PaperlessClient
    scanner_name: str = "AirScanner (eSCL)"
    printer_mac: str | None = None
    paperless_server_mac: str | None = None
    paperless_version: str | None = None
    current_step: str = STEP_IDLE
    total_scanned: int = 0
    total_sent: int = 0

    def _get_paperless_url(self) -> str | None:
        """Build the Paperless-ngx web UI URL if IP is available."""
        server_ip = self._get_entity_ip(self.paperless_server_tracker)
        if not server_ip:
            return None

        use_ssl = bool(getattr(self.paperless_client, "ssl", DEFAULT_PAPERLESS_SSL))
        port = int(getattr(self.paperless_client, "port", DEFAULT_PAPERLESS_PORT))
        scheme = "https" if use_ssl else "http"

        default_port = 443 if use_ssl else 80
        host_part = server_ip if port == default_port else f"{server_ip}:{port}"
        return f"{scheme}://{host_part}"

    def get_device_info(self) -> DeviceInfo:
        """Build DeviceInfo with hardware (printer) and software (Paperless version)."""
        connections: set[tuple[str, str]] = set()
        if self.printer_mac:
            connections.add((dr.CONNECTION_NETWORK_MAC, self.printer_mac.lower()))
        if self.paperless_server_mac:
            connections.add((dr.CONNECTION_NETWORK_MAC, self.paperless_server_mac.lower()))

        return DeviceInfo(
            identifiers={(DOMAIN, self.entry_id)},
            connections=connections,
            name=DEFAULT_NAME,
            manufacturer="AirScan eSCL by ooree23",
            model=self.scanner_name,
            hw_version=self.scanner_name,
            sw_version=f"Paperless {self.paperless_version}",
            configuration_url=self._get_paperless_url(),
        )

    def get_pending_count(self) -> int:
        """Count PDF files waiting in the pending folder."""
        return self.paperless_client.get_pending_count()

    def _notify_state_changed(self) -> None:
        """Notify all listening entities that state values changed."""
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

    def _get_entity_ip(self, entity_id: str) -> str | None:
        """Extract IP address from a device_tracker entity if available."""
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return None
        for attr in ("ip_address", "ip"):
            ip_val = state.attributes.get(attr)
            if isinstance(ip_val, str) and ip_val.strip():
                return ip_val.strip()
        return None

    def _get_entity_mac(self, entity_id: str) -> str | None:
        """Extract MAC address from a device_tracker entity if available."""
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return None
        for attr in ("mac_address", "mac"):
            mac_val = state.attributes.get(attr)
            if isinstance(mac_val, str) and mac_val.strip():
                return mac_val.strip().lower().replace("-", ":")
        return None

    def _sync_paperless_ip(self) -> str | None:
        """Sync Paperless client IP from tracker and return it."""
        server_ip = self._get_entity_ip(self.paperless_server_tracker)
        self.paperless_client.set_server_ip(server_ip)
        return server_ip

    async def async_refresh_scanner_name(self) -> None:
        """Refresh scanner name and MAC address from tracker/eSCL."""
        printer_ip = self._get_entity_ip(self.printer_tracker)
        if not printer_ip:
            return

        changed = False

        new_mac = self._get_entity_mac(self.printer_tracker)
        if new_mac and new_mac != self.printer_mac:
            self.printer_mac = new_mac
            changed = True

        new_paperless_mac = self._get_entity_mac(self.paperless_server_tracker)
        if new_paperless_mac and new_paperless_mac != self.paperless_server_mac:
            self.paperless_server_mac = new_paperless_mac
            changed = True

        new_name = await self.scanner_client.async_get_scanner_info(printer_ip)
        if new_name and new_name != self.scanner_name:
            self.scanner_name = new_name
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
        printer_ip = self._get_entity_ip(self.printer_tracker)
        if not printer_ip:
            raise HomeAssistantError(
                f"Impossible de récupérer l'IP de l'imprimante via '{self.printer_tracker}'."
            )

        await self.async_refresh_scanner_name()

        self._set_step(STEP_SCANNING)
        try:
            merged_pdf, pages_count = await self.scanner_client.async_scan_merged_pdf(
                printer_ip,
                max_pages=pages,
                inter_page_delay_s=delay_seconds,
            )
        except Exception:
            self._set_step(STEP_IDLE)
            raise

        self.total_scanned += pages_count
        await self._save_counters()
        self._notify_state_changed()

        server_ip = self._sync_paperless_ip()
        if not server_ip:
            self.paperless_client.save_pending_pdf(
                merged_pdf, reason="paperless_ip_unavailable"
            )
            self._set_step(STEP_IDLE)
            self._notify_state_changed()
            raise HomeAssistantError(
                "IP du serveur Paperless indisponible : le PDF a été mis en attente locale."
            )

        self._set_step(STEP_UPLOADING)
        try:
            sent = await self.paperless_client.async_upload_pdf(merged_pdf)
        finally:
            self._set_step(STEP_IDLE)

        if self.paperless_client.last_version:
            self.paperless_version = self.paperless_client.last_version

        if not sent:
            self.paperless_client.save_pending_pdf(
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
        server_ip = self._sync_paperless_ip()
        if not server_ip:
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


type AirScanConfigEntry = ConfigEntry[ScanToPaperlessRuntime]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up component-level resources such as custom Assist sentences."""
    domain_data = hass.data.setdefault(DOMAIN, {}).setdefault("global", {})
    needs_restart = await hass.async_add_executor_job(install_sentences, hass)
    domain_data["needs_restart"] = needs_restart
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AirScanConfigEntry) -> bool:
    """Set up AirScan to Paperless-ngx from a config entry."""
    session = async_get_clientsession(hass)
    pending_dir = Path(hass.config.path(DOMAIN, PENDING_DIR_NAME))
    store: Store[dict[str, int]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}")
    saved_data = await store.async_load() or {}

    printer_tracker = entry.data[CONF_PRINTER_TRACKER]
    paperless_tracker = entry.data[CONF_PAPERLESS_SERVER_TRACKER]
    sync_scanner_ocr = bool(
        entry.data.get(CONF_SYNC_SCANNER_OCR, DEFAULT_SYNC_SCANNER_OCR)
    )

    scanner_client = EsclScannerClient(session)
    paperless_client = PaperlessClient(
        session=session,
        server_ip=None,
        port=entry.data.get(CONF_PAPERLESS_PORT, DEFAULT_PAPERLESS_PORT),
        ssl=entry.data.get(CONF_PAPERLESS_SSL, DEFAULT_PAPERLESS_SSL),
        api_key=entry.data[CONF_API_KEY],
        pending_dir=pending_dir,
        sync_extracted_content=sync_scanner_ocr,
    )

    runtime = ScanToPaperlessRuntime(
        hass=hass,
        entry_id=entry.entry_id,
        session=session,
        printer_tracker=printer_tracker,
        paperless_server_tracker=paperless_tracker,
        pending_dir=pending_dir,
        store=store,
        scanner_client=scanner_client,
        paperless_client=paperless_client,
        total_scanned=int(saved_data.get("total_scanned", 0)),
        total_sent=int(saved_data.get("total_sent", 0)),
    )
    entry.runtime_data = runtime

    await runtime.async_refresh_tracker_info()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def _on_tracker_changed(_event: Event[EventStateChangedData]) -> None:
        """Refresh scanner/Paperless info when tracker entities change."""
        hass.async_create_task(runtime.async_refresh_tracker_info())

    entry.async_on_unload(
        async_track_state_change_event(
            hass,
            [printer_tracker, paperless_tracker],
            _on_tracker_changed,
        )
    )

    async def _handle_scan(call: ServiceCall) -> None:
        pages = int(call.data.get(SERVICE_PARAM_PAGES, DEFAULT_PAGES))
        delay_seconds = float(call.data.get(ATTR_DELAY_SECONDS, DEFAULT_DELAY_SECONDS))
        await runtime.async_scan_and_send(pages=pages, delay_seconds=delay_seconds)

    async def _handle_retry_pending(call: ServiceCall) -> None:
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
        schema=vol.Schema({}),
    )

    async_setup_intents(hass)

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

    return True


async def async_unload_entry(hass: HomeAssistant, entry: AirScanConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.services.async_remove(DOMAIN, SERVICE_SCAN)
        hass.services.async_remove(DOMAIN, SERVICE_RETRY_PENDING)
    return unload_ok