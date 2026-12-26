"""Intent handlers for AirScan to Paperless-ngx."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent
from homeassistant.helpers.translation import async_get_translations

from .const import DOMAIN, SERVICE_PARAM_PAGES, SERVICE_SCAN

INTENT_SCAN_DOCUMENT = "AirScanScanDocument"
SENTENCE_ATTR_PAGES = "pages_count"
DEFAULT_PAGES = 1

SPEECH_MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "error": "The scan could not be sent to Paperless-ngx: {err}",
        "success_one": "The scanned page was sent to Paperless-ngx.",
        "success_many": "The {pages}-page scan was sent to Paperless-ngx.",
    },
    "fr": {
        "error": "Le scan n'a pas pu être envoyé à Paperless-ngx: {err}",
        "success_one": "Le scan de la page a bien été envoyé à Paperless-ngx.",
        "success_many": "Le scan des {pages} pages a bien été envoyé à Paperless-ngx.",
    }
}

_LOGGER = logging.getLogger(__name__)


def _extract_pages(slots: dict[str, Any] | None) -> int:
    """Extract and validate the optional pages slot from an Assist intent."""
    _LOGGER.debug("Got slots : %s", slots)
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


async def _async_get_speech_messages(hass: HomeAssistant, language: str | None) -> dict[str, str]:
    """Load translated speech messages from integration translations with fallback."""
    lang = (language or hass.config.language or "en").strip().lower()
    short_lang = lang.split("-")[0] if lang else "en"
    fallback = SPEECH_MESSAGES.get(short_lang, SPEECH_MESSAGES["en"])

    candidates: list[str] = []
    if lang:
        candidates.append(lang)
    if short_lang and short_lang not in candidates:
        candidates.append(short_lang)
    if "en" not in candidates:
        candidates.append("en")

    prefix = f"component.{DOMAIN}.intent.scan_document."

    for candidate_lang in candidates:
        try:
            translations = await async_get_translations(
                hass,
                candidate_lang,
                "intent",
                integrations=[DOMAIN],
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug(
                "Impossible de charger les traductions pour la langue '%s' : %s",
                candidate_lang,
                err,
            )
            continue

        error_msg = translations.get(f"{prefix}error")
        one_msg = translations.get(f"{prefix}success_one")
        many_msg = translations.get(f"{prefix}success_many")

        if error_msg and one_msg and many_msg:
            return {
                "error": error_msg,
                "success_one": one_msg,
                "success_many": many_msg,
            }

    return fallback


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
        _LOGGER.debug("Handle with intent_obj : %s", intent_obj)
        pages = _extract_pages(getattr(intent_obj, "slots", None))
        _LOGGER.debug("Should now scan %s pages", pages)
        service_data: dict[str, Any] = {SERVICE_PARAM_PAGES: pages}

        language = getattr(intent_obj, "language", None) or hass.config.language
        msgs = await _async_get_speech_messages(hass, language)

        try:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SCAN,
                service_data,
                blocking=True,
            )
        except HomeAssistantError as err:
            response = intent_obj.create_response()
            response.async_set_speech(msgs["error"].format(err=err))
            return response

        response = intent_obj.create_response()
        if pages > 1:
            response.async_set_speech(msgs["success_many"].format(pages=pages))
        else:
            response.async_set_speech(msgs["success_one"])
        return response