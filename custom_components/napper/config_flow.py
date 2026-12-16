"""Config flow, reauth flow, and options flow for Napper."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
)

from .api import (
    NapperAuthError,
    NapperClient,
    NapperConnectionError,
    NapperError,
    NapperRateLimitError,
)
from .const import (
    CONF_DEVICE_ID,
    CONF_EMAIL,
    CONF_ID_TOKEN,
    CONF_OTP,
    CONF_POLL_INTERVAL,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_EXPIRY,
    CONF_USER_ID,
    DEFAULT_POLL_INTERVAL_SECONDS,
    DOMAIN,
    MAX_POLL_INTERVAL_SECONDS,
    MIN_POLL_INTERVAL_SECONDS,
)

_LOGGER = logging.getLogger(__name__)


class NapperConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Napper."""

    VERSION = 1

    def __init__(self) -> None:
        self._email: str = ""
        self._device_id: str = ""
        self._reauth_entry: ConfigEntry | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> NapperOptionsFlow:
        """Return the options flow handler."""
        return NapperOptionsFlow()

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Step 1: Collect account email and send OTP."""
        errors: dict[str, str] = {}

        if user_input is not None:
            email = str(user_input[CONF_EMAIL]).strip().lower()
            if not email or "@" not in email:
                errors["base"] = "invalid_email"
            else:
                self._email = email
                self._device_id = str(uuid.uuid4())
                client = NapperClient(
                    async_get_clientsession(self.hass),
                    device_id=self._device_id,
                )
                try:
                    await client.send_otp(email)
                except NapperRateLimitError:
                    errors["base"] = "rate_limited"
                except NapperConnectionError:
                    errors["base"] = "cannot_connect"
                except NapperError:
                    _LOGGER.debug("Failed to send Napper OTP")
                    errors["base"] = "unknown"
                else:
                    return await self.async_step_otp()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_EMAIL, default=self._email): str}
            ),
            errors=errors,
        )

    async def async_step_otp(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Step 2: Verify OTP code and create or update the config entry."""
        errors: dict[str, str] = {}

        if user_input is not None:
            otp = str(user_input[CONF_OTP]).strip()
            client = NapperClient(
                async_get_clientsession(self.hass),
                device_id=self._device_id,
            )
            try:
                tokens = await client.email_login(self._email, otp)
                babies = await client.get_babies()
            except NapperAuthError:
                errors["base"] = "invalid_auth"
            except NapperRateLimitError:
                errors["base"] = "rate_limited"
            except NapperConnectionError:
                errors["base"] = "cannot_connect"
            except NapperError:
                _LOGGER.debug("Failed during Napper OTP login")
                errors["base"] = "unknown"
            else:
                if not babies:
                    errors["base"] = "no_babies"
                else:
                    unique_id = tokens.user_id or self._email
                    data = {
                        CONF_EMAIL: self._email,
                        CONF_USER_ID: tokens.user_id,
                        CONF_DEVICE_ID: self._device_id,
                        CONF_ID_TOKEN: tokens.id_token,
                        CONF_REFRESH_TOKEN: tokens.refresh_token,
                        CONF_TOKEN_EXPIRY: tokens.expires_at,
                    }

                    if self._reauth_entry is not None:
                        return self.async_update_reload_and_abort(
                            self._reauth_entry,
                            data={**self._reauth_entry.data, **data},
                        )

                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured()

                    title = (
                        f"Napper ({babies[0].name})"
                        if len(babies) == 1
                        else f"Napper ({len(babies)} babies)"
                    )
                    return self.async_create_entry(title=title, data=data)

        return self.async_show_form(
            step_id="otp",
            data_schema=vol.Schema({vol.Required(CONF_OTP): str}),
            description_placeholders={"email": self._email},
            errors=errors,
        )

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],
    ) -> ConfigFlowResult:
        """Start reauthentication when stored tokens are rejected."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        self._email = str(entry_data.get(CONF_EMAIL, ""))
        self._device_id = str(entry_data.get(CONF_DEVICE_ID) or uuid.uuid4())
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Confirm sending a new OTP to reauthenticate."""
        errors: dict[str, str] = {}

        if user_input is not None:
            email = str(user_input.get(CONF_EMAIL, self._email)).strip().lower()
            self._email = email
            client = NapperClient(
                async_get_clientsession(self.hass),
                device_id=self._device_id,
            )
            try:
                await client.send_otp(email)
            except NapperRateLimitError:
                errors["base"] = "rate_limited"
            except NapperConnectionError:
                errors["base"] = "cannot_connect"
            except NapperError:
                errors["base"] = "unknown"
            else:
                return await self.async_step_otp()

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {vol.Required(CONF_EMAIL, default=self._email): str}
            ),
            errors=errors,
        )


class NapperOptionsFlow(OptionsFlow):
    """Handle Napper integration options."""

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Configure polling interval."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_POLL_INTERVAL: int(user_input[CONF_POLL_INTERVAL]),
                }
            )

        current_interval = int(
            self.config_entry.options.get(
                CONF_POLL_INTERVAL,
                self.config_entry.data.get(
                    CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL_SECONDS
                ),
            )
        )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_POLL_INTERVAL,
                        default=current_interval,
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_POLL_INTERVAL_SECONDS,
                            max=MAX_POLL_INTERVAL_SECONDS,
                            step=5,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                }
            ),
        )
