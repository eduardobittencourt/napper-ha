"""Tests for Napper config flow, reauth flow, and options flow."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.napper.api import (
    NapperApiError,
    NapperAuthError,
    NapperConnectionError,
    NapperRateLimitError,
    TokenSet,
)
from custom_components.napper.const import (
    CONF_EMAIL,
    CONF_OTP,
    CONF_POLL_INTERVAL,
    DOMAIN,
)

from .conftest import make_baby, make_config_entry


def _mock_flow_client() -> AsyncMock:
    client = AsyncMock()
    client.send_otp.return_value = None
    client.email_login.return_value = TokenSet(
        id_token="tok-new",
        refresh_token="ref-new",
        expires_at=int((datetime.now(UTC) + timedelta(days=30)).timestamp()),
        user_id="user-42",
    )
    client.get_babies.return_value = [make_baby()]
    return client


async def test_user_flow_success(hass: HomeAssistant) -> None:
    mock_client = _mock_flow_client()
    with (
        patch(
            "custom_components.napper.config_flow.NapperClient",
            return_value=mock_client,
        ),
        patch(
            "custom_components.napper.async_setup_entry",
            return_value=True,
        ),
    ):
        res = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "user"

        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_EMAIL: "parent@example.com"}
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "otp"

        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_OTP: "123456"}
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        assert res["title"] == "Napper (Maya)"
        assert res["data"]["user_id"] == "user-42"


async def test_user_flow_errors(hass: HomeAssistant) -> None:
    mock_client = _mock_flow_client()
    mock_client.send_otp.side_effect = NapperConnectionError("offline")

    with patch(
        "custom_components.napper.config_flow.NapperClient",
        return_value=mock_client,
    ):
        res = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_EMAIL: "not-an-email"}
        )
        assert res["errors"] == {"base": "invalid_email"}

        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_EMAIL: "parent@example.com"}
        )
        assert res["errors"] == {"base": "cannot_connect"}

        mock_client.send_otp.side_effect = NapperRateLimitError("429")
        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_EMAIL: "parent@example.com"}
        )
        assert res["errors"] == {"base": "rate_limited"}

        mock_client.send_otp.side_effect = None
        mock_client.email_login.side_effect = NapperAuthError("bad otp")
        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_EMAIL: "parent@example.com"}
        )
        assert res["step_id"] == "otp"

        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_OTP: "000000"}
        )
        assert res["errors"] == {"base": "invalid_auth"}


async def test_reauth_and_options_flow(hass: HomeAssistant) -> None:
    entry = make_config_entry()
    entry.add_to_hass(hass)

    mock_client = _mock_flow_client()
    with (
        patch(
            "custom_components.napper.config_flow.NapperClient",
            return_value=mock_client,
        ),
        patch(
            "custom_components.napper.async_setup_entry",
            return_value=True,
        ),
    ):
        res = await entry.start_reauth_flow(hass)
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "reauth_confirm"

        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_EMAIL: "parent@example.com"}
        )
        assert res["step_id"] == "otp"

        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_OTP: "654321"}
        )
        assert res["type"] == FlowResultType.ABORT
        assert res["reason"] == "reauth_successful"
        assert entry.data["id_token"] == "tok-new"

        # Options flow must open and save without AttributeError
        opt = await hass.config_entries.options.async_init(entry.entry_id)
        assert opt["type"] == FlowResultType.FORM
        opt = await hass.config_entries.options.async_configure(
            opt["flow_id"], {CONF_POLL_INTERVAL: 120}
        )
        assert opt["type"] == FlowResultType.CREATE_ENTRY
        assert entry.options[CONF_POLL_INTERVAL] == 120


async def test_config_flow_remaining_error_paths(hass: HomeAssistant) -> None:
    mock_client = _mock_flow_client()

    with patch(
        "custom_components.napper.config_flow.NapperClient",
        return_value=mock_client,
    ):
        # Unknown NapperError on send_otp
        mock_client.send_otp.side_effect = NapperApiError("unexpected")
        res = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_EMAIL: "parent@example.com"}
        )
        assert res["errors"] == {"base": "unknown"}

        # Move to OTP step and test rate_limited, cannot_connect, unknown, no_babies
        mock_client.send_otp.side_effect = None
        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_EMAIL: "parent@example.com"}
        )
        assert res["step_id"] == "otp"

        for exc, expected_err in (
            (NapperRateLimitError("429"), "rate_limited"),
            (NapperConnectionError("down"), "cannot_connect"),
            (NapperApiError("500"), "unknown"),
        ):
            mock_client.email_login.side_effect = exc
            res = await hass.config_entries.flow.async_configure(
                res["flow_id"], {CONF_OTP: "111111"}
            )
            assert res["errors"] == {"base": expected_err}

        mock_client.email_login.side_effect = None
        mock_client.get_babies.return_value = []
        res = await hass.config_entries.flow.async_configure(
            res["flow_id"], {CONF_OTP: "111111"}
        )
        assert res["errors"] == {"base": "no_babies"}

    # Reauth confirm error paths
    entry = make_config_entry()
    entry.add_to_hass(hass)
    with patch(
        "custom_components.napper.config_flow.NapperClient",
        return_value=mock_client,
    ):
        res = await entry.start_reauth_flow(hass)
        for exc, expected_err in (
            (NapperRateLimitError("429"), "rate_limited"),
            (NapperConnectionError("down"), "cannot_connect"),
            (NapperApiError("500"), "unknown"),
        ):
            mock_client.send_otp.side_effect = exc
            res = await hass.config_entries.flow.async_configure(
                res["flow_id"], {CONF_EMAIL: "parent@example.com"}
            )
            assert res["errors"] == {"base": expected_err}
