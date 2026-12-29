"""eSCL (AirScan) client for scanning single or multiple pages."""

from __future__ import annotations

import asyncio
from io import BytesIO
import logging
from urllib.parse import urlparse
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import aiohttp

from homeassistant.exceptions import HomeAssistantError

from ..const import DEFAULT_CONTENT_TYPE, STEP_SCANNING, STEP_WAITING_FOR_NEW_PAGE

_LOGGER = logging.getLogger(__name__)

DEFAULT_ESCL_VERSION = "2.63"


def build_scan_settings_xml(
        *,
        version: str = DEFAULT_ESCL_VERSION,
        content_type: str = DEFAULT_CONTENT_TYPE,
        intent: str = "Document",
        input_source: str = "Platen",
        color_mode: str = "RGB24",
        x_resolution: int = 300,
        y_resolution: int = 300,
        document_format: str = "application/pdf",
) -> str:
    """Build eSCL ScanSettings XML dynamically."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<scan:ScanSettings xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03"\n'
        '                   xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">\n'
        f"  <pwg:Version>{escape(str(version))}</pwg:Version>\n"
        f"  <scan:Intent>{escape(intent)}</scan:Intent>\n"
        f"  <pwg:InputSource>{escape(input_source)}</pwg:InputSource>\n"
        f"  <pwg:ContentType>{escape(content_type)}</pwg:ContentType>\n"
        f"  <scan:ColorMode>{escape(color_mode)}</scan:ColorMode>\n"
        f"  <scan:XResolution>{int(x_resolution)}</scan:XResolution>\n"
        f"  <scan:YResolution>{int(y_resolution)}</scan:YResolution>\n"
        f"  <pwg:DocumentFormat>{escape(document_format)}</pwg:DocumentFormat>\n"
        f"  <scan:DocumentFormatExt>{escape(document_format)}</scan:DocumentFormatExt>\n"
        "</scan:ScanSettings>\n"
    )


class EsclScannerClient:
    """Client to communicate with an eSCL-compatible scanner."""

    def __init__(
            self,
            session: aiohttp.ClientSession,
            *,
            version: str = DEFAULT_ESCL_VERSION,
            content_type: str = DEFAULT_CONTENT_TYPE,
    ) -> None:
        """Initialize the eSCL client."""
        self._session = session
        self.version = version
        self.content_type = content_type
        self.detected_version: str | None = None
        self.icon_uri: str | None = None
        self.supported_resolutions: list[str] = ["300x300"]
        self.resolution: str = "300x300"

    def set_scan_settings(
            self,
            *,
            version: str | None = None,
            content_type: str | None = None,
            resolution: str | None = None,
    ) -> None:
        """Update default version and/or content_type used for scan jobs."""
        if version:
            self.version = version
        if content_type:
            self.content_type = content_type
        if resolution:
            self.resolution = resolution

    async def async_get_scanner_details(self, printer_ip: str) -> tuple[str | None, str | None]:
        """Fetch (MakeAndModel, Version) from /eSCL/ScannerCapabilities."""
        caps_url = f"http://{printer_ip}/eSCL/ScannerCapabilities"
        model: str | None = None
        escl_version: str | None = None
        icon_uri: str | None = None
        resolutions: list[str] = []
        try:
            async with self._session.get(
                    caps_url, timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                if resp.status == 200:
                    xml_text = await resp.text()
                    root = ET.fromstring(xml_text)
                    for elem in root.iter():
                        if elem.tag.endswith("DiscreteResolution"):
                            _LOGGER.debug("Found DiscreteResolution tree XML")
                            x_val: str | None = None
                            y_val: str | None = None
                            for sub in elem.iter():
                                if not sub.text or not sub.text.strip():
                                    continue
                                txt = sub.text.strip()
                                if sub.tag.endswith("XResolution"):
                                    x_val = txt
                                elif sub.tag.endswith("YResolution"):
                                    y_val = txt
                            if x_val and y_val:
                                pair = f"{x_val}x{y_val}"
                                if pair not in resolutions:
                                    resolutions.append(pair)
                        elif not elem.text or not elem.text.strip():
                            continue
                        val = elem.text.strip()
                        if elem.tag.endswith("MakeAndModel") and model is None:
                            model = val
                        elif elem.tag.endswith("Version") and escl_version is None:
                            escl_version = val
                        elif elem.tag.endswith("IconURI") and icon_uri is None:
                            icon_uri = val
                            _LOGGER.debug("Found scanner uri in XML : %s", val)
                    if escl_version:
                        self.detected_version = escl_version
                    if icon_uri:
                        self.icon_uri = icon_uri
                    if resolutions:
                        self.supported_resolutions = resolutions
                        if self.resolution not in self.supported_resolutions:
                            self.resolution = "300x300" if "300x300" in resolutions else resolutions[0]
                        _LOGGER.debug("Résolutions détectées : %s (active=%s)", self.supported_resolutions, self.resolution)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Impossible de lire ScannerCapabilities (%s) : %s", caps_url, err)
        return model, escl_version

    async def async_get_scanner_info(self, printer_ip: str) -> str | None:
        """Fetch MakeAndModel from /eSCL/ScannerCapabilities."""
        model, _ = await self.async_get_scanner_details(printer_ip)
        return model

    async def _get_status_xml(self, base_url: str) -> ET.Element:
        """Fetch and parse /eSCL/ScannerStatus XML."""
        status_url = f"{base_url}/eSCL/ScannerStatus"
        async with self._session.get(
                status_url, timeout=aiohttp.ClientTimeout(total=10)
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise HomeAssistantError(
                    f"Erreur eSCL ({resp.status}) sur ScannerStatus : {body[:200]}"
                )
            return ET.fromstring(await resp.text())

    @staticmethod
    def _extract_scanner_state(status_root: ET.Element) -> str | None:
        """Extract top-level scanner state (e.g., Idle, Processing)."""
        for child in status_root:
            if child.tag.endswith("State") and child.text:
                return child.text.strip()
        return None

    @staticmethod
    def _extract_job_info(status_root: ET.Element, job_id: str) -> dict[str, str | int | None]:
        """Extract JobState and ImagesCompleted for a specific job_id."""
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

    async def _wait_for_idle(self, base_url: str, timeout_s: float = 60.0) -> None:
        """Wait until scanner top-level state is Idle."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while True:
            root = await self._get_status_xml(base_url)
            state = self._extract_scanner_state(root)
            if state == "Idle":
                return
            if loop.time() >= deadline:
                raise HomeAssistantError(
                    f"Le scanner n'est pas revenu à l'état Idle (état : {state or 'inconnu'})."
                )
            await asyncio.sleep(1.0)

    async def _create_job(self, base_url: str, printer_ip: str, scan_xml: str) -> tuple[str, str]:
        """Create an eSCL scan job and return (job_url, job_id)."""
        create_url = f"{base_url}/eSCL/ScanJobs"
        try:
            async with self._session.post(
                    create_url,
                    data=scan_xml.encode("utf-8"),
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
            raise HomeAssistantError("L'imprimante n'a pas renvoyé d'en-tête Location.")

        job_url = (
            location.rstrip("/")
            if location.startswith(("http://", "https://"))
            else f"{base_url}/{location.lstrip('/')}".rstrip("/")
        )
        job_id = urlparse(job_url).path.rstrip("/").split("/")[-1]
        if not job_id:
            raise HomeAssistantError(f"Impossible d'extraire job_id depuis Location : {location}")

        return job_url, job_id

    async def _wait_page_ready(
            self,
            base_url: str,
            job_id: str,
            timeout_s: float = 120.0,
    ) -> None:
        """Wait until at least one image is ready on the current scan job."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while True:
            status_root = await self._get_status_xml(base_url)
            info = self._extract_job_info(status_root, job_id)
            job_state = info["state"]
            images_completed = info["images_completed"]

            _LOGGER.debug(
                "Job %s -> state=%s, images_completed=%s",
                job_id,
                job_state,
                images_completed,
            )

            if job_state in {"Canceled", "Cancelled", "Aborted"}:
                raise HomeAssistantError(f"Le job {job_id} s'est terminé avec l'état : {job_state}")

            if isinstance(images_completed, int) and images_completed >= 1:
                return

            if loop.time() >= deadline:
                raise HomeAssistantError(
                    f"Timeout en attendant la préparation de la page sur le job {job_id}."
                )

            await asyncio.sleep(0.5)

    async def _fetch_document(self, job_url: str) -> bytes:
        """Fetch /NextDocument for the current job."""
        next_doc_url = f"{job_url}/NextDocument"
        async with self._session.get(
                next_doc_url, timeout=aiohttp.ClientTimeout(total=120)
        ) as resp:
            if resp.status != 200:
                err_txt = await resp.text()
                raise HomeAssistantError(
                    f"Erreur eSCL ({resp.status}) sur NextDocument : {err_txt[:200]}"
                )
            return await resp.read()

    def _resolve_scan_xml(
            self,
            *,
            scan_xml: str | None = None,
            version: str | None = None,
            content_type: str | None = None,
    ) -> str:
        """Return explicit scan_xml or build it dynamically."""
        if scan_xml is not None:
            return scan_xml
        effective_version = version or self.detected_version or self.version
        effective_content_type = content_type or self.content_type
        x_res, y_res = self._parse_resolution(self.resolution)
        return build_scan_settings_xml(
            version=effective_version,
            content_type=effective_content_type,
            x_resolution=x_res,
            y_resolution=y_res,
        )

    @staticmethod
    def _parse_resolution(resolution: str | None) -> tuple[int, int]:
        """Convert '300x300' into (300, 300) with fallback."""
        if resolution and "x" in resolution:
            parts = resolution.lower().split("x", 1)
            try:
                return int(parts[0]), int(parts[1])
            except ValueError:
                pass
        return 300, 300

    async def _async_scan_single_page(
            self,
            printer_ip: str,
            *,
            scan_xml: str | None = None,
            version: str | None = None,
            content_type: str | None = None,
    ) -> bytes:
        """Run a dedicated single-page eSCL scan job and return PDF bytes."""
        base_url = f"http://{printer_ip}"
        await self._wait_for_idle(base_url)
        _LOGGER.debug("Scanner idle : création d'un job eSCL pour une page.")

        xml_payload = self._resolve_scan_xml(
            scan_xml=scan_xml,
            version=version,
            content_type=content_type,
        )
        job_url, job_id = await self._create_job(base_url, printer_ip, xml_payload)
        _LOGGER.debug("Job eSCL créé : id=%s, url=%s", job_id, job_url)

        try:
            await self._wait_page_ready(base_url=base_url, job_id=job_id)
            doc_bytes = await self._fetch_document(job_url)
        except aiohttp.ClientError as err:
            raise HomeAssistantError(f"Erreur réseau pendant la numérisation : {err}") from err
        finally:
            try:
                await self._session.delete(job_url, timeout=aiohttp.ClientTimeout(total=5))
            except Exception:  # noqa: BLE001
                pass

        if not doc_bytes:
            raise HomeAssistantError("Le document récupéré est vide.")
        if not doc_bytes.startswith(b"%PDF"):
            raise HomeAssistantError(
                f"Le document récupéré n'est pas un PDF valide (en-tête : {doc_bytes[:10]!r})."
            )

        return doc_bytes

    @staticmethod
    def _merge_pdf_sync(pdf_pages: list[bytes]) -> bytes:
        """Synchronously merge PDF byte chunks into a single PDF."""
        try:
            from pypdf import PdfReader, PdfWriter  # type: ignore[import-not-found]
        except ImportError as err:
            raise HomeAssistantError(
                "La fusion multi-pages PDF nécessite 'pypdf' dans l'environnement Home Assistant."
            ) from err

        writer = PdfWriter()
        for page_bytes in pdf_pages:
            reader = PdfReader(BytesIO(page_bytes))
            for page in reader.pages:
                writer.add_page(page)

        output = BytesIO()
        writer.write(output)
        merged = output.getvalue()
        if not merged.startswith(b"%PDF"):
            raise HomeAssistantError("Le PDF fusionné généré est invalide.")
        return merged

    async def async_merge_pdf_pages(self, pdf_pages: list[bytes]) -> bytes:
        """Merge multiple PDF byte blobs into a single PDF document."""
        if not pdf_pages:
            raise HomeAssistantError("Aucune page PDF à fusionner.")
        if len(pdf_pages) == 1:
            return pdf_pages[0]

        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._merge_pdf_sync, pdf_pages)

    async def async_scan_pages(
            self,
            printer_ip: str,
            *,
            max_pages: int = 1,
            inter_page_delay_s: float = 15.0,
            scan_xml: str | None = None,
            version: str | None = None,
            content_type: str | None = None,
            on_step_change: Callable[[str], None] | None = None,
    ) -> list[bytes]:
        """Scan 1 or more pages using separate jobs with a pause between scans."""
        pages: list[bytes] = []

        for page_index in range(1, max_pages + 1):
            if page_index > 1 and inter_page_delay_s > 0:
                _LOGGER.info(
                    "Pause de %.0f s avant la page %s/%s...",
                    inter_page_delay_s,
                    page_index,
                    max_pages,
                )
                if on_step_change:
                    on_step_change(STEP_WAITING_FOR_NEW_PAGE)
                try:
                    await asyncio.sleep(inter_page_delay_s)
                finally:
                    if on_step_change:
                        on_step_change(STEP_SCANNING)

            page_bytes = await self._async_scan_single_page(
                printer_ip,
                scan_xml=scan_xml,
                version=version,
                content_type=content_type,
            )
            pages.append(page_bytes)

        return pages

    async def async_scan_merged_pdf(
            self,
            printer_ip: str,
            *,
            max_pages: int = 1,
            inter_page_delay_s: float = 15.0,
            scan_xml: str | None = None,
            version: str | None = None,
            content_type: str | None = None,
            on_step_change: Callable[[str], None] | None = None,
    ) -> tuple[bytes, int]:
        """Scan 1 or more pages and return (merged_pdf_bytes, pages_count)."""
        pages = await self.async_scan_pages(
            printer_ip,
            max_pages=max_pages,
            inter_page_delay_s=inter_page_delay_s,
            scan_xml=scan_xml,
            version=version,
            content_type=content_type,
            on_step_change=on_step_change,
        )
        merged_pdf = await self.async_merge_pdf_pages(pages)
        return merged_pdf, len(pages)