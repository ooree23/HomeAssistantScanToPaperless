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
    CONF_CONTENT_TYPE,
    CONF_PAPERLESS_HOST,
    CONF_PAPERLESS_PORT,
    CONF_PAPERLESS_SERVER_TRACKER,
    CONF_PAPERLESS_SSL,
    CONF_SCANNER_HOST,
    CONF_SCANNER_TRACKER,
    CONF_AUTO_INSTALL_SENTENCES,
    CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE,
    CONTENT_TYPE_OPTIONS,
    DEFAULT_CONTENT_TYPE,
    DEFAULT_NAME,
    DEFAULT_PAPERLESS_PORT,
    DEFAULT_PAPERLESS_SSL,
    DOMAIN,
)


def _normalize_optional_str(value: Any) -> str | None:
    """Return stripped non-empty string or None."""
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned if cleaned else None
    return None


def _normalize_content_type(value: Any) -> str:
    """Return a valid ContentType option or default."""
    if isinstance(value, str) and value in CONTENT_TYPE_OPTIONS:
        return value
    return DEFAULT_CONTENT_TYPE


def _build_config_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    """Build shared config/options schema for scanner and Paperless-ngx."""
    data = defaults or {}

    scanner_fields: dict[Any, Any] = {}
    if data.get(CONF_SCANNER_TRACKER):
        scanner_fields[
            vol.Optional(CONF_SCANNER_TRACKER, default=data[CONF_SCANNER_TRACKER])
        ] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain="device_tracker")
        )
    else:
        scanner_fields[vol.Optional(CONF_SCANNER_TRACKER)] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain="device_tracker")
        )

    if data.get(CONF_SCANNER_HOST):
        scanner_fields[
            vol.Optional(CONF_SCANNER_HOST, default=data[CONF_SCANNER_HOST])
        ] = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
        )
    else:
        scanner_fields[vol.Optional(CONF_SCANNER_HOST)] = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
        )

    scanner_fields[
        vol.Optional(
            CONF_CONTENT_TYPE,
            default=_normalize_content_type(data.get(CONF_CONTENT_TYPE)),
        )
    ] = selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=CONTENT_TYPE_OPTIONS,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )

    paperless_fields: dict[Any, Any] = {}
    if data.get(CONF_PAPERLESS_SERVER_TRACKER):
        paperless_fields[
            vol.Optional(
                CONF_PAPERLESS_SERVER_TRACKER,
                default=data[CONF_PAPERLESS_SERVER_TRACKER],
            )
        ] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain="device_tracker")
        )
    else:
        paperless_fields[vol.Optional(CONF_PAPERLESS_SERVER_TRACKER)] = (
            selector.EntitySelector(
                selector.EntitySelectorConfig(domain="device_tracker")
            )
        )

    if data.get(CONF_PAPERLESS_HOST):
        paperless_fields[
            vol.Optional(CONF_PAPERLESS_HOST, default=data[CONF_PAPERLESS_HOST])
        ] = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
        )
    else:
        paperless_fields[vol.Optional(CONF_PAPERLESS_HOST)] = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
        )

    paperless_fields[
        vol.Required(CONF_API_KEY, default=data.get(CONF_API_KEY, ""))
    ] = selector.TextSelector(
        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
    )

    paperless_fields[
        vol.Optional(
            CONF_PAPERLESS_PORT,
            default=data.get(CONF_PAPERLESS_PORT, DEFAULT_PAPERLESS_PORT),
        )
    ] = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=1,
            max=65535,
            mode=selector.NumberSelectorMode.BOX,
        )
    )

    paperless_fields[
        vol.Optional(
            CONF_PAPERLESS_SSL,
            default=data.get(CONF_PAPERLESS_SSL, DEFAULT_PAPERLESS_SSL),
        )
    ] = selector.BooleanSelector()

    assist_fields: dict[Any, Any] = {
        vol.Optional(
            CONF_AUTO_INSTALL_SENTENCES,
            default=data.get(CONF_AUTO_INSTALL_SENTENCES, CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE),
        ): selector.BooleanSelector()
    }

    return vol.Schema(
        {
            vol.Required("scanner"): section(vol.Schema(scanner_fields)),
            vol.Required("paperless"): section(vol.Schema(paperless_fields)),
            vol.Required("assist"): section(vol.Schema(assist_fields)),
        }
    )


