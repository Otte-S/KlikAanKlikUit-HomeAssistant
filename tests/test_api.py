import asyncio
import base64
import json
import struct
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from custom_components.klikaanklikuit.api import (
    BASE_URL,
    IcsAlarmRejected,
    IcsAlarmUnavailable,
    IcsAlarmUnconfirmed,
    IcsAuthError,
    IcsClient,
    IcsDevice,
    IcsError,
    build_command,
    decrypt_json,
    normalize_mac,
)

KEY = bytes.fromhex("00112233445566778899aabbccddeeff")
MAC = "001122334455"


def encrypted(data):
    raw = json.dumps(data, ensure_ascii=False).encode()
    padder = padding.PKCS7(128).padder()
    payload = padder.update(raw) + padder.finalize()
    encryptor = Cipher(algorithms.AES(KEY), modes.CBC(bytes(16))).encryptor()
    return base64.b64encode(bytes(16) + encryptor.update(payload) + encryptor.finalize()).decode()


async def test_login_uses_form_credentials_and_selects_requested_hub(aioclient_mock):
    aioclient_mock.post(
        BASE_URL + "/account.php",
        json={
            "homes": [
                {"mac": "aabbccddeeff", "aes_key": "11" * 16, "home_id": 1},
                {"mac": "00:11:22:33:44:55", "aes_key": KEY.hex(), "home_id": 2},
            ]
        },
    )
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "private@example.com", "secret")
        await client.async_login()
    request = aioclient_mock.mock_calls[0]
    assert "secret" not in str(request[1])
    assert request[2]["password_hash"] == "secret"
    assert client._home_id == 2
    assert client._key == KEY


@pytest.mark.parametrize(
    "status,body,error",
    [
        (401, {}, IcsAuthError),
        (200, {"homes": []}, IcsAuthError),
        (503, {}, IcsError),
        (200, {"homes": [{"home_id": 1}]}, IcsError),
    ],
)
async def test_login_failures(aioclient_mock, status, body, error):
    aioclient_mock.post(BASE_URL + "/account.php", status=status, json=body)
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        with pytest.raises(error):
            await IcsClient(session, MAC, "private@example.com", "secret").async_login()


async def test_request_timeout_is_bounded_and_does_not_expose_credentials(aioclient_mock):
    aioclient_mock.post(BASE_URL + "/account.php", exc=TimeoutError("secret in underlying error"))
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        with pytest.raises(IcsError) as caught:
            await IcsClient(session, MAC, "private@example.com", "secret").async_login()
    assert "secret" not in str(caught.value)
    assert caught.value.__suppress_context__


async def test_inventory_keeps_numeric_types_and_unicode_names(aioclient_mock):
    aioclient_mock.post(
        BASE_URL + "/gateway.php",
        json=[
            {"data": encrypted({"module": {"id": 42, "name": "Büro 🌡", "device": 46, "info": []}})},
            {
                "data": encrypted(
                    {"module": {"id": 43, "name": "Unknown", "device": 999, "info": []}}
                )
            },
        ],
    )
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        devices = await client.async_get_devices()
    assert devices == [IcsDevice(42, "Büro 🌡", 46), IcsDevice(43, "Unknown", 999)]


async def test_inventory_discovers_arc_alarm_accessories_and_keeps_optional_smd_info(
    aioclient_mock,
):
    smd_info = {"group": 240, "group-type": 0, "hidden": True, "disabled": False}
    aioclient_mock.post(
        BASE_URL + "/gateway.php",
        json=[
            {
                "data": encrypted(
                    {"module": {"id": 88, "name": "Motion hallway", "device": 18, "info": [1]}}
                ),
                "smd_info": smd_info,
            },
            {
                "data": encrypted(
                    {
                        "module": {
                            "id": 89,
                            "name": "Contact garage",
                            "device": 17,
                            "info": [1],
                            "smd_info": smd_info,
                        }
                    }
                )
            },
            {
                "data": encrypted(
                    {"module": {"id": 90, "name": "Remote", "device": 16, "info": [1]}}
                )
            },
            {"data": encrypted({"module": {"id": 91, "name": "Siren", "device": 20, "info": [1]}})},
        ],
    )
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        devices = await client.async_get_devices()

    assert devices == [
        IcsDevice(88, "Motion hallway", 18, smd_info),
        IcsDevice(89, "Contact garage", 17, smd_info),
        IcsDevice(90, "Remote", 16),
        IcsDevice(91, "Siren", 20),
    ]


