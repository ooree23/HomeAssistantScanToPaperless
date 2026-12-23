"""AirScan (eSCL) to Paperless-ngx integration."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import re
import uuid
import xml.etree.ElementTree as ET
from homeassistant.helpers import device_registry as dr
from .services.custom_sentences_installer import install_sentences

import aiohttp
import voluptuous as vol
import asyncio
from urllib.parse import urlparse

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .const import (
    CONF_PAPERLESS_PORT,
    CONF_PAPERLESS_SERVER_TRACKER,
    CONF_PAPERLESS_SSL,
    CONF_PRINTER_TRACKER,
    DEFAULT_NAME,
    DEFAULT_PAPERLESS_PORT,
    DEFAULT_PAPERLESS_SSL,
    DOMAIN,
    PENDING_DIR_NAME,
    RETRY_INTERVAL,
    SCAN_SETTINGS_XML,
    SERVICE_RETRY_PENDING,
    SERVICE_SCAN,
    STEP_IDLE,
    STEP_SCANNING,
    STEP_UPLOADING,
    STORAGE_VERSION,
)
from .intent import async_setup_intents

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SENSOR]



def signal_state_updated(entry_id: str) -> str:
    """Return dispatcher signal name for a config entry."""
    return f"{DOMAIN}_state_updated_{entry_id}"


@dataclass
class ScanToPaperlessRuntime:
    """Runtime data for AirScan to Paperless-ngx."""

    hass: HomeAssistant
    entry_id: str
    session: aiohttp.ClientSession
    printer_tracker: str
    paperless_server_tracker: str
    api_key: str
    paperless_port: int
    paperless_ssl: bool
    pending_dir: Path
    store: Store[dict[str, int]]
    scanner_name: str = "AirScanner (eSCL)"
    printer_mac: str | None = None
    paperless_version: str = "inconnue"
    current_step: str = STEP_IDLE
    total_scanned: int = 0
    total_sent: int = 0
    """ _extra_state: dict[str, Any] = field(default_factory=dict)"""

    def get_device_info(self) -> DeviceInfo:

        connections: set[tuple[str, str]] = set()
        if self.printer_mac:
            connections.add((dr.CONNECTION_NETWORK_MAC, self.printer_mac.lower()))

        """Build DeviceInfo with hardware (printer) and software (Paperless version)."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.entry_id)},
            connections=connections or None,
            name=DEFAULT_NAME,
            manufacturer="AirScan eSCL",
            model=self.scanner_name,
            hw_version=self.scanner_name,
            sw_version=f"Paperless {self.paperless_version}",
        )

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

    def get_pending_count(self) -> int:
        """Count PDF files waiting in the pending folder."""
        if not self.pending_dir.exists():
            return 0
        return sum(1 for _ in self.pending_dir.glob("*.pdf"))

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

    def _paperless_base_url(self, server_ip: str) -> str:
        """Build Paperless-ngx base URL."""
        scheme = "https" if self.paperless_ssl else "http"
        return f"{scheme}://{server_ip}:{self.paperless_port}"

    async def async_refresh_scanner_name(self) -> None:
        """Fetch pwg:MakeAndModel from eSCL ScannerCapabilities."""
        printer_ip = self._get_entity_ip(self.printer_tracker)
        if not printer_ip:
            return

        new_mac = self._get_entity_mac(self.printer_tracker)
        if new_mac and new_mac != self.printer_mac:
            self.printer_mac = new_mac
            self._notify_state_changed()

        caps_url = f"http://{printer_ip}/eSCL/ScannerCapabilities"
        try:
            async with self.session.get(
                    caps_url, timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                if resp.status == 200:
                    xml_text = await resp.text()
                    root = ET.fromstring(xml_text)
                    for elem in root.iter():
                        if elem.tag.endswith("MakeAndModel") and elem.text and elem.text.strip():
                            new_name = elem.text.strip()
                            if new_name != self.scanner_name:
                                self.scanner_name = new_name
                                self._notify_state_changed()
                            break
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Impossible de lire ScannerCapabilities (%s) : %s", caps_url, err)

    async def async_refresh_paperless_version(self) -> None:
        """Fetch Paperless-ngx version from X-Version header."""
        server_ip = self._get_entity_ip(self.paperless_server_tracker)
        if not server_ip:
            return

        version_url = f"{self._paperless_base_url(server_ip)}/api/documents/?page_size=1"
        headers = {"Authorization": f"Token {self.api_key}"}
        try:
            async with self.session.get(
                    version_url,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                x_version = resp.headers.get("X-Version")
                if x_version and x_version.strip():
                    new_version = x_version.strip()
                    if new_version != self.paperless_version:
                        self.paperless_version = new_version
                        self._notify_state_changed()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Impossible de lire la version Paperless (%s) : %s", version_url, err)

    async def async_scan_and_send(self) -> None:
        """Run an eSCL scan on the HP printer and send the PDF to Paperless-ngx."""
        printer_ip = self._get_entity_ip(self.printer_tracker)
        if not printer_ip:
            raise HomeAssistantError(
                f"Impossible de récupérer l'IP de l'imprimante via '{self.printer_tracker}'."
            )

        await self.async_refresh_scanner_name()

        self._set_step(STEP_SCANNING)
        try:
            pdf_bytes = await self._async_escl_scan_pdf(printer_ip)
        except Exception:
            self._set_step(STEP_IDLE)
            raise

        self.total_scanned += 1
        await self._save_counters()
        self._notify_state_changed()

        server_ip = self._get_entity_ip(self.paperless_server_tracker)
        if not server_ip:
            self._save_pending_pdf(pdf_bytes, reason="paperless_ip_unavailable")
            self._set_step(STEP_IDLE)
            raise HomeAssistantError(
                "IP du serveur Paperless indisponible : le PDF a été mis en attente locale."
            )

        self._set_step(STEP_UPLOADING)
        try:
            sent = await self._async_send_to_paperless(server_ip, pdf_bytes)
        finally:
            self._set_step(STEP_IDLE)

        if not sent:
            self._save_pending_pdf(pdf_bytes, reason="paperless_upload_failed")
            raise HomeAssistantError(
                "Échec de l'envoi vers Paperless-ngx : le PDF a été mis en attente locale."
            )

        self.total_sent += 1
        await self._save_counters()
        self._notify_state_changed()

    async def _async_get_scanner_status_xml(self, base_url: str) -> ET.Element:
        """Fetch and parse /eSCL/ScannerStatus XML."""
        status_url = f"{base_url}/eSCL/ScannerStatus"
        async with self.session.get(
                status_url, timeout=aiohttp.ClientTimeout(total=10)
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise HomeAssistantError(
                    f"Erreur eSCL ({resp.status}) sur ScannerStatus : {body[:200]}"
                )
            xml_text = await resp.text()
            return ET.fromstring(xml_text)

    def _extract_scanner_state(self, status_root: ET.Element) -> str | None:
        """Extract top-level scanner state (e.g., Idle, Processing)."""
        # Souvent <pwg:State> directement sous <scan:ScannerStatus>
        for child in status_root:
            if child.tag.endswith("State") and child.text:
                return child.text.strip()
        return None

    def _extract_job_state(self, status_root: ET.Element, job_id: str) -> str | None:
        """Find JobState for a specific JobId or JobUri matching job_id."""
        for elem in status_root.iter():
            if elem.tag.endswith("JobInfo"):
                current_id: str | None = None
                job_state: str | None = None
                for sub in elem.iter():
                    if not sub.text:
                        continue
                    val = sub.text.strip()
                    if sub.tag.endswith("JobId"):
                        current_id = val
                    elif sub.tag.endswith("JobUri") and current_id is None:
                        current_id = val.rstrip("/").split("/")[-1]
                    elif sub.tag.endswith("JobState"):
                        job_state = val
                if current_id == job_id:
                    return job_state
        return None

    def _extract_job_info(self, status_root: ET.Element, job_id: str) -> dict[str, str | int | None]:
        """Extract JobState and ImagesCompleted for a specific JobUuid or JobUri."""
        for elem in status_root.iter():
            if elem.tag.endswith("JobInfo"):
                current_id: str | None = None
                job_state: str | None = None
                images_completed: int | None = None
                for sub in elem.iter():
                    if not sub.text:
                        continue
                    val = sub.text.strip()
                    if sub.tag.endswith("JobUuid") or sub.tag.endswith("JobId"):
                        current_id = val
                    elif sub.tag.endswith("JobUri") and current_id is None:
                        current_id = val.rstrip("/").split("/")[-1]
                    elif sub.tag.endswith("JobState"):
                        job_state = val
                    elif sub.tag.endswith("ImagesCompleted"):
                        try:
                            images_completed = int(val)
                        except ValueError:
                            pass
                if current_id == job_id:
                    return {
                        "state": job_state,
                        "images_completed": images_completed,
                    }
        return {"state": None, "images_completed": None}

    async def _wait_for_scanner_idle(self, base_url: str, timeout_s: float = 60.0) -> None:
        """Wait until eSCL scanner state is Idle."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while True:
            root = await self._async_get_scanner_status_xml(base_url)
            state = self._extract_scanner_state(root)
            if state == "Idle":
                return
            if loop.time() >= deadline:
                raise HomeAssistantError(
                    f"Le scanner n'est pas revenu à l'état Idle dans les temps (état actuel : {state or 'inconnu'})."
                )
            await asyncio.sleep(1.0)

    async def _async_escl_scan_pdf(self, printer_ip: str) -> bytes:
        """Trigger eSCL ScanJob on HP scanner and fetch PDF bytes."""
        base_url = f"http://{printer_ip}"

        """ get eSCL/ScannerStatus -> attendre qu'il soit en idle"""
        await self._wait_for_scanner_idle(base_url)
        _LOGGER.debug("Scanner is idle : ready to scan !")

        create_url = f"{base_url}/eSCL/ScanJobs"

        try:
            async with self.session.post(
                    create_url,
                    data=SCAN_SETTINGS_XML.encode("utf-8"),
                    headers={"Content-Type": "application/xml"},
                    timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                if resp.status not in (200, 201):
                    body = await resp.text()
                    raise HomeAssistantError(
                        f"Erreur eSCL ({resp.status}) lors de la création du scan : {body[:200]}"
                    )
                location = resp.headers.get("Location")
        except aiohttp.ClientError as err:
            raise HomeAssistantError(f"Connexion impossible au scanner ({printer_ip}) : {err}") from err

        if not location:
            raise HomeAssistantError("L'imprimante n'a pas renvoyé d'en-tête Location pour le scan.")
        _LOGGER.debug("Le scan est demandé. Location = %s", location)

        """ récupérer aussi le jobID"""
        if location.startswith("http://") or location.startswith("https://"):
            job_url = location.rstrip("/")
        else:
            job_url = f"{base_url}/{location.lstrip('/')}".rstrip("/")
        job_id = urlparse(job_url).path.rstrip("/").split("/")[-1]
        if not job_id:
            raise HomeAssistantError(f"Impossible d'extraire le job_id depuis Location : {location}")
        _LOGGER.debug("ID du job = %s", job_id)

        """ get eSCL/ScannerStatus jusqu'à ce que la page soit disponible"""
        loop = asyncio.get_running_loop()
        job_deadline = loop.time() + 120.0
        _LOGGER.debug("Attente du scan et que l'image soit prete à être téléchargée...")
        while True:
            status_root = await self._async_get_scanner_status_xml(base_url)
            job_info = self._extract_job_info(status_root, job_id)
            job_state = job_info["state"]
            images_completed = job_info["images_completed"]
            _LOGGER.debug(
                "Scan job %s -> state=%s, images_completed=%s",
                job_id,
                job_state,
                images_completed,
            )

            if job_state in {"Canceled", "Cancelled", "Aborted"}:
                _LOGGER.error("Job annulé prématurément : %s", job_state)
                raise HomeAssistantError(
                    f"Le job de scan {job_id} s'est terminé avec l'état : {job_state}"
                )

            # Dès qu'une image est prête (ImagesCompleted >= 1) et que le job est en Processing
            # (et déjà présent dans ScannerStatus), on peut appeler NextDocument.
            if (isinstance(images_completed, int) and images_completed >= 1) and job_state == "Processing":
                _LOGGER.debug("%s images est prêtes au téléchargement !", images_completed)
                break

            if job_state == "Completed":
                break

            if loop.time() >= job_deadline:
                _LOGGER.debug("Timeout")
                raise HomeAssistantError(f"Timeout en attendant la préparation du job de scan {job_id}.")

            await asyncio.sleep(0.5)

        if location.startswith("http://") or location.startswith("https://"):
            job_url = location.rstrip("/")
        else:
            job_url = f"{base_url}/{location.lstrip('/')}".rstrip("/")

        next_doc_url = f"{job_url}/NextDocument"
        _LOGGER.debug("Récupération du document depuis %s", next_doc_url)

        try:
            async with self.session.get(
                    next_doc_url,
                    timeout=aiohttp.ClientTimeout(total=120),
            ) as doc_resp:
                if doc_resp.status != 200:
                    errorMessage = await doc_resp.text()
                    raise HomeAssistantError(
                        f"Erreur eSCL ({doc_resp.status}) lors de la récupération du PDF : {errorMessage}."
                    )
                pdf_bytes = await doc_resp.read()
        except aiohttp.ClientError as err:
            raise HomeAssistantError(f"Erreur réseau pendant la numérisation : {err}") from err
        finally:
            try:
                await self.session.delete(job_url, timeout=aiohttp.ClientTimeout(total=5))
            except Exception:  # noqa: BLE001
                pass

        if not pdf_bytes:
            _LOGGER.debug('Le document est vide', preview)
            raise HomeAssistantError("Le document n'a pas pu être récupéré (vide).")
        elif not pdf_bytes.startswith(b"%PDF"):
            preview = pdf_bytes[:10]
            _LOGGER.debug('Le document ne semble pas commencer comme un PDF : %s (...)', preview)
            raise HomeAssistantError("Le document récupéré n'est pas un PDF valide.")

        preview = pdf_bytes[:10].decode("utf-8", errors="replace")
        _LOGGER.debug('Received pdf %s (...)', preview)
        return pdf_bytes

    async def _async_send_to_paperless(self, server_ip: str, pdf_bytes: bytes) -> bool:
        """Upload PDF bytes to Paperless-ngx. Returns True on success."""
        url = f"{self._paperless_base_url(server_ip)}/api/documents/post_document/"
        headers = {"Authorization": f"Token {self.api_key}"}

        form = aiohttp.FormData()
        form.add_field(
            "document",
            pdf_bytes,
            filename=f"scan_{uuid.uuid4().hex[:8]}.pdf",
            content_type="application/pdf",
        )

        try:
            async with self.session.post(
                    url,
                    data=form,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=60),
            ) as resp:
                x_version = resp.headers.get("X-Version")
                if x_version and x_version.strip():
                    self.paperless_version = x_version.strip()

                if resp.status in (200, 202):
                    return True
                text = await resp.text()
                _LOGGER.error(
                    "Paperless-ngx a refusé le document (HTTP %s) : %s",
                    resp.status,
                    text[:300],
                )
                return False
        except aiohttp.ClientError as err:
            _LOGGER.error("Erreur de connexion à Paperless-ngx (%s) : %s", url, err)
            return False

    def _save_pending_pdf(self, pdf_bytes: bytes, reason: str) -> Path:
        """Save failed PDF locally so it can be retried later."""
        self.pending_dir.mkdir(parents=True, exist_ok=True)
        safe_reason = re.sub(r"[^a-zA-Z0-9_-]", "_", reason)
        filename = f"scan_{uuid.uuid4().hex}_{safe_reason}.pdf"
        file_path = self.pending_dir / filename
        file_path.write_bytes(pdf_bytes)
        _LOGGER.warning("PDF enregistré en file d'attente locale : %s", file_path)
        self._notify_state_changed()
        return file_path

    async def async_retry_pending(self) -> None:
        """Retry sending any locally queued PDFs to Paperless-ngx."""
        if not self.pending_dir.exists():
            return

        server_ip = self._get_entity_ip(self.paperless_server_tracker)
        if not server_ip:
            return

        changed = False
        self._set_step(STEP_UPLOADING)
        try:
            for file_path in sorted(self.pending_dir.glob("*.pdf")):
                try:
                    pdf_bytes = file_path.read_bytes()
                    if await self._async_send_to_paperless(server_ip, pdf_bytes):
                        file_path.unlink(missing_ok=True)
                        self.total_sent += 1
                        changed = True
                        _LOGGER.info("PDF en attente envoyé et supprimé : %s", file_path.name)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug("Nouvel échec d'envoi pour %s : %s", file_path.name, err)
        finally:
            self._set_step(STEP_IDLE)

        if changed:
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

    runtime = ScanToPaperlessRuntime(
        hass=hass,
        entry_id=entry.entry_id,
        session=session,
        printer_tracker=entry.data[CONF_PRINTER_TRACKER],
        paperless_server_tracker=entry.data[CONF_PAPERLESS_SERVER_TRACKER],
        api_key=entry.data[CONF_API_KEY],
        paperless_port=entry.data.get(CONF_PAPERLESS_PORT, DEFAULT_PAPERLESS_PORT),
        paperless_ssl=entry.data.get(CONF_PAPERLESS_SSL, DEFAULT_PAPERLESS_SSL),
        pending_dir=pending_dir,
        store=store,
        total_scanned=int(saved_data.get("total_scanned", 0)),
        total_sent=int(saved_data.get("total_sent", 0)),
    )
    entry.runtime_data = runtime

    await runtime.async_refresh_scanner_name()
    await runtime.async_refresh_paperless_version()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _handle_scan(call: ServiceCall) -> None:
        await runtime.async_scan_and_send()

    async def _handle_retry_pending(call: ServiceCall) -> None:
        await runtime.async_retry_pending()

    hass.services.async_register(DOMAIN, SERVICE_SCAN, _handle_scan)
    hass.services.async_register(
        DOMAIN,
        SERVICE_RETRY_PENDING,
        _handle_retry_pending,
        schema=vol.Schema({}),
    )

    async_setup_intents(hass)

    entry.async_on_unload(
        async_track_time_interval(
            hass,
            lambda _now: hass.async_create_task(runtime.async_retry_pending()),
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