"""Paperless-ngx client and local pending queue manager."""

from __future__ import annotations

import asyncio
from io import BytesIO
import logging
from pathlib import Path
import re
import uuid

import aiohttp

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover
    PdfReader = None  # type: ignore[assignment]

_LOGGER = logging.getLogger(__name__)


class PaperlessClient:
    """Client to upload documents to Paperless-ngx and manage retries."""

    def __init__(
            self,
            session: aiohttp.ClientSession,
            *,
            server_ip: str | None,
            port: int,
            ssl: bool,
            api_key: str,
            pending_dir: Path,
            sync_extracted_content: bool = True,
            min_ocr_chars: int = 20,
    ) -> None:
        """Initialize Paperless client."""
        self._session = session
        self.server_ip = server_ip
        self.port = port
        self.ssl = ssl
        self.api_key = api_key
        self.pending_dir = pending_dir
        self.sync_extracted_content = sync_extracted_content
        self.min_ocr_chars = min_ocr_chars
        self.last_version: str | None = None
        self.pending_count: int = 0

    def set_server_ip(self, server_ip: str | None) -> None:
        """Update current Paperless server IP."""
        self.server_ip = server_ip

    def _base_url(self) -> str | None:
        """Build Paperless base URL if IP is known."""
        if not self.server_ip:
            return None
        scheme = "https" if self.ssl else "http"
        return f"{scheme}://{self.server_ip}:{self.port}"

    def _auth_headers(self) -> dict[str, str]:
        """Return authorization headers for Paperless-ngx API."""
        return {"Authorization": f"Token {self.api_key}"}

    async def async_fetch_version(self) -> str | None:
        """Fetch Paperless-ngx version from X-Version header."""
        base_url = self._base_url()
        if not base_url:
            return None

        url = f"{base_url}/api/documents/?page_size=1"
        try:
            async with self._session.get(
                    url,
                    headers=self._auth_headers(),
                    timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                version = resp.headers.get("X-Version")
                if version and version.strip():
                    self.last_version = version.strip()
                    return self.last_version
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Impossible de lire la version Paperless (%s) : %s", url, err)
        return None

    def extract_pdf_text(self, pdf_bytes: bytes) -> str:
        """Extract text layer from PDF bytes if pypdf is available."""
        if PdfReader is None:
            _LOGGER.debug("pypdf non installé : impossible d'extraire le texte du PDF.")
            return ""

        try:
            reader = PdfReader(BytesIO(pdf_bytes))
            pages_text: list[str] = []
            for page in reader.pages:
                txt = (page.extract_text() or "").strip()
                if txt:
                    pages_text.append(txt)
            return "\n\n".join(pages_text).strip()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Échec de lecture de la couche texte du PDF : %s", err)
            return ""

    def has_embedded_ocr(self, pdf_bytes: bytes) -> bool:
        """Return True if PDF already contains meaningful selectable text."""
        extracted = self.extract_pdf_text(pdf_bytes)
        compact = re.sub(r"\s+", "", extracted)
        return len(compact) >= self.min_ocr_chars

    async def _wait_for_document_id(
            self,
            base_url: str,
            task_id: str,
            *,
            max_attempts: int = 20,
            delay_s: float = 1.0,
    ) -> int | None:
        """Poll Paperless tasks endpoint until related_document is available."""
        url = f"{base_url}/api/tasks/"
        params = {"task_id": task_id}

        for _ in range(max_attempts):
            try:
                async with self._session.get(
                        url,
                        params=params,
                        headers=self._auth_headers(),
                        timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        tasks = data if isinstance(data, list) else data.get("results", [])
                        for task in tasks:
                            if str(task.get("task_id")) == str(task_id):
                                related_doc = task.get("related_document")
                                if related_doc is not None:
                                    return int(related_doc)
                                if task.get("status") == "FAILURE":
                                    _LOGGER.error(
                                        "La tâche Paperless %s a échoué : %s",
                                        task_id,
                                        task.get("result"),
                                    )
                                    return None
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Erreur lors du suivi de tâche %s : %s", task_id, err)

            await asyncio.sleep(delay_s)

        _LOGGER.warning("Délai dépassé en attendant related_document pour task_id=%s", task_id)
        return None

    async def _update_document_content(
            self,
            base_url: str,
            document_id: int,
            content: str,
    ) -> bool:
        """Set the content field on an existing Paperless document."""
        url = f"{base_url}/api/documents/{document_id}/"
        headers = {
            **self._auth_headers(),
            "Content-Type": "application/json",
        }
        try:
            async with self._session.patch(
                    url,
                    json={"content": content},
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status in (200, 202):
                    _LOGGER.info(
                        "Champ 'content' mis à jour sur le document Paperless #%s",
                        document_id,
                    )
                    return True
                text = await resp.text()
                _LOGGER.error(
                    "Échec de mise à jour du contenu du document #%s (HTTP %s) : %s",
                    document_id,
                    resp.status,
                    text[:300],
                )
                return False
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.error(
                "Erreur réseau ou timeout lors de la mise à jour du document #%s : %s",
                document_id,
                err,
            )
            return False

    async def async_upload_pdf(self, pdf_bytes: bytes) -> bool:
        """Upload PDF bytes to Paperless-ngx. Returns True on success."""
        base_url = self._base_url()
        if not base_url:
            return False

        extracted_text = await asyncio.to_thread(self.extract_pdf_text(pdf_bytes))
        has_ocr = len(re.sub(r"\s+", "", extracted_text)) >= self.min_ocr_chars
        _LOGGER.debug(
            "PDF prêt pour envoi : OCR existant détecté = %s (%d caractères), sync_extracted_content = %s",
            has_ocr,
            len(extracted_text),
            self.sync_extracted_content,
        )

        url = f"{base_url}/api/documents/post_document/"
        form = aiohttp.FormData()
        form.add_field(
            "document",
            pdf_bytes,
            filename=f"scan_{uuid.uuid4().hex[:8]}.pdf",
            content_type="application/pdf",
        )

        try:
            async with self._session.post(
                    url,
                    data=form,
                    headers=self._auth_headers(),
                    timeout=aiohttp.ClientTimeout(total=60),
            ) as resp:
                version = resp.headers.get("X-Version")
                if version and version.strip():
                    self.last_version = version.strip()

                if resp.status not in (200, 202):
                    text = await resp.text()
                    _LOGGER.error(
                        "Paperless-ngx a refusé le document (HTTP %s) : %s",
                        resp.status,
                        text[:300],
                    )
                    return False

                if self.sync_extracted_content and has_ocr and extracted_text:
                    raw_body = (await resp.text()).strip().strip('"')
                    if raw_body:
                        doc_id = await self._wait_for_document_id(base_url, raw_body)
                        if doc_id is not None:
                            await self._update_document_content(
                                base_url, doc_id, extracted_text
                            )

                return True
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.error("Erreur de connexion ou Timeout de Paperless-ngx (%s) : %s", url, err)
            return False

    def _count_pending_files_sync(self) -> int:
        """Synchronously count queued PDF files."""
        if not self.pending_dir.exists():
            return 0
        return sum(1 for _ in self.pending_dir.glob("*.pdf"))

    async def async_refresh_pending_count(self) -> int:
        """Refresh cached pending PDF count off the event loop."""
        self.pending_count = await asyncio.to_thread(self._count_pending_files_sync)
        return self.pending_count

    def get_pending_count(self) -> int:
        """Return cached count of queued PDF files."""
        return self.pending_count

    def _save_pending_pdf_sync(self, pdf_bytes: bytes, reason: str) -> Path:
        """Synchronously save PDF locally for later retry."""
        self.pending_dir.mkdir(parents=True, exist_ok=True)
        safe_reason = re.sub(r"[^a-zA-Z0-9_-]", "_", reason)
        file_path = self.pending_dir / f"scan_{uuid.uuid4().hex}_{safe_reason}.pdf"
        file_path.write_bytes(pdf_bytes)
        _LOGGER.warning("PDF enregistré en file d'attente locale : %s", file_path)
        return file_path

    async def async_save_pending_pdf(self, pdf_bytes: bytes, reason: str) -> Path:
        """Save PDF locally for later retry off the event loop."""
        file_path = await asyncio.to_thread(self._save_pending_pdf_sync, pdf_bytes, reason)
        await self.async_refresh_pending_count()
        return file_path

    def _list_pending_files_sync(self) -> list[Path]:
        """Synchronously list queued PDF files."""
        if not self.pending_dir.exists():
            return []
        return sorted(self.pending_dir.glob("*.pdf"))

    async def async_retry_pending(self) -> int:
        """Retry queued PDFs and return how many were successfully uploaded."""
        if not self._base_url():
            await self.async_refresh_pending_count()
            return 0

        pending_files = await asyncio.to_thread(self._list_pending_files_sync)
        if not pending_files:
            self.pending_count = 0
            return 0

        sent_count = 0
        for file_path in pending_files:
            try:
                pdf_bytes = await asyncio.to_thread(file_path.read_bytes)
                if await self.async_upload_pdf(pdf_bytes):
                    await asyncio.to_thread(file_path.unlink, missing_ok=True)
                    sent_count += 1
                    _LOGGER.info("PDF en attente envoyé et supprimé : %s", file_path.name)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Nouvel échec d'envoi pour %s : %s", file_path.name, err)

        await self.async_refresh_pending_count()
        return sent_count