async def test_inventory_keeps_p1_and_alarm_modules_without_info(aioclient_mock):
    aioclient_mock.post(
        BASE_URL + "/gateway.php",
        json=[
            {"data": encrypted({"module": {"id": 80, "name": "P1 Module", "device": 238}})},
            {"data": encrypted({"module": {"id": 81, "name": "Alarm Module", "device": 240}})},
            {"data": encrypted({"module": {"id": 82, "name": "Other", "device": 241}})},
        ],
    )
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        devices = await client.async_get_devices()

    assert devices == [IcsDevice(80, "P1 Module", 238), IcsDevice(81, "Alarm Module", 240)]


async def test_statuses_are_batched_and_match_ids_independent_of_response_order(aioclient_mock):
    aioclient_mock.post(
        BASE_URL + "/entity.php",
        json=[
            {"id": 2, "status": encrypted({"module": {"functions": [0, 8]}})},
            {"id": 1, "status": encrypted({"module": {"id": 1, "functions": [1]}})},
            {"id": 3, "status": None},
        ],
    )
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        client.devices = [IcsDevice(i, str(i), 1) for i in (1, 2, 3)]
        assert await client.async_get_statuses() == {1: [1], 2: [0, 8]}
    assert len(aioclient_mock.mock_calls) == 1
    assert json.loads(aioclient_mock.mock_calls[0][2]["entity_id"]) == [1, 2, 3]


def mock_entity_responses(aioclient_mock, *payloads):
    # Both POST actions use the same URL, so supply a response for each call.
    responses = []
    for body in payloads:
        response = MagicMock(status=200, exc=None, json=AsyncMock(return_value=body))
        response.__aenter__.return_value = response
        responses.append(response)
    aioclient_mock.post(BASE_URL + "/entity.php", side_effect=AsyncMock(side_effect=responses))


async def test_live_p1_status_uses_check_each_poll_not_the_batched_snapshot(aioclient_mock):
    samples = [[1000, 2000, 3000, 4000, 698, 0], [1000, 2000, 3000, 4000, 0, 155]]
    batch = [{"id": 1, "status": encrypted({"module": {"functions": [1]}})}]
    responses = []
    for functions in samples:
        responses.extend(
            (batch, [1, None, 2, encrypted({"module": {"id": 80, "functions": functions}})])
        )
    mock_entity_responses(aioclient_mock, *responses)

    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        client.devices = [IcsDevice(1, "Desk", 1), IcsDevice(80, "P1 Module", 238)]
        for functions in samples:
            assert await client.async_get_statuses() == {1: [1], 80: functions}

    assert [(call[2]["action"], call[2]["entity_id"]) for call in aioclient_mock.mock_calls] == [
        ("get-multiple", "[1]"),
        ("check", "80"),
        ("get-multiple", "[1]"),
        ("check", "80"),
    ]


async def test_missing_p1_status_does_not_discard_other_devices(aioclient_mock):
    mock_entity_responses(
        aioclient_mock,
        [{"id": 1, "status": encrypted({"module": {"functions": [1]}})}],
        [1, None, 0, None],
    )
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        client.devices = [IcsDevice(1, "Desk", 1), IcsDevice(80, "P1 Module", 238)]
        assert await client.async_get_statuses() == {1: [1]}


