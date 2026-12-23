"""Intent handlers for AirScan to Paperless-ngx."""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent

from .const import DOMAIN, SERVICE_SCAN

INTENT_SCAN_DOCUMENT = "AirScanScanDocument"


@callback
def async_setup_intents(hass: HomeAssistant) -> None:
    """Register Assist intents for the integration."""
    intent.async_register(hass, AirScanDocumentIntentHandler())


class AirScanDocumentIntentHandler(intent.IntentHandler):
    """Handle voice intent to scan a document to Paperless-ngx."""

    intent_type = INTENT_SCAN_DOCUMENT
    description = "Lance un scan vers Paperless-ngx"

    async def async_handle(self, intent_obj: intent.IntentCallback) -> intent.IntentResponse:
        """Call the scan service and return a short voice response."""
        hass = intent_obj.hass
        try:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SCAN,
                blocking=True,
            )
        except HomeAssistantError as err:
            response = intent_obj.create_response()
            response.async_set_speech(f"Le scan a échoué : {err}")
            return response

        response = intent_obj.create_response()
        response.async_set_speech("Le scan est lancé et envoyé vers Paperless NGX.")
        return response