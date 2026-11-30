"""Cloud login uses one isolated, short-lived session per attempt."""

import asyncio
from contextlib import asynccontextmanager, suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ThreadedResolver
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers import aiohttp_client
from yarl import URL

from test_entity_upgrade import KEY, MAC, PID, ROOT, advertisement

COOKIE_ORIGIN = URL("https://account.xiaomi.com/")


@asynccontextmanager
async def cloud_flow(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    from custom_components.miband import config_flow

    hass = HomeAssistant(str(tmp_path))
    flow = config_flow.MiBandConfigFlow()
    flow.hass = hass
    flow.handler = "miband"
    flow.flow_id = "test-cloud-login"
    flow.context = {"source": "user", "title_placeholders": {"name": "Band"}}
    flow._discovery_info = advertisement(PID, 0x6461, b"\x01", 1)
    flow._discovered_device = config_flow.DeviceData()
    assert flow._discovered_device.supported(flow._discovery_info)

    sessions = []
    create = config_flow.async_create_clientsession

    def isolated_session(*args, **kwargs):
        session = create(*args, **kwargs)
        assert session is not shared and session.connector is shared.connector
        sessions.append(session)
        return session

    try:
        with (
            patch.object(
                aiohttp_client, "_async_get_or_create_resolver",
                return_value=ThreadedResolver(),
            ),
            patch.object(config_flow, "async_create_clientsession", isolated_session),
        ):
            shared = aiohttp_client.async_get_clientsession(hass)
            yield config_flow, flow, shared, sessions
    finally:
        await hass.async_stop(force=True)


def assert_released(session, shared):
    assert session.closed
    assert not session.cookie_jar.filter_cookies(COOKIE_ORIGIN)
    assert not shared.cookie_jar.filter_cookies(COOKIE_ORIGIN)
    assert not shared.closed and not shared.connector.closed


@pytest.mark.parametrize("outcome", ["success", "bad_password", "api_error"])
def test_password_login_mask_and_isolation(tmp_path, monkeypatch, outcome):
    async def run():
        async with cloud_flow(tmp_path, monkeypatch) as (config, flow, shared, sessions):
            form = await flow.async_step_password_cloud_auth()
            selector = form["data_schema"].schema[CONF_PASSWORD]
            assert selector.serialize()["selector"]["text"]["type"] == "password"
            assert sessions == []

            async def fetch_device(address):
                assert address == MAC
                session, = sessions
                session.cookie_jar.update_cookies(
                    {"serviceToken": "password-fixture"}, COOKIE_ORIGIN
                )
                assert not shared.cookie_jar.filter_cookies(COOKIE_ORIGIN)
                if outcome == "bad_password":
                    raise config.XiaomiCloudInvalidAuthenticationException("Invalid password")
                if outcome == "api_error":
                    raise config.XiaomiCloudException("Service unavailable")
                return config.XiaomiCloudBLEDevice("Band", MAC, KEY.hex())

            fetcher = SimpleNamespace(get_device_info=fetch_device)
            with patch.object(config, "XiaomiCloudTokenFetch", return_value=fetcher) as factory:
                credentials = {CONF_USERNAME: "test-user", CONF_PASSWORD: "test-password"}
                if outcome == "api_error":
                    with pytest.raises(AbortFlow, match="api_error"):
                        await flow.async_step_password_cloud_auth(credentials)
                else:
                    result = await flow.async_step_password_cloud_auth(credentials)
                    if outcome == "bad_password":
                        assert result["errors"] == {"base": "auth_failed"}
                        assert result["data_schema"].schema[CONF_PASSWORD] is not str
                    else:
                        assert result["data"] == {"bindkey": KEY.hex(), "pd_id": PID}
            session, = sessions
            factory.assert_called_once_with("test-user", "test-password", session)
            assert_released(session, shared)

    asyncio.run(run())


@pytest.mark.parametrize("outcome", ["success", "poll_error", "cancelled", "qr_error"])
def test_qr_login_keeps_one_session_until_poll_finishes(tmp_path, monkeypatch, outcome):
    async def run():
        async with cloud_flow(tmp_path, monkeypatch) as (config, flow, shared, sessions):
            qr = config.XiaomiCloudQrCode("https://example.test/qr", "https://example.test/login")
            advance = asyncio.Event()

            async def get_qr():
                session, = sessions
                session.cookie_jar.update_cookies({"challenge": "qr-fixture"}, COOKIE_ORIGIN)
                if outcome == "qr_error":
                    raise config.XiaomiCloudInvalidAuthenticationException("No QR")
                return qr

            async def poll(address):
                assert address == MAC
                await advance.wait()
                assert sessions[0].cookie_jar.filter_cookies(COOKIE_ORIGIN)["challenge"].value == "qr-fixture"
                assert not shared.cookie_jar.filter_cookies(COOKIE_ORIGIN)
                if outcome == "poll_error":
                    raise config.XiaomiCloudException("Poll failed")
                return config.XiaomiCloudBLEDevice("Band", MAC, KEY.hex())

            fetcher = SimpleNamespace(get_login_qrcode=AsyncMock(side_effect=get_qr), get_device_info=poll)
            with patch.object(config, "XiaomiCloudTokenFetch", return_value=fetcher) as factory:
                if outcome == "qr_error":
                    with pytest.raises(AbortFlow, match="api_error"):
                        await flow.async_step_qrcode_cloud_auth()
                else:
                    first = await flow.async_step_qrcode_cloud_auth()
                    repeat = await flow.async_step_qrcode_cloud_auth()
                    task = first["progress_task"]
                    assert repeat["progress_task"] is task
                    assert repeat["description_placeholders"] == first["description_placeholders"]
                    assert not sessions[0].closed
                    if outcome == "cancelled":
                        flow.async_set_progress_task(task)
                        flow.async_cancel_progress_task()
                    else:
                        advance.set()
                    with suppress(asyncio.CancelledError, config.XiaomiCloudException):
                        await task
                    result = await flow.async_step_qrcode_cloud_auth()
                    if outcome == "success":
                        assert result["step_id"] == "qrcode_finish_login"
                        entry = await flow.async_step_qrcode_finish_login()
                        assert entry["data"] == {"bindkey": KEY.hex(), "pd_id": PID}
                    else:
                        assert result["step_id"] == "qrcode_connection_failed"
            fetcher.get_login_qrcode.assert_awaited_once()
            session, = sessions
            factory.assert_called_once_with(session=session)
            assert_released(session, shared)

    asyncio.run(run())