@pytest.mark.parametrize(("status", "error"), [(200, IcsError), (401, IcsAuthError)])
async def test_p1_only_poll_propagates_request_failure(aioclient_mock, status, error):
    aioclient_mock.post(BASE_URL + "/entity.php", status=status, json=[1, None, 0, None])
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        client.devices = [IcsDevice(80, "P1 Module", 238)]
        with pytest.raises(error):
            await client.async_get_statuses()

    assert [call[2]["action"] for call in aioclient_mock.mock_calls] == ["check"]


@pytest.mark.parametrize("body", [[], {}, [{"id": 1, "status": "broken"}]])
async def test_invalid_status_response_does_not_look_like_success(aioclient_mock, body):
    aioclient_mock.post(BASE_URL + "/entity.php", json=body)
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        client.devices = [IcsDevice(1, "Desk", 1)]
        with pytest.raises(IcsError):
            await client.async_get_statuses()


def test_command_has_compatible_header_and_encrypted_payload():
    packet = build_command(MAC, KEY, 12345, 4, 127)
    assert len(packet[:43]) == 43
    assert packet[0] == 1 and packet[2] == 128
    assert packet[3:9] == bytes.fromhex(MAC)
    assert struct.unpack_from("<I", packet, 9)[0] == 653213
    assert packet[13:29] == bytes(16)
    assert struct.unpack_from("<I", packet, 29)[0] == 12345
    assert struct.unpack_from("<H", packet, 41)[0] == len(packet[43:])
    assert decrypt_json(base64.b64encode(packet[43:]).decode(), KEY) == {
        "module": {"id": 12345, "function": 4, "value": 127}
    }


@pytest.mark.parametrize("versions", [(0,) * 7, (0,) * 9, (0,) * 7 + (-1,), (0,) * 7 + (65536,)])
def test_command_rejects_invalid_home_versions(versions):
    with pytest.raises(ValueError, match="eight unsigned 16-bit home version counters"):
        build_command(MAC, KEY, 12345, 4, 127, home_versions=versions)


@pytest.mark.parametrize("arm,value", [(True, 38), (False, 39)])
async def test_alarm_sends_one_versioned_cloud_command_and_checks_its_ticket(
    aioclient_mock, arm, value
):
    url = BASE_URL + "/command.php"
    mac = bytes.fromhex(MAC)
    versions = (9, 8, 7, 6, 5, 4, 3, 2)
    info_reply = (
        b"\x02\x00\x10"
        + mac
        + bytes(4)
        + struct.pack("<8H", *versions)
        + bytes(12)
        + b"\x01\x00\xab"
    )
    ack = (b"\x02\x00\xfc" + mac + bytes(34)).hex()
    aioclient_mock.post(url, params={"action": "add"}, json=["123"])
    aioclient_mock.post(url, params={"action": "hex-check"}, json=["confirmed", ack])
    loop = asyncio.get_running_loop()
    async with aioclient_mock.create_session(loop) as session:
        client = IcsClient(session, MAC, "e", "p", "10.0.0.2")
        client._key = KEY
        client.devices = [IcsDevice(42, "Alarm Module", 240)]
        with (
            patch("custom_components.klikaanklikuit.api.socket.socket"),
            patch.object(loop, "sock_sendto", AsyncMock()) as sendto,
            patch.object(
                loop, "sock_recvfrom", AsyncMock(return_value=(info_reply, ("10.0.0.2", 2012)))
            ),
        ):
            await client.async_send_alarm(42, arm=arm)
        assert client.last_command_transport == "cloud"

    sendto.assert_awaited_once()
    # The only LAN datagram requests information, not an alarm state change.
    request = sendto.await_args.args[1]
    assert len(request) == 43 and request[2] == 16
    submit, check = aioclient_mock.mock_calls
    packet = bytes.fromhex(submit[2]["command"])
    assert struct.unpack_from("<8H", packet, 13) == versions
    assert decrypt_json(base64.b64encode(packet[43:]).decode(), KEY) == {
        "module": {"id": 42, "function": 15, "value": value}
    }
    assert check[2]["command_id"] == "123"


