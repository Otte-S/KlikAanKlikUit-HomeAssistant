"""Rehearse walkout cancellation using synthetic replies, without any live controls."""

import asyncio
import base64
from collections import deque

import pytest

from custom_components.klikaanklikuit.api import build_command, decrypt_json
from custom_components.klikaanklikuit.sensor import ALARM_STATES
from custom_components.klikaanklikuit.tracked_gateway import (
    TrackingError,
    TrackingTimedOut,
    submit_and_confirm,
)
from tools.inspect_gateway_versions import read_versions

MOCK_PHASE_SECONDS = 0.1

# Synthetic 43-byte header, using the type and length offsets from APK 5.1.2.
# Identifiers and versions are fixture values, not a capture from a live hub.
ACK_FRAME = "0100fc00112233445500000000000000000000000000000000000000000000000000000000000000000000"
NACK_FRAME = "0100fd" + ACK_FRAME[6:-4] + "0100" + "07"


class MockGateway:
    """Return scripted status polls and separate command acknowledgements."""

    def __init__(self, states, *, arm_reply=True, disarm_reply=True):
        self.states = deque(states)
        self.replies = {"arm": arm_reply, "disarm": disarm_reply}
        self.trace = []

    async def read_state(self):
        if not self.states:
            # Silence after the last scripted update; the caller must time out.
            await asyncio.Event().wait()
        code = self.states.popleft()
        self.trace.append(("status", code))
        return ALARM_STATES.get(code, "unknown")

    async def request(self, action):
        self.trace.append(("request", action))
        reply = self.replies[action]
        if isinstance(reply, Exception):
            raise reply
        self.trace.append(("ack", reply))
        return reply

    @property
    def requests(self):
        return [action for event, action in self.trace if event == "request"]


class MockTrackedGateway(MockGateway):
    """Simulate a cloud queue and a separate, ticketed gateway response."""

    mac = bytes.fromhex("001122334455")

    def __init__(self, states, *, arm_results=(), disarm_results=(), submit_replies=None):
        super().__init__(states)
        self.results = {"arm": deque(arm_results), "disarm": deque(disarm_results)}
        self.submit_replies = (
            submit_replies if submit_replies is not None else {"arm": ["1"], "disarm": ["2"]}
        )

    async def enqueue(self, action):
        self.trace.append(("request", action))
        reply = self.submit_replies[action]
        self.trace.append(("queued", reply))
        return reply

    async def check(self, ticket, action):
        results = self.results[action]
        if not results:
            await asyncio.Event().wait()
        reply = results.popleft()
        self.trace.append(("check", (ticket, reply)))
        return reply

    async def request(self, action):
        try:
            await submit_and_confirm(
                lambda: self.enqueue(action),
                lambda ticket: self.check(ticket, action),
                expected_mac=self.mac,
                poll_interval=0,
            )
        except TrackingTimedOut as err:
            raise TimeoutError from err
        except TrackingError:
            return False
        return True


class MockVersionedGateway(MockTrackedGateway):
    """Use a fresh synthetic device-info reply for each encoded command."""

    key = bytes(16)  # Test key; not read from a hub or from the environment.
    alarm_id = 0x06000003

    def __init__(self):
        super().__init__(
            [1, 2, 3, 3, 1],
            arm_results=[["pending"], ["confirmed", ACK_FRAME]],
            disarm_results=[["pending"], ["confirmed", ACK_FRAME]],
        )
        self.version_bytes = iter(
            ["01000200030004000500060007000800", "090002000a0004000500060007000800"]
        )
        self.commands = []

    async def enqueue(self, action):
        version_bytes = bytes.fromhex(next(self.version_bytes))
        device_info = (
            b"\x02\x00\x10" + self.mac + bytes(4) + version_bytes + bytes(12) + b"\x01\x00\xab"
        )
        versions = read_versions(device_info, expected_mac=self.mac)
        # The app's Arm/Disarm action is distinct from the alarm state at slot 0.
        self.commands.append(
            build_command(
                self.mac.hex(),
                self.key,
                self.alarm_id,
                15,
                {"arm": 38, "disarm": 39}[action],
                home_versions=tuple(versions.values()),
                magic_number=0x12345678 + len(self.commands),
            )
        )
        return await super().enqueue(action)


