"""Intent handlers for AirScan to Paperless-ngx."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent

import voluptuous as vol
import logging

from .const import DOMAIN, SERVICE_SCAN, SERVICE_PARAM_PAGES

INTENT_SCAN_DOCUMENT = "AirScanScanDocument"
SENTENCE_ATTR_PAGES = "pages_count"
DEFAULT_PAGES = 1

_LOGGER = logging.getLogger(__name__)

def _extract_pages(slots: dict[str, Any] | None) -> int:
    _LOGGER.debug('Got slots : %s', slots)
    """Got slots : {'pages_count': {'value': 3.0, 'text': '3'}}"""
    """Extract and validate the optional pages slot from an Assist intent."""
    if not slots or SENTENCE_ATTR_PAGES not in slots:
        return DEFAULT_PAGES

    raw_val = slots[SENTENCE_ATTR_PAGES].get("value")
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
    slot_schema = {
        SENTENCE_ATTR_PAGES: vol.Any(int, float, str),
    }

    async def async_handle(self, intent_obj: intent.IntentCallback) -> intent.IntentResponse:
        """Call the scan service and return a short voice response."""
        hass = intent_obj.hass
        _LOGGER.debug('Handle with intent_obj : %s', intent_obj)
        pages = _extract_pages(getattr(intent_obj, "slots", None))
        _LOGGER.debug('Should now scan %s pages', pages)
        service_data: dict[str, Any] = {SERVICE_PARAM_PAGES: pages}

        try:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SCAN,
                service_data,
                blocking=True,
            )
        except HomeAssistantError as err:
            response = intent_obj.create_response()
            response.async_set_speech(f"Le scan n\'a pas été envoyé à Paperless NGX : {err}")
            return response

        response = intent_obj.create_response()
        if pages > 1:
            response.async_set_speech(
                f"Le scan de {pages} pages a été envoyé vers Paperless NGX."
            )
        else:
            response.async_set_speech("La page scannée a été envoyée vers Paperless NGX.")
        return response