@pytest.mark.parametrize("local_ip,device_type", [("", 240), ("10.0.0.2", 20)])
async def test_alarm_refuses_to_submit_without_lan_or_a_known_alarm(
    aioclient_mock, local_ip, device_type
):
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p", local_ip)
        client._key = KEY
        client.devices = [IcsDevice(42, "Device", device_type)]
        with pytest.raises(IcsAlarmUnavailable):
            await client.async_send_alarm(42, arm=False)
    assert not aioclient_mock.mock_calls


@pytest.mark.parametrize(
    "reply,error",
    [
        (["rejected"], IcsAlarmRejected),
        (["timeout"], IcsAlarmUnconfirmed),
        (["confirmed"], IcsAlarmUnconfirmed),
    ],
)
async def test_alarm_does_not_retry_a_rejected_or_unconfirmed_cloud_request(
    aioclient_mock, reply, error
):
    url = BASE_URL + "/command.php"
    aioclient_mock.post(url, params={"action": "add"}, json=[123])
    aioclient_mock.post(url, params={"action": "hex-check"}, json=reply)
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p", "10.0.0.2")
        client._key = KEY
        client.devices = [IcsDevice(42, "Alarm Module", 240)]
        with (
            patch.object(client, "_async_get_home_versions", AsyncMock(return_value=(1,) * 8)),
            pytest.raises(error),
        ):
            await client.async_send_alarm(42, arm=False)
    assert len(aioclient_mock.mock_calls) == 2


@pytest.mark.parametrize(
    "module",
    [
        None,
        {"id": 81, "functions": [1]},
        {"id": 80, "functions": []},
        {"id": 80, "functions": "bad"},
        {},
    ],
)
async def test_p1_rejects_malformed_decoded_status(aioclient_mock, module):
    aioclient_mock.post(BASE_URL + "/entity.php", json=[1, None, 2, encrypted({"module": module})])
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        with pytest.raises(IcsError, match="Could not decode P1 status"):
            await client._async_get_p1_status(80)


@pytest.mark.parametrize(
    "response",
    [{}, [{"data": "invalid"}], [{"data": encrypted({"module": {"info": [], "device": 18}})}]],
)
async def test_inventory_rejects_invalid_cloud_data(aioclient_mock, response):
    aioclient_mock.post(BASE_URL + "/gateway.php", json=response)
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        with pytest.raises(IcsError):
            await client.async_get_devices()


async def test_cloud_json_error_is_not_treated_as_success(aioclient_mock):
    aioclient_mock.post(BASE_URL + "/account.php", json={"error": "bad request"})
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        with pytest.raises(IcsError, match="Cloud returned an error response"):
            await IcsClient(session, MAC, "e", "p").async_login()


async def test_discovery_socket_failure_is_nonfatal():
    client = IcsClient(MagicMock(), MAC, "e", "p")
    with patch("custom_components.klikaanklikuit.api.socket.socket", side_effect=OSError):
        await client.async_discover()
    assert client.local_ip == ""


async def test_alarm_lan_version_timeout_fails_without_sending_alarm():
    client = IcsClient(MagicMock(), MAC, "e", "p", "10.0.0.2")
    client._key = KEY
    client.devices = [IcsDevice(42, "Alarm Module", 240)]
    with patch("custom_components.klikaanklikuit.api.socket.socket", side_effect=OSError):
        with pytest.raises(IcsAlarmUnavailable, match="fresh alarm versions"):
            await client.async_send_alarm(42, arm=False)


async def test_alarm_must_be_authenticated_before_request():
    client = IcsClient(MagicMock(), MAC, "e", "p", "10.0.0.2")
    client.devices = [IcsDevice(42, "Alarm Module", 240)]
    with pytest.raises(IcsAlarmUnavailable, match="not authenticated"):
        await client.async_send_alarm(42, arm=False)


