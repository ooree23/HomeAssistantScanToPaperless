"""Config flow for AirScan to Paperless-ngx."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_API_KEY
from homeassistant.helpers import selector

from .const import (
    CONF_PAPERLESS_PORT,
    CONF_PAPERLESS_SERVER_TRACKER,
    CONF_PAPERLESS_SSL,
    CONF_PRINTER_TRACKER,
    DEFAULT_NAME,
    DEFAULT_PAPERLESS_PORT,
    DEFAULT_PAPERLESS_SSL,
    DOMAIN,
)


class AirScanToPaperlessConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for AirScan to Paperless-ngx."""

    VERSION = 1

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
            }
        )

        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )