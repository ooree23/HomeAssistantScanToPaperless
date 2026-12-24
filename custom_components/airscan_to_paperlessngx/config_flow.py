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
from homeassistant.helpers import selector

from .const import (
    CONF_PAPERLESS_PORT,
    CONF_PAPERLESS_SERVER_TRACKER,
    CONF_PAPERLESS_SSL,
    CONF_PRINTER_TRACKER,
    CONF_SYNC_SCANNER_OCR,
    DEFAULT_NAME,
    DEFAULT_PAPERLESS_PORT,
    DEFAULT_PAPERLESS_SSL,
    DEFAULT_SYNC_SCANNER_OCR,
    DOMAIN,
)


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
            api_key = user_input[CONF_API_KEY].strip()
            port = int(user_input[CONF_PAPERLESS_PORT])

            if not api_key:
                errors[CONF_API_KEY] = "invalid_api_key"
            elif port < 1 or port > 65535:
                errors[CONF_PAPERLESS_PORT] = "invalid_port"
            else:
                await self.async_set_unique_id(
                    f"{user_input[CONF_PRINTER_TRACKER]}_{user_input[CONF_PAPERLESS_SERVER_TRACKER]}"
                )
                self._abort_if_unique_id_configured()

                data = {
                    **user_input,
                    CONF_API_KEY: api_key,
                    CONF_PAPERLESS_PORT: port,
                    CONF_SYNC_SCANNER_OCR: bool(
                        user_input.get(CONF_SYNC_SCANNER_OCR, DEFAULT_SYNC_SCANNER_OCR)
                    ),
                }
                return self.async_create_entry(title=DEFAULT_NAME, data=data)

        schema = vol.Schema(
            {
                vol.Required(CONF_PRINTER_TRACKER): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="device_tracker")
                ),
                vol.Required(CONF_PAPERLESS_SERVER_TRACKER): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="device_tracker")
                ),
                vol.Required(CONF_API_KEY): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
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
                vol.Optional(
                    CONF_SYNC_SCANNER_OCR, default=DEFAULT_SYNC_SCANNER_OCR
                ): selector.BooleanSelector(),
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
            api_key = user_input[CONF_API_KEY].strip()
            port = int(user_input[CONF_PAPERLESS_PORT])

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