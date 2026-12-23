"""Paperless-ngx client and local pending queue manager."""

from __future__ import annotations

import logging
from pathlib import Path
import re
import uuid

import aiohttp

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
    ) -> None:
        """Initialize Paperless client."""
        self._session = session
        self.server_ip = server_ip
        self.port = port
        self.ssl = ssl
        self.api_key = api_key
        self.pending_dir = pending_dir
        self.last_version: str | None = None

    def set_server_ip(self, server_ip: str | None) -> None:
        """Update current Paperless server IP."""
        self.server_ip = server_ip

    def _base_url(self) -> str | None:
        """Build Paperless base URL if IP is known."""
        if not self.server_ip:
            return None
        scheme = "https" if self.ssl else "http"
        return f"{scheme}://{self.server_ip}:{self.port}"

    async def async_fetch_version(self) -> str | None:
        """Fetch Paperless-ngx version from X-Version header."""
        base_url = self._base_url()
        if not base_url:
            return None

        url = f"{base_url}/api/documents/?page_size=1"
        headers = {"Authorization": f"Token {self.api_key}"}
        try:
            async with self._session.get(
                    url,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                version = resp.headers.get("X-Version")
                if version and version.strip():
                    self.last_version = version.strip()
                    return self.last_version
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Impossible de lire la version Paperless (%s) : %s", url, err)
        return None

    async def async_upload_pdf(self, pdf_bytes: bytes) -> bool:
        """Upload PDF bytes to Paperless-ngx. Returns True on success."""
        base_url = self._base_url()
        if not base_url:
            return False

        url = f"{base_url}/api/documents/post_document/"
        headers = {"Authorization": f"Token {self.api_key}"}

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
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=60),
            ) as resp:
                version = resp.headers.get("X-Version")
                if version and version.strip():
                    self.last_version = version.strip()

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

    def save_pending_pdf(self, pdf_bytes: bytes, reason: str) -> Path:
        """Save PDF locally for later retry."""
        self.pending_dir.mkdir(parents=True, exist_ok=True)
        safe_reason = re.sub(r"[^a-zA-Z0-9_-]", "_", reason)
        file_path = self.pending_dir / f"scan_{uuid.uuid4().hex}_{safe_reason}.pdf"
        file_path.write_bytes(pdf_bytes)
        _LOGGER.warning("PDF enregistré en file d'attente locale : %s", file_path)
        return file_path

    def get_pending_count(self) -> int:
        """Count queued PDF files."""
        if not self.pending_dir.exists():
            return 0
        return sum(1 for _ in self.pending_dir.glob("*.pdf"))

    async def async_retry_pending(self) -> int:
        """Retry queued PDFs and return how many were successfully uploaded."""
        if not self.pending_dir.exists() or not self._base_url():
            return 0

        sent_count = 0
        for file_path in sorted(self.pending_dir.glob("*.pdf")):
            try:
                pdf_bytes = file_path.read_bytes()
                if await self.async_upload_pdf(pdf_bytes):
                    file_path.unlink(missing_ok=True)
                    sent_count += 1
                    _LOGGER.info("PDF en attente envoyé et supprimé : %s", file_path.name)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Nouvel échec d'envoi pour %s : %s", file_path.name, err)
        return sent_count