def _parse_and_validate_input(
        user_input: dict[str, Any],
) -> tuple[dict[str, str], dict[str, Any]]:
    """Validate section inputs and return (errors, normalized_data)."""
    errors: dict[str, str] = {}
    scanner_data = user_input.get("scanner", {})
    paperless_data = user_input.get("paperless", {})
    assist_data = user_input.get("assist", {})

    scanner_tracker = _normalize_optional_str(scanner_data.get(CONF_SCANNER_TRACKER))
    scanner_host = _normalize_optional_str(scanner_data.get(CONF_SCANNER_HOST))
    paperless_tracker = _normalize_optional_str(
        paperless_data.get(CONF_PAPERLESS_SERVER_TRACKER)
    )
    paperless_host = _normalize_optional_str(paperless_data.get(CONF_PAPERLESS_HOST))
    api_key = str(paperless_data.get(CONF_API_KEY, "")).strip()
    content_type = _normalize_content_type(scanner_data.get(CONF_CONTENT_TYPE))
    auto_install_sentences = bool(assist_data.get(CONF_AUTO_INSTALL_SENTENCES, CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE))

    try:
        port = int(paperless_data.get(CONF_PAPERLESS_PORT, DEFAULT_PAPERLESS_PORT))
    except (ValueError, TypeError):
        port = -1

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

    if errors:
        return errors, {}

    parsed: dict[str, Any] = {
        CONF_API_KEY: api_key,
        CONF_PAPERLESS_PORT: port,
        CONF_PAPERLESS_SSL: bool(
            paperless_data.get(CONF_PAPERLESS_SSL, DEFAULT_PAPERLESS_SSL)
        ),
        CONF_CONTENT_TYPE: content_type,
        CONF_SCANNER_TRACKER: scanner_tracker,
        CONF_SCANNER_HOST: scanner_host,
        CONF_PAPERLESS_SERVER_TRACKER: paperless_tracker,
        CONF_PAPERLESS_HOST: paperless_host,
        CONF_AUTO_INSTALL_SENTENCES: auto_install_sentences
    }
    return {}, parsed


def _build_entry_data(
        parsed: dict[str, Any],
        existing_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build clean config entry data without stale mutually exclusive target keys."""
    data: dict[str, Any] = dict(existing_data) if existing_data else {}

    data[CONF_API_KEY] = parsed[CONF_API_KEY]
    data[CONF_PAPERLESS_PORT] = parsed[CONF_PAPERLESS_PORT]
    data[CONF_PAPERLESS_SSL] = parsed[CONF_PAPERLESS_SSL]
    data[CONF_CONTENT_TYPE] = parsed[CONF_CONTENT_TYPE]
    data[CONF_AUTO_INSTALL_SENTENCES] = parsed[CONF_AUTO_INSTALL_SENTENCES]

    for key in (
            CONF_SCANNER_TRACKER,
            CONF_SCANNER_HOST,
            CONF_PAPERLESS_SERVER_TRACKER,
            CONF_PAPERLESS_HOST,
    ):
        value = parsed.get(key)
        if value:
            data[key] = value
        else:
            data.pop(key, None)

    return data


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
            errors, parsed = _parse_and_validate_input(user_input)
            if not errors:
                printer_id = parsed[CONF_SCANNER_TRACKER] or parsed[CONF_SCANNER_HOST]
                paperless_id = (
                        parsed[CONF_PAPERLESS_SERVER_TRACKER] or parsed[CONF_PAPERLESS_HOST]
                )
                await self.async_set_unique_id(f"{printer_id}_{paperless_id}")
                self._abort_if_unique_id_configured()

                return self.async_create_entry(
                    title=DEFAULT_NAME,
                    data=_build_entry_data(parsed),
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_build_config_schema(),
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
            errors, parsed = _parse_and_validate_input(user_input)
            if not errors:
                updated_data = _build_entry_data(parsed, current_data)
                self.hass.config_entries.async_update_entry(
                    self.config_entry,
                    data=updated_data,
                )
                await self.hass.config_entries.async_reload(self.config_entry.entry_id)
                return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id="init",
            data_schema=_build_config_schema(current_data),
            errors=errors,
        )