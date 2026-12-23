"""eSCL (AirScan) client for scanning single or multiple pages."""

from __future__ import annotations

import asyncio
from io import BytesIO
import logging
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import aiohttp

from homeassistant.exceptions import HomeAssistantError

from ..const import SCAN_SETTINGS_XML

_LOGGER = logging.getLogger(__name__)


class EsclScannerClient:
    """Client to communicate with an eSCL-compatible scanner."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Initialize the eSCL client."""
        self._session = session

    async def async_get_scanner_info(self, printer_ip: str) -> str | None:
        """Fetch MakeAndModel from /eSCL/ScannerCapabilities."""
        caps_url = f"http://{printer_ip}/eSCL/ScannerCapabilities"
        try:
            async with self._session.get(
                    caps_url, timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                if resp.status == 200:
                    xml_text = await resp.text()
                    root = ET.fromstring(xml_text)
                    for elem in root.iter():
                        if elem.tag.endswith("MakeAndModel") and elem.text and elem.text.strip():
                            return elem.text.strip()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Impossible de lire ScannerCapabilities (%s) : %s", caps_url, err)
        return None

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

    async def _async_scan_single_page(
            self,
            printer_ip: str,
            *,
            scan_xml: str = SCAN_SETTINGS_XML,
    ) -> bytes:
        """Run a dedicated single-page eSCL scan job and return PDF bytes."""
        base_url = f"http://{printer_ip}"
        await self._wait_for_idle(base_url)
        _LOGGER.debug("Scanner idle : création d'un job eSCL pour une page.")

        job_url, job_id = await self._create_job(base_url, printer_ip, scan_xml)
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
            scan_xml: str = SCAN_SETTINGS_XML,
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
                await asyncio.sleep(inter_page_delay_s)

            page_bytes = await self._async_scan_single_page(
                printer_ip,
                scan_xml=scan_xml,
            )
            pages.append(page_bytes)

        return pages

    async def async_scan_merged_pdf(
            self,
            printer_ip: str,
            *,
            max_pages: int = 1,
            inter_page_delay_s: float = 15.0,
            scan_xml: str = SCAN_SETTINGS_XML,
    ) -> tuple[bytes, int]:
        """Scan 1 or more pages and return (merged_pdf_bytes, pages_count)."""
        pages = await self.async_scan_pages(
            printer_ip,
            max_pages=max_pages,
            inter_page_delay_s=inter_page_delay_s,
            scan_xml=scan_xml,
        )
        merged_pdf = await self.async_merge_pdf_pages(pages)
        return merged_pdf, len(pages)