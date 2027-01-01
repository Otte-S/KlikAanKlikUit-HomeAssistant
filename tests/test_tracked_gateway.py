"""Exercise the cloud tracking prototype without a network client."""

import asyncio
from unittest.mock import AsyncMock, call

import pytest

from custom_components.klikaanklikuit.tracked_gateway import (
    TrackingProtocolError,
    TrackingRejected,
    TrackingTimedOut,
    submit_and_confirm,
)

MAC = bytes.fromhex("001122334455")
ACK = (b"\x02\x00\xfc" + MAC + bytes(34)).hex()
NACK = "0200fd" + ACK[6:-4] + "0100" + "07"
OTHER_HUB_ACK = "0200fcaabbccddeeff" + ACK[18:]


async def test_tracks_one_submit_and_returns_only_after_matching_ack():
    submit = AsyncMock(return_value=["29"])
    check = AsyncMock(side_effect=[["pending"], ["pending"], ["confirmed", ACK]])

    ticket = await submit_and_confirm(submit, check, expected_mac=MAC, poll_interval=0)

    assert ticket == 29
    submit.assert_awaited_once_with()
    assert check.await_args_list == [call(29), call(29), call(29)]


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (["confirmed", NACK], TrackingRejected),
        (["rejected", NACK], TrackingRejected),
        (["terminated"], TrackingRejected),
        (["timeout"], TrackingTimedOut),
        (["confirmed", OTHER_HUB_ACK], TrackingProtocolError),
        (["confirmed", ACK[:-2]], TrackingProtocolError),
        (["confirmed", "020012" + ACK[6:]], TrackingProtocolError),
        (["some-other-status", ACK], TrackingProtocolError),
        ({"confirmed": ACK}, TrackingProtocolError),
    ],
)
async def test_unverified_or_negative_response_never_retries_submit(reply, error):
    submit = AsyncMock(return_value=[29])
    check = AsyncMock(return_value=reply)

    with pytest.raises(error):
        await submit_and_confirm(submit, check, expected_mac=MAC)

    submit.assert_awaited_once_with()
    check.assert_awaited_once_with(29)


async def test_pending_tracker_stops_at_deadline_without_resubmitting():
    submit = AsyncMock(return_value=[29])
    check = AsyncMock(return_value=["pending"])

    with pytest.raises(TrackingTimedOut, match="outcome is unknown"):
        await submit_and_confirm(submit, check, expected_mac=MAC, deadline_seconds=0.1)

    submit.assert_awaited_once_with()
    check.assert_awaited_once_with(29)


async def test_missing_gateway_identity_prevents_submission():
    submit = AsyncMock()
    check = AsyncMock()

    with pytest.raises(ValueError, match="expected six-byte gateway MAC"):
        await submit_and_confirm(submit, check, expected_mac=b"")

    submit.assert_not_called()
    check.assert_not_called()


async def test_cancelling_confirmation_does_not_resubmit_or_hide_cancellation():
    submit = AsyncMock(return_value=[29])
    checking = asyncio.Event()

    async def check(_ticket):
        checking.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(submit_and_confirm(submit, check, expected_mac=MAC))
    async with asyncio.timeout(1):
        await checking.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    submit.assert_awaited_once_with()
