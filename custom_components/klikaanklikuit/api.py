from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import struct
from dataclasses import dataclass
from typing import Any, Literal

import aiohttp
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .const import ALARM_DEVICE_TYPE, P1_DEVICE_TYPE
from .tracked_gateway import HEADER_SIZE, TrackingError, TrackingRejected, submit_and_confirm

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://trustsmartcloud2.com/ics2000_api"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15)
DEVICE_INFO_TYPE = 16
ALARM_COMMAND_DEADLINE = 20
DISCOVERY_PACKET = bytes.fromhex(
    "010003ffffffffffffca000000010400044795000401040004000400040000000000000000020000003000"
)


class IcsError(Exception):
    pass


class IcsAuthError(IcsError):
    pass


class IcsAlarmUnavailable(IcsError):
    """The alarm command could not be prepared; nothing was submitted."""


class IcsAlarmRejected(IcsError):
    """The cloud or gateway reported rejection."""


class IcsAlarmUnconfirmed(IcsError):
    """The command outcome is unknown; do not retry automatically."""


def alarm_status_code(status: list[object]) -> int | None:
    """Read the reported alarm state, never the command slot."""
    return status[0] if status and type(status[0]) is int else None


def normalize_mac(value: str) -> str:
    normalized = re.sub(r"[:-]", "", value.strip()).lower()
    if not re.fullmatch(r"[0-9a-f]{12}", normalized):
        raise ValueError("Invalid MAC address")
    return normalized


def normalize_ip(value: str) -> str:
    return str(ipaddress.IPv4Address(value.strip())) if value.strip() else ""


def decrypt_json(value: str, key: bytes) -> dict[str, Any]:
    raw = base64.b64decode(value, validate=True)
    decryptor = Cipher(algorithms.AES(key), modes.CBC(raw[:16])).decryptor()
    padded = decryptor.update(raw[16:]) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    decoded = json.loads((unpadder.update(padded) + unpadder.finalize()).decode())
    if not isinstance(decoded, dict):
        raise ValueError("Expected an object")
    return decoded


def build_command(
    mac: str,
    key: bytes,
    entity: int,
    function: int,
    value: int,
    *,
    home_versions: tuple[int, ...] | None = None,
    magic_number: int = 653213,
) -> bytes:
    """Encode a command without sending it; omitted versions preserve the legacy header."""
    if home_versions is not None and (
        len(home_versions) != 8
        or any(type(version) is not int or not 0 <= version <= 0xFFFF for version in home_versions)
    ):
        raise ValueError("Expected eight unsigned 16-bit home version counters")
    payload = json.dumps(
        {"module": {"id": entity, "function": function, "value": value}},
        separators=(",", ":"),
    ).encode()
    padder = padding.PKCS7(128).padder()
    padded = padder.update(payload) + padder.finalize()
    iv = os.urandom(16)
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    encrypted = iv + encryptor.update(padded) + encryptor.finalize()
    header = bytearray(HEADER_SIZE)
    header[0], header[2] = 1, 128
    header[3:9] = bytes.fromhex(normalize_mac(mac))
    struct.pack_into("<I", header, 9, magic_number)
    if home_versions is not None:
        struct.pack_into("<8H", header, 13, *home_versions)
    struct.pack_into("<I", header, 29, entity)
    struct.pack_into("<H", header, 41, len(encrypted))
    return bytes(header) + encrypted


@dataclass(frozen=True)
class IcsDevice:
    id: int
    name: str
    device_type: int
    smd_info: dict[str, Any] | None = None


class IcsClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        mac: str,
        email: str,
        password: str,
        local_ip: str = "",
    ) -> None:
        self.session = session
        self.mac = normalize_mac(mac)
        self.email = email
        self._password = password
        self.local_ip = normalize_ip(local_ip)
        self._key: bytes | None = None
        self._home_id: int | str | None = None
        self.devices: list[IcsDevice] = []
        self.last_command_transport: Literal["local_udp", "cloud"] | None = None
        self._command_lock = asyncio.Lock()

    async def _request(self, endpoint: str, *, decode_json: bool = True, **params: Any) -> Any:
        params.update(email=self.email, mac=self.mac, password_hash=self._password)
        try:
            async with self.session.post(
                f"{BASE_URL}/{endpoint}",
                data=params,
                timeout=REQUEST_TIMEOUT,
            ) as response:
                if response.status in (401, 403):
                    raise IcsAuthError("Account credentials rejected")
                if response.status != 200:
                    raise IcsError(f"Cloud returned HTTP {response.status}")
                if not decode_json:
                    await response.read()
                    return None
                result = await response.json(content_type=None)
        except IcsError:
            raise
        except aiohttp.ClientError, TimeoutError, ValueError:
            raise IcsError("Cloud request failed or returned invalid data") from None
        if isinstance(result, dict) and result.get("error"):
            raise IcsError("Cloud returned an error response")
        return result

    async def async_login(self) -> None:
        result = await self._request(
            "account.php",
            action="login",
            device_unique_id="android",
            platform="Android",
        )
        homes = result.get("homes") if isinstance(result, dict) else None
        if not isinstance(homes, list) or not homes:
            raise IcsAuthError("No hub returned for these credentials")
        selected = None
        for home in homes:
            if not isinstance(home, dict):
                continue
            home_mac = home.get("mac") or home.get("mac_address")
            if home_mac and normalize_mac(str(home_mac)) == self.mac:
                selected = home
                break
        if selected is None and len(homes) == 1:
            selected = homes[0]
            home_mac = selected.get("mac") or selected.get("mac_address")
            if home_mac and normalize_mac(str(home_mac)) != self.mac:
                raise IcsAuthError("The requested hub does not belong to this account")
        if selected is None:
            raise IcsError("Could not identify the requested hub in the account")
        try:
            key = bytes.fromhex(selected["aes_key"])
            if len(key) not in (16, 24, 32):
                raise ValueError
            self._home_id = selected["home_id"]
        except (KeyError, TypeError, ValueError) as err:
            raise IcsError("Cloud returned an invalid hub key") from err
        self._key = key

    async def async_get_devices(self) -> list[IcsDevice]:
        result = await self._request("gateway.php", action="sync", home_id=self._home_id)
        if not isinstance(result, list) or self._key is None:
            raise IcsError("Cloud returned an invalid device inventory")
        devices: list[IcsDevice] = []
        try:
            for record in result:
                data = decrypt_json(record["data"], self._key)
                module = data.get("module", {})
                device_type = int(module.get("device", -1))
                # Energy and alarm modules can omit the usual info block but
                # still expose readable function status through entity.php.
                if "info" not in module and device_type not in (P1_DEVICE_TYPE, ALARM_DEVICE_TYPE):
                    continue
                smd_info = module.get("smd_info")
                if not isinstance(smd_info, dict):
                    smd_info = record.get("smd_info")
                devices.append(
                    IcsDevice(
                        int(module["id"]),
                        str(module["name"]),
                        device_type,
                        smd_info if isinstance(smd_info, dict) else None,
                    )
                )
        except (KeyError, TypeError, ValueError) as err:
            raise IcsError("Could not decode the device inventory") from err
        self.devices = devices
        return devices

    async def async_get_statuses(self) -> dict[int, list[object]]:
        """Poll P1 directly; the batched endpoint can return stale power readings."""
        ids = [device.id for device in self.devices if device.device_type != P1_DEVICE_TYPE]
        p1_ids = [device.id for device in self.devices if device.device_type == P1_DEVICE_TYPE]
        statuses = await self._async_get_batched_statuses(ids)
        p1_error: IcsError | None = None
        for entity_id in p1_ids:
            try:
                statuses[entity_id] = await self._async_get_p1_status(entity_id)
            except IcsAuthError:
                raise
            except IcsError as err:
                p1_error = err
                _LOGGER.debug("Could not refresh P1 status: %s", err)
        if not ids and not statuses and p1_error is not None:
            raise p1_error
        return statuses

    async def _async_get_p1_status(self, entity_id: int) -> list[object]:
        result = await self._request("entity.php", action="check", entity_id=str(entity_id))
        # The response is [data version, data, status version, status].
        if (
            self._key is None
            or not isinstance(result, list)
            or len(result) != 4
            or not isinstance(result[3], str)
        ):
            raise IcsError("Cloud returned an invalid P1 status response")
        try:
            module = decrypt_json(result[3], self._key)["module"]
            if not isinstance(module, dict) or int(module.get("id", entity_id)) != entity_id:
                raise ValueError
            functions = module["functions"]
            if not isinstance(functions, list) or not functions:
                raise ValueError
        except (KeyError, TypeError, ValueError) as err:
            raise IcsError("Could not decode P1 status") from err
        return functions

    async def _async_get_batched_statuses(self, ids: list[int]) -> dict[int, list[object]]:
        if not ids:
            return {}
        result = await self._request(
            "entity.php",
            action="get-multiple",
            home_id=self._home_id,
            entity_id=json.dumps(ids, separators=(",", ":")),
        )
        if not isinstance(result, list) or not result or self._key is None:
            raise IcsError("Cloud returned an invalid status response")
        statuses: dict[int, list[object]] = {}
        for record in result:
            if not isinstance(record, dict):
                raise IcsError("Cloud returned an invalid status record")
            if record.get("status") is None:
                continue
            try:
                module = decrypt_json(record["status"], self._key)["module"]
                entity_id = int(module.get("id", record.get("entity_id", record.get("id"))))
                functions = module["functions"]
                if not isinstance(functions, list):
                    raise ValueError
                if entity_id in ids:
                    statuses[entity_id] = functions
            except (KeyError, TypeError, ValueError) as err:
                raise IcsError("Could not decode a device status") from err
        return statuses

    async def async_discover(self) -> None:
        if self.local_ip:
            return
        loop = asyncio.get_running_loop()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.setblocking(False)
                await loop.sock_sendto(sock, DISCOVERY_PACKET, ("255.255.255.255", 2012))
                async with asyncio.timeout(2):
                    while True:
                        packet, address = await loop.sock_recvfrom(sock, 2048)
                        if len(packet) >= 9 and packet[3:9].hex() == self.mac:
                            self.local_ip = address[0]
                            return
        except OSError, TimeoutError:
            return

    async def _async_get_home_versions(self, mac: bytes) -> tuple[int, ...]:
        """Ask the same hub for fresh versions using a read-only LAN query."""
        ip = self.local_ip
        if not ip:
            raise IcsAlarmUnavailable("No local hub address for alarm commands")
        request = bytearray(HEADER_SIZE)
        request[0], request[2] = 1, DEVICE_INFO_TYPE
        request[3:9] = mac
        struct.pack_into("<I", request, 9, secrets.randbits(32))
        loop = asyncio.get_running_loop()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setblocking(False)
                async with asyncio.timeout(3):
                    await loop.sock_sendto(sock, request, (ip, 2012))
                    while True:
                        frame, address = await loop.sock_recvfrom(sock, 2048)
                        if (
                            address[0] != ip
                            or len(frame) <= HEADER_SIZE
                            or frame[2] != DEVICE_INFO_TYPE
                            or frame[3:9] != mac
                            or len(frame) != HEADER_SIZE + struct.unpack_from("<H", frame, 41)[0]
                        ):
                            continue
                        versions = struct.unpack_from("<8H", frame, 13)
                        if any(versions):
                            return versions
        except (OSError, TimeoutError) as err:
            raise IcsAlarmUnavailable("Could not read fresh alarm versions over LAN") from err

    def _check_alarm_module(self, entity_id: int) -> None:
        if not any(d.id == entity_id and d.device_type == ALARM_DEVICE_TYPE for d in self.devices):
            raise IcsAlarmUnavailable("Alarm module is not in the latest inventory")

    async def async_get_alarm_status(self, entity_id: int) -> list[object]:
        """Read only the alarm, leaving the other devices on their normal schedule."""
        self._check_alarm_module(entity_id)
        return (await self._async_get_batched_statuses([entity_id])).get(entity_id, [])

    async def async_send_alarm(self, entity_id: int, *, arm: bool) -> None:
        """Send one versioned Alarm command and require a matching cloud ACK."""
        self._check_alarm_module(entity_id)
        if self._key is None:
            raise IcsAlarmUnavailable("Hub is not authenticated")
        mac = bytes.fromhex(self.mac)
        versions = await self._async_get_home_versions(mac)
        command = build_command(
            self.mac,
            self._key,
            entity_id,
            15,
            38 if arm else 39,
            home_versions=versions,
            magic_number=secrets.randbits(32),
        )

        async def submit() -> object:
            self.last_command_transport = "cloud"
            return await self._request("command.php?action=add", command=command.hex())

        async def check(ticket: int) -> object:
            try:
                return await self._request("command.php?action=hex-check", command_id=str(ticket))
            except IcsAuthError:
                # The command was already queued; an auth error here does not undo it.
                raise IcsAlarmUnconfirmed("Alarm command outcome is unknown") from None

        try:
            await submit_and_confirm(
                submit, check, expected_mac=mac, deadline_seconds=ALARM_COMMAND_DEADLINE
            )
        except IcsAuthError:
            raise
        except TrackingRejected as err:
            raise IcsAlarmRejected(str(err)) from err
        except (IcsError, TrackingError) as err:
            raise IcsAlarmUnconfirmed("Alarm command outcome is unknown") from err

    async def async_send(
        self,
        entity: int,
        function: int,
        value: int,
        tries: int = 1,
        delay: int = 3,
    ) -> None:
        if self._key is None:
            raise IcsError("Hub is not authenticated")
        command = build_command(self.mac, self._key, entity, function, value)
        async with self._command_lock:
            for attempt in range(max(1, tries)):
                sent_locally = False
                if self.local_ip:
                    try:
                        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                            sock.setblocking(False)
                            await asyncio.get_running_loop().sock_sendto(
                                sock,
                                command,
                                (self.local_ip, 2012),
                            )
                        sent_locally = True
                    except OSError:
                        pass
                if sent_locally:
                    self.last_command_transport = "local_udp"
                else:
                    self.last_command_transport = "cloud"
                    await self._request(
                        "command.php",
                        decode_json=False,
                        action="add",
                        device_unique_id="android",
                        command=command.hex(),
                    )
                if attempt < max(1, tries) - 1:
                    await asyncio.sleep(delay)
