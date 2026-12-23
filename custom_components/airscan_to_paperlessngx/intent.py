"""Intent handlers for AirScan to Paperless-ngx."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent

from .const import DOMAIN, SERVICE_SCAN

INTENT_SCAN_DOCUMENT = "AirScanScanDocument"
ATTR_PAGES = "pages"
DEFAULT_PAGES = 1

def _extract_pages(slots: dict[str, Any] | None) -> int:
    """Extract and validate the optional pages slot from an Assist intent."""
    if not slots or ATTR_PAGES not in slots:
        return DEFAULT_PAGES

    raw_val = slots[ATTR_PAGES].get("value")
    if raw_val is None:
        return DEFAULT_PAGES

    try:
        pages = int(raw_val)
    except (TypeError, ValueError):
        return DEFAULT_PAGES

    return max(1, min(pages, 50))


async def async_setup_intents(hass: HomeAssistant) -> None:
    """Register Assist intents for the integration."""
    intent.async_register(hass, AirScanDocumentIntentHandler())


class AirScanDocumentIntentHandler(intent.IntentHandler):
    """Handle voice intent to scan a document to Paperless-ngx."""

    intent_type = INTENT_SCAN_DOCUMENT
    description = "Lance un scan vers Paperless-ngx"

    async def async_handle(self, intent_obj: intent.IntentCallback) -> intent.IntentResponse:
        """Call the scan service and return a short voice response."""
        hass = intent_obj.hass
        pages = _extract_pages(getattr(intent_obj, "slots", None))
        service_data: dict[str, Any] = {ATTR_PAGES: pages}

        try:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SCAN,
                service_data,
                blocking=True,
            )
        except HomeAssistantError as err:
            response = intent_obj.create_response()
            response.async_set_speech(f"Le scan a échoué : {err}")
            return response

        response = intent_obj.create_response()
        if pages > 1:
            response.async_set_speech(
                f"Le scan de {pages} pages est lancé et envoyé vers Paperless NGX."
            )
        else:
            response.async_set_speech("Le scan est lancé et envoyé vers Paperless NGX.")
        return response