async def test_post_submit_auth_failure_is_unconfirmed(aioclient_mock):
    url = BASE_URL + "/command.php"
    aioclient_mock.post(url, params={"action": "add"}, json=[123])
    aioclient_mock.post(url, params={"action": "hex-check"}, status=401)
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p", "10.0.0.2")
        client._key = KEY
        client.devices = [IcsDevice(42, "Alarm Module", 240)]
        with (
            patch.object(client, "_async_get_home_versions", AsyncMock(return_value=(1,) * 8)),
            pytest.raises(IcsAlarmUnconfirmed),
        ):
            await client.async_send_alarm(42, arm=False)
    assert len(aioclient_mock.mock_calls) == 2


async def test_successful_local_send_records_route(aioclient_mock):
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p", "10.0.0.2")
        client._key = KEY
        loop = asyncio.get_running_loop()
        with (
            patch("custom_components.klikaanklikuit.api.socket.socket"),
            patch.object(loop, "sock_sendto", AsyncMock()),
        ):
            await client.async_send(1, 0, 1)
    assert client.last_command_transport == "local_udp"
    assert not aioclient_mock.mock_calls


async def test_local_send_error_falls_back_to_cloud(aioclient_mock):
    aioclient_mock.post(BASE_URL + "/command.php", json=True)
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p", "10.0.0.2")
        client._key = KEY
        loop = asyncio.get_running_loop()
        with (
            patch("custom_components.klikaanklikuit.api.socket.socket"),
            patch.object(loop, "sock_sendto", AsyncMock(side_effect=OSError)),
        ):
            await client.async_send(1, 0, 1)
    assert len(aioclient_mock.mock_calls) == 1
    assert "command" in aioclient_mock.mock_calls[0][2]
    assert client.last_command_transport == "cloud"


async def test_discovery_ignores_a_different_hub():
    client = IcsClient(MagicMock(), MAC, "e", "p")
    wrong = bytes(3) + bytes.fromhex("aabbccddeeff")
    correct = bytes(3) + bytes.fromhex(MAC)
    loop = asyncio.get_running_loop()
    with (
        patch("custom_components.klikaanklikuit.api.socket.socket"),
        patch.object(loop, "sock_sendto", AsyncMock()),
        patch.object(
            loop,
            "sock_recvfrom",
            AsyncMock(side_effect=[(wrong, ("10.0.0.3", 2012)), (correct, ("10.0.0.2", 2012))]),
        ),
    ):
        await client.async_discover()
    assert client.local_ip == "10.0.0.2"


@pytest.mark.parametrize("value", ["00:11:22:33:44:55", "00-11-22-33-44-55", "001122334455"])
def test_mac_formats_share_an_identity(value):
    assert normalize_mac(value) == MAC


async def test_successful_cloud_command_accepts_an_empty_response(aioclient_mock):
    aioclient_mock.post(BASE_URL + "/command.php", text="")
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        client = IcsClient(session, MAC, "e", "p")
        client._key = KEY
        await client.async_send(1, 0, 1)
    assert len(aioclient_mock.mock_calls) == 1
    assert client.last_command_transport == "cloud"


async def test_login_does_not_select_another_accounts_hub(aioclient_mock):
    aioclient_mock.post(
        BASE_URL + "/account.php",
        json={
            "homes": [
                {"mac": "aabbccddeeff", "aes_key": KEY.hex(), "home_id": 1},
            ]
        },
    )
    async with aioclient_mock.create_session(asyncio.get_running_loop()) as session:
        with pytest.raises(IcsAuthError):
            await IcsClient(session, MAC, "e", "p").async_login()


async def test_command_repetitions_are_serialized():
    client = IcsClient(MagicMock(), MAC, "e", "p")
    client._key = KEY
    active, maximum = 0, 0
    commands = []

    async def request(endpoint, **kwargs):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        commands.append(
            decrypt_json(base64.b64encode(bytes.fromhex(kwargs["command"])[43:]).decode(), KEY)[
                "module"
            ]["id"]
        )
        await asyncio.sleep(0)
        active -= 1

    client._request = request
    await asyncio.gather(client.async_send(1, 0, 1, tries=2, delay=0), client.async_send(2, 0, 0))
    assert maximum == 1
    assert commands == [1, 1, 2]
