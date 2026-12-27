"""Opt-in Mac delivery of one fixed pickup request under the usual app approvals."""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
import sys
import tempfile
from pathlib import Path

from .native import DeliveryBlocked
from .native_ipc import TICKET
from .native_mac import APP_LINKS, COMMANDS, DIALOG, launch_args, run
from .storage import ensure_private, exclusive, private_json

CONFIRM = DIALOG.replace("Review in app", "Deliver request")
UNCERTAIN = "Delivery is uncertain. Keep checking this same ticket for acknowledgment. Never send a duplicate."
REASONS = {
    "not_running": "The signed desktop owner must already be open. No app was started.",
    "previous_session": "This owner is still running a previous session. Leave current work in place until its normal restart.",
    "unverified_app": "Cannot verify the expected signed desktop owner.",
    "access_unavailable": "The requesting process lacks existing macOS Accessibility access. No settings were changed.",
    "no_composer": "No idle, unambiguous owner chat was available.",
    "occupied": "An existing draft is in the way. It was left untouched.",
    "busy": "The owner appears busy or its controls do not match. No send was attempted.",
    "review_pending": "Another review or handoff is visible. It was left untouched. No send was attempted.",
    "wrong_chat": "Select the private primary Bot in Grok Bot before requesting delivery. No message was opened.",
    "changed": "The destination changed before delivery. No send was attempted. Ignore any stale pickup text.",
    "open_failed": "The owner did not open the expected conversation. No send was attempted.",
    "not_matched": "Delivery stopped because the exact pickup text, focused field or Send control could not be verified. Ignore any stale pickup text.",
}


def compile_sender(state):
    """Use Apple's local toolchain once per source version, never fetch a compiler."""
    if sys.platform != "darwin":
        raise DeliveryBlocked("Mac interactive delivery is unavailable on this system.")
    import subprocess

    ensure_private(state)
    source = Path(__file__).with_suffix(".swift")
    folder = state / "mac-delivery"
    ensure_private(folder)
    stamp = hashlib.sha256(source.read_bytes()).hexdigest()[:24]
    target = folder / f"sender-{stamp}"
    with exclusive(folder / "build.lock"):
        if not target.exists():
            if target.is_symlink():
                raise DeliveryBlocked("Unsafe Mac sender location.")
            env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(Path.home())}
            with tempfile.TemporaryDirectory(dir=folder) as scratch:
                program = Path(scratch) / "sender"
                try:
                    compiler = (
                        subprocess.check_output(
                            ["/usr/bin/xcrun", "--find", "swiftc"],
                            env=env,
                            stderr=subprocess.DEVNULL,
                            timeout=10,
                        )
                        .decode()
                        .strip()
                    )
                    if not Path(compiler).is_absolute():
                        raise ValueError("Expected local Swift compiler")
                    sdk = (
                        subprocess.check_output(
                            ["/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-path"],
                            env=env,
                            stderr=subprocess.DEVNULL,
                            timeout=20,
                        )
                        .decode()
                        .strip()
                    )
                    if not Path(sdk).is_absolute():
                        raise ValueError("Expected local SDK")
                    subprocess.run(
                        [
                            compiler,
                            "-sdk",
                            sdk,
                            "-module-cache-path",
                            str(folder / "modules"),
                            str(source),
                            "-o",
                            str(program),
                        ],
                        cwd=scratch,
                        env=env,
                        check=True,
                        timeout=225,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except (OSError, ValueError, subprocess.SubprocessError):
                    raise DeliveryBlocked(
                        "The Mac delivery helper could not be built with the installed Apple developer tools."
                    ) from None
                os.chmod(program, 0o700)
                os.replace(program, target)
        info = target.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or info.st_mode & 0o777 != 0o700
        ):
            raise DeliveryBlocked("The Mac sender is not a private executable.")
    return target


def setup(owner, state):
    after = 0
    if owner == "Claude Desktop":
        after = private_json(state / "desktop-restart-after.json", 0)
        if type(after) not in (int, float) or not 0 <= after < 2**53:
            raise DeliveryBlocked("Invalid desktop restart guard.")
    return {"owner": owner, "after": after, "check": True}


async def dispatch(target, ticket, state, revalidate):
    """Deliver once. The Mac confirmation is for dispatch, never for a native action."""
    if sys.platform != "darwin" or not TICKET.fullmatch(ticket):
        raise DeliveryBlocked("Mac interactive delivery is unavailable.")
    # Only one dialog or desktop transition at a time across all local clients.
    # A queued affirmative response must never carry over to a second request.
    ensure_private(state)
    with exclusive(state / "mac-delivery.lock", wait=False) as acquired:
        if not acquired:
            raise DeliveryBlocked(
                "Another delivery is being reviewed. No new request was opened."
            )
        return await _dispatch(target, ticket, state, revalidate)


async def _dispatch(target, ticket, state, revalidate):
    owner = target.owner
    desktop = owner in APP_LINKS
    if desktop:
        executable = await asyncio.to_thread(compile_sender, state)
        payload = setup(owner, state)
        checked = await run([str(executable)], payload)
        if checked != "ready":
            raise DeliveryBlocked(
                REASONS.get(checked, "Cannot establish a safe desktop destination.")
            )
        destination = (
            "your primary Grok Bot"
            if owner == "Grok Bot"
            else "a new Claude Desktop chat"
        )
        detail = (
            f"Send one fixed pickup message to {destination}. Continue only if this is the intended private destination and no approval is pending there. "
            "Leave it in front. The helper can only press Send on the exact pickup. It cannot approve a tool."
        )
    elif owner in COMMANDS:
        args, command = launch_args(owner, ticket, target.describe)
        detail = f"Start one interactive {owner} session in Terminal with the pickup request and its normal permissions."
    else:
        raise DeliveryBlocked(
            "No supported direct launcher. A waiting owner can receive a call locally."
        )
    operation = (
        "Method metadata only. No native invocation."
        if target.describe
        else f"Method {target.method}"
    )
    message = (
        f"{target.sender} asks {owner} to review a request.\n\n{target.connector}\n{operation}\n\n"
        f"{detail}\n\nThe owner and its model may see the request and use model quota. A minimal reply goes back to {target.sender}. "
        "Delivery does not authorize the operation. All normal approvals still apply."
    )
    decision = await run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", CONFIRM], {"message": message}
    )
    if decision != "review":
        return False
    await revalidate()
    try:
        if not desktop:
            if await run(args, command) != "opened":
                return UNCERTAIN
            return "Interactive owner requested in Terminal. Awaiting pickup under its usual permissions."
        result = await run(
            [str(executable)],
            dict(payload, check=False, ticket=ticket, describe=target.describe),
        )
    except (TimeoutError, OSError, RuntimeError):
        # The owner may still be receiving it. Retain the single response channel.
        return UNCERTAIN
    if result == "uncertain":
        return UNCERTAIN
    if result != "composer_cleared":
        raise DeliveryBlocked(
            REASONS.get(
                result, "Could not verify desktop delivery. Do not retry automatically."
            )
        )
    return "The message field cleared. Awaiting acknowledgment from the owner. Do not send another copy."