class RehearsalFailed(Exception):
    """The mock trial did not confirm the requested sequence."""


async def rehearse_walkout_cancellation(gateway):
    """Drive only the fake gateway; success requires a new disarmed status poll."""

    async def request(action):
        try:
            async with asyncio.timeout(MOCK_PHASE_SECONDS):
                acknowledged = await gateway.request(action)
        except TimeoutError as err:
            raise RehearsalFailed(f"{action} acknowledgement timed out") from err
        if not acknowledged:
            raise RehearsalFailed(f"{action} rejected")

    try:
        async with asyncio.timeout(MOCK_PHASE_SECONDS):
            initial_state = await gateway.read_state()
    except TimeoutError as err:
        raise RehearsalFailed("initial disarmed state not confirmed") from err
    if initial_state != "disarmed":
        raise RehearsalFailed("initial disarmed state not confirmed")
    await request("arm")

    checking_sensors = False
    try:
        async with asyncio.timeout(MOCK_PHASE_SECONDS):
            while (state := await gateway.read_state()) != "walkout_time":
                if state == "arming_sensor_check":
                    checking_sensors = True
                elif state == "disarmed" and checking_sensors:
                    raise RehearsalFailed("already disarmed before walkout")
                elif state in {"armed", "arm_error", "alarm_triggered"}:
                    raise RehearsalFailed(f"walkout not confirmed: {state}")
    except TimeoutError as err:
        raise RehearsalFailed("walkout not confirmed before timeout") from err

    await request("disarm")
    try:
        async with asyncio.timeout(MOCK_PHASE_SECONDS):
            while await gateway.read_state() != "disarmed":
                pass
    except TimeoutError as err:
        raise RehearsalFailed("disarm acknowledged but disarmed state not confirmed") from err


async def test_mock_cancels_only_in_walkout_and_confirms_disarmed_after_ack():
    gateway = MockGateway([1, 1, 2, 3, 3, 1])
    await rehearse_walkout_cancellation(gateway)

    assert gateway.trace == [
        ("status", 1),
        ("request", "arm"),
        ("ack", True),
        ("status", 1),
        ("status", 2),
        ("status", 3),
        ("request", "disarm"),
        ("ack", True),
        ("status", 3),
        ("status", 1),
    ]


@pytest.mark.parametrize("states", [[], [0], [3], [4]])
async def test_mock_does_not_arm_without_a_confirmed_disarmed_baseline(states):
    gateway = MockGateway(states)
    with pytest.raises(RehearsalFailed, match="initial disarmed state not confirmed"):
        await rehearse_walkout_cancellation(gateway)
    assert gateway.requests == []


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ([1, 2, 1], "already disarmed before walkout"),
        ([1, 2, 4], "walkout not confirmed: armed"),
        ([1, 2, 5], "walkout not confirmed: arm_error"),
        ([1, 2], "walkout not confirmed before timeout"),
    ],
)
async def test_mock_does_not_claim_to_cancel_if_walkout_is_not_observed(states, expected):
    gateway = MockGateway(states)
    with pytest.raises(RehearsalFailed, match=expected):
        await rehearse_walkout_cancellation(gateway)
    assert gateway.requests == ["arm"]


@pytest.mark.parametrize("action", ["arm", "disarm"])
@pytest.mark.parametrize(
    ("reply", "expected"), [(False, "rejected"), (TimeoutError(), "acknowledgement timed out")]
)
async def test_mock_reports_request_failures_without_retries(action, reply, expected):
    gateway = MockGateway([1, 2, 3, 1], **{f"{action}_reply": reply})
    with pytest.raises(RehearsalFailed, match=f"{action} {expected}"):
        await rehearse_walkout_cancellation(gateway)
    assert gateway.requests == (["arm"] if action == "arm" else ["arm", "disarm"])


