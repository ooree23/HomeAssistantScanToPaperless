"""Config flow for AirScan to Paperless-ngx."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_API_KEY
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector

from .const import (
    CONF_PAPERLESS_HOST,
    CONF_PAPERLESS_PORT,
    CONF_PAPERLESS_SERVER_TRACKER,
    CONF_PAPERLESS_SSL,
    CONF_SCANNER_HOST,
    CONF_SCANNER_TRACKER,
    CONF_SYNC_SCANNER_OCR,
    DEFAULT_NAME,
    DEFAULT_PAPERLESS_PORT,
    DEFAULT_PAPERLESS_SSL,
    DEFAULT_SYNC_SCANNER_OCR,
    DOMAIN,
)


def _normalize_optional_str(value: Any) -> str | None:
    """Return stripped non-empty string or None."""
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned if cleaned else None
    return None


class AirScanToPaperlessConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for AirScan to Paperless-ngx."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Create the options flow for AirScan to Paperless-ngx."""
        return AirScanOptionsFlowHandler()

    async def async_step_user(
            self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            scanner_data = user_input.get("scanner", {})
            paperless_data = user_input.get("paperless", {})

            scanner_tracker = _normalize_optional_str(
                scanner_data.get(CONF_SCANNER_TRACKER)
            )
            scanner_host = _normalize_optional_str(scanner_data.get(CONF_SCANNER_HOST))
            paperless_tracker = _normalize_optional_str(
                paperless_data.get(CONF_PAPERLESS_SERVER_TRACKER)
            )
            paperless_host = _normalize_optional_str(
                paperless_data.get(CONF_PAPERLESS_HOST)
            )
            api_key = str(paperless_data.get(CONF_API_KEY, "")).strip()
            port = int(paperless_data.get(CONF_PAPERLESS_PORT, DEFAULT_PAPERLESS_PORT))

            if not scanner_tracker and not scanner_host:
                errors["base"] = "missing_printer_target"
            elif scanner_tracker and scanner_host:
                errors["base"] = "both_printer_set"
            elif not paperless_tracker and not paperless_host:
                errors["base"] = "missing_paperless_target"
            elif paperless_tracker and paperless_host:
                errors["base"] = "both_paperless_set"
            elif not api_key:
                errors[CONF_API_KEY] = "invalid_api_key"
            elif port < 1 or port > 65535:
                errors[CONF_PAPERLESS_PORT] = "invalid_port"
            else:
                printer_id = scanner_tracker or scanner_host
                paperless_id = paperless_tracker or paperless_host
                await self.async_set_unique_id(f"{printer_id}_{paperless_id}")
                self._abort_if_unique_id_configured()

                data: dict[str, Any] = {
                    CONF_API_KEY: api_key,
                    CONF_PAPERLESS_PORT: port,
                    CONF_PAPERLESS_SSL: bool(
                        paperless_data.get(CONF_PAPERLESS_SSL, DEFAULT_PAPERLESS_SSL)
                    ),
                    CONF_SYNC_SCANNER_OCR: bool(
                        scanner_data.get(CONF_SYNC_SCANNER_OCR, DEFAULT_SYNC_SCANNER_OCR)
                    ),
                }
                if scanner_tracker:
                    data[CONF_SCANNER_TRACKER] = scanner_tracker
                if scanner_host:
                    data[CONF_SCANNER_HOST] = scanner_host
                if paperless_tracker:
                    data[CONF_PAPERLESS_SERVER_TRACKER] = paperless_tracker
                if paperless_host:
                    data[CONF_PAPERLESS_HOST] = paperless_host

                return self.async_create_entry(title=DEFAULT_NAME, data=data)

        schema = vol.Schema(
            {
                vol.Required("scanner"): section(
                    vol.Schema(
                        {
                            vol.Optional(CONF_SCANNER_TRACKER): selector.EntitySelector(
                                selector.EntitySelectorConfig(domain="device_tracker")
                            ),
                            vol.Optional(CONF_SCANNER_HOST): selector.TextSelector(
                                selector.TextSelectorConfig(
                                    type=selector.TextSelectorType.TEXT
                                )
                            ),
                            vol.Optional(
                                CONF_SYNC_SCANNER_OCR, default=DEFAULT_SYNC_SCANNER_OCR
                            ): selector.BooleanSelector(),
                        }
                    )
                ),
                vol.Required("paperless"): section(
                    vol.Schema(
                        {
                            vol.Optional(
                                CONF_PAPERLESS_SERVER_TRACKER
                            ): selector.EntitySelector(
                                selector.EntitySelectorConfig(domain="device_tracker")
                            ),
                            vol.Optional(CONF_PAPERLESS_HOST): selector.TextSelector(
                                selector.TextSelectorConfig(
                                    type=selector.TextSelectorType.TEXT
                                )
                            ),
                            vol.Required(CONF_API_KEY): selector.TextSelector(
                                selector.TextSelectorConfig(
                                    type=selector.TextSelectorType.PASSWORD
                                )
                            ),
                            vol.Optional(
                                CONF_PAPERLESS_PORT, default=DEFAULT_PAPERLESS_PORT
                            ): selector.NumberSelector(
                                selector.NumberSelectorConfig(
                                    min=1,
                                    max=65535,
                                    mode=selector.NumberSelectorMode.BOX,
                                )
                            ),
                            vol.Optional(
                                CONF_PAPERLESS_SSL, default=DEFAULT_PAPERLESS_SSL
                            ): selector.BooleanSelector(),
                        }
                    )
                ),
            }
        )

        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )


class AirScanOptionsFlowHandler(OptionsFlow):
    """Handle options flow for AirScan to Paperless-ngx."""

    async def async_step_init(
            self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        current_data = self.config_entry.data

        if user_input is not None:
            api_key = str(user_input.get(CONF_API_KEY, "")).strip()
            port = int(user_input.get(CONF_PAPERLESS_PORT, DEFAULT_PAPERLESS_PORT))

            if not api_key:
                errors[CONF_API_KEY] = "invalid_api_key"
            elif port < 1 or port > 65535:
                errors[CONF_PAPERLESS_PORT] = "invalid_port"
            else:
                updated_data = {
                    **current_data,
                    CONF_API_KEY: api_key,
                    CONF_PAPERLESS_PORT: port,
                    CONF_PAPERLESS_SSL: bool(user_input[CONF_PAPERLESS_SSL]),
                    CONF_SYNC_SCANNER_OCR: bool(user_input[CONF_SYNC_SCANNER_OCR]),
                }
                self.hass.config_entries.async_update_entry(
                    self.config_entry,
                    data=updated_data,
                )
                await self.hass.config_entries.async_reload(self.config_entry.entry_id)
                return self.async_create_entry(title="", data={})

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_API_KEY,
                    default=current_data.get(CONF_API_KEY, ""),
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Optional(
                    CONF_PAPERLESS_PORT,
                    default=current_data.get(CONF_PAPERLESS_PORT, DEFAULT_PAPERLESS_PORT),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=65535,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CONF_PAPERLESS_SSL,
                    default=current_data.get(CONF_PAPERLESS_SSL, DEFAULT_PAPERLESS_SSL),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_SYNC_SCANNER_OCR,
                    default=current_data.get(
                        CONF_SYNC_SCANNER_OCR, DEFAULT_SYNC_SCANNER_OCR
                    ),
                ): selector.BooleanSelector(),
            }
        )

        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
        )