async def test_mock_acknowledgement_without_disarmed_status_is_not_success():
    gateway = MockGateway([1, 2, 3, 3])
    with pytest.raises(
        RehearsalFailed, match="disarm acknowledged but disarmed state not confirmed"
    ):
        await rehearse_walkout_cancellation(gateway)
    assert gateway.requests == ["arm", "disarm"]


async def test_mock_tracks_arm_and_disarm_separately_before_reading_module_state():
    gateway = MockTrackedGateway(
        [1, 2, 3, 3, 1],
        arm_results=[["pending"], ["confirmed", ACK_FRAME]],
        disarm_results=[["pending"], ["confirmed", ACK_FRAME]],
    )
    await rehearse_walkout_cancellation(gateway)

    assert gateway.trace == [
        ("status", 1),
        ("request", "arm"),
        ("queued", ["1"]),
        ("check", (1, ["pending"])),
        ("check", (1, ["confirmed", ACK_FRAME])),
        ("status", 2),
        ("status", 3),
        ("request", "disarm"),
        ("queued", ["2"]),
        ("check", (2, ["pending"])),
        ("check", (2, ["confirmed", ACK_FRAME])),
        ("status", 3),
        ("status", 1),
    ]


@pytest.mark.parametrize(
    ("results", "failure"),
    [
        ([], "acknowledgement timed out"),
        ([["pending"]], "acknowledgement timed out"),
        ([["timeout"]], "acknowledgement timed out"),
        ([["confirmed"]], "rejected"),
        ([["confirmed", "not hex"]], "rejected"),
        ([["confirmed", ACK_FRAME[:-2]]], "rejected"),
        ([["confirmed", ACK_FRAME + "00"]], "rejected"),
        ([["confirmed", NACK_FRAME]], "rejected"),
        ([["confirmed", "0100fe" + ACK_FRAME[6:]]], "rejected"),
        ([["rejected", NACK_FRAME]], "rejected"),
        ([["terminated"]], "rejected"),
    ],
)
async def test_mock_cloud_queue_does_not_count_as_gateway_acknowledgement(results, failure):
    gateway = MockTrackedGateway([1, 2, 3], arm_results=results)
    with pytest.raises(RehearsalFailed, match=f"arm {failure}"):
        await rehearse_walkout_cancellation(gateway)
    assert gateway.requests == ["arm"]
    assert list(gateway.states) == [2, 3]


async def test_offline_versioned_alarm_requests_match_app_header_and_payload():
    gateway = MockVersionedGateway()
    await rehearse_walkout_cancellation(gateway)

    assert gateway.requests == ["arm", "disarm"]
    expected = [
        ("78563412", "01000200030004000500060007000800", 38),
        ("79563412", "090002000a0004000500060007000800", 39),
    ]
    for packet, (magic, versions, value) in zip(gateway.commands, expected, strict=True):
        assert packet[:41].hex() == (
            "010080001122334455" + magic + versions + "030000060000000000000000"
        )
        assert int.from_bytes(packet[41:43], "little") == len(packet[43:])
        assert decrypt_json(base64.b64encode(packet[43:]).decode(), gateway.key) == {
            "module": {"id": gateway.alarm_id, "function": 15, "value": value}
        }


@pytest.mark.parametrize("reply", [None, [], [True], [""], ["confirmed"], [0], [2**63]])
async def test_mock_cloud_submit_requires_a_tracking_id(reply):
    gateway = MockTrackedGateway([1], submit_replies={"arm": reply})
    with pytest.raises(RehearsalFailed, match="arm rejected"):
        await rehearse_walkout_cancellation(gateway)
    assert gateway.trace == [("status", 1), ("request", "arm"), ("queued", reply)]
