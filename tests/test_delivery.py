"""The on-demand launcher can only request pickup after explicit local confirmation."""

import subprocess
import sys
from pathlib import Path

import pytest

from agenthub import native_delivery as delivery
from agenthub.cli import parser, registration
from agenthub.native import DeliveryBlocked
from agenthub.native_ipc import token
from agenthub.native_policy import Target
from agenthub.storage import write_json


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple frameworks required")
def test_compiled_desktop_rules_without_opening_apps(tmp_path):
    """Run the shipping Swift policy with inert inputs. Never call the UI entry point."""
    source = Path(delivery.__file__).with_suffix(".swift").read_text()
    library, boundary, _ = source.partition(
        "\ndo {\n    let data = FileHandle.standardInput"
    )
    assert boundary and "func deliver(" in library
    checks = r"""
    var view = Chat()
    view.identify("AXButton", "Personal, Main Bot")
    view.identify("AXHeading", "Unrelated project")
    precondition(!view.selected)
    view.identify("AXHeading", "Personal")
    precondition(view.selected && !view.review)
    view.identify("AXButton", "Allow once")
    precondition(view.review)
    view.identify("AXButton", "Second, Main Bot")
    precondition(!view.selected)
    precondition(App("random") == nil)
    precondition(!sendNames.contains("approve") && !sendNames.contains("allow"))
    let ticket = String(repeating:"a", count:48)
    for bad in [ticket+"a", ticket+" ", String(repeating:"g",count:48), ""] {
        precondition(Request(owner:"Grok Bot",check:false,after:0,ticket:bad,describe:true).message() == nil)
    }
    for describe in [false,true] {
        let text = Request(owner:"Grok Bot",check:false,after:0,ticket:ticket,describe:describe).message()!
        precondition(text.count <= 1000 && text.contains(ticket))
        precondition(text.contains("Metadata only") == describe)
        precondition(text.contains("approval") && text.contains("decline"))
    }
    print("checked")
    """
    script = tmp_path / "main.swift"
    script.write_text(library + checks)
    result = subprocess.run(
        [
            "/usr/bin/xcrun",
            "swift",
            "-module-cache-path",
            str(tmp_path / "modules"),
            str(script),
        ],
        check=True,
        timeout=240,
        capture_output=True,
    )
    assert result.stdout.strip() == b"checked"


@pytest.mark.parametrize("fmt", ["json", "toml", "opencode", "vscode"])
def test_direct_registration_is_explicit_and_separate(fmt):
    command = ["connect", "--client", "Claude Desktop", "--format", fmt]
    assert "--mac-direct" not in str(registration(parser().parse_args(command)))
    entry = registration(parser().parse_args(command + ["--mac-direct"]))
    assert str(entry).count("--mac-direct") == 1
    assert "--mac-review" not in str(entry)
    with pytest.raises(SystemExit):
        parser().parse_args(command + ["--mac-review", "--mac-direct"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "owner", ["Claude Desktop", "Grok Bot", "Claude Code", "Antigravity", "Codex"]
)
@pytest.mark.parametrize("choice", ["decline", "approve", "changed"])
async def test_single_reviewed_delivery(monkeypatch, tmp_path, owner, choice):
    calls = []
    ticket = token()
    target = Target("Test", owner, "connector:example", "read")

    def launch(name, key, describe):
        assert (name, key, describe) == (owner, ticket, False)
        return (["terminal"], "opaque")

    async def run(argv, data):
        if isinstance(data, dict) and "message" in data:
            assert ticket not in str(data)
            assert owner in data["message"] and "read" in data["message"]
            assert "Deliver request" in argv[-1]
            calls.append("review")
            return "review" if choice != "decline" else "cancel"
        if argv == ["terminal"]:
            assert data == "opaque"
            calls.append("terminal")
            return "opened"
        assert argv == ["/sender"]
        if data["check"]:
            assert ticket not in str(data)
            calls.append("check")
            return "ready"
        assert set(data) == {"owner", "ticket", "describe", "check", "after"}
        assert data["ticket"] == ticket and data["owner"] == owner
        calls.append("send")
        return "composer_cleared"

    async def validate():
        calls.append("validate")
        if choice == "changed":
            raise ValueError("Source changed")

    monkeypatch.setattr(delivery.sys, "platform", "darwin")
    monkeypatch.setattr(delivery, "launch_args", launch)
    monkeypatch.setattr(delivery, "compile_sender", lambda _: Path("/sender"))
    monkeypatch.setattr(delivery, "run", run)
    desktop = owner in delivery.APP_LINKS
    if choice == "changed":
        with pytest.raises(ValueError, match="Source changed"):
            await delivery.dispatch(target, ticket, tmp_path, validate)
    else:
        status = await delivery.dispatch(target, ticket, tmp_path, validate)
        assert bool(status) is (choice == "approve")
    events = (["check"] if desktop else []) + ["review"]
    if choice != "decline":
        events.append("validate")
    if choice == "approve":
        events.append("send" if desktop else "terminal")
    assert events == calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state",
    [
        "occupied",
        "not_running",
        "previous_session",
        "unverified_app",
        "access_unavailable",
        "no_composer",
        "busy",
        "wrong_chat",
        "review_pending",
        "unknown text",
    ],
)
async def test_preflight_errors_are_private_and_never_dispatch(
    monkeypatch, tmp_path, state
):
    calls = []

    async def run(argv, data):
        calls.append(data)
        return state

    async def forbidden():
        pytest.fail("Unexpected execution")

    monkeypatch.setattr(delivery.sys, "platform", "darwin")
    monkeypatch.setattr(delivery, "compile_sender", lambda _: Path("/sender"))
    monkeypatch.setattr(delivery, "run", run)
    write_json(tmp_path / "desktop-restart-after.json", 999)
    with pytest.raises(DeliveryBlocked) as err:
        await delivery.dispatch(
            Target("Codex", "Claude Desktop", "connector:fixture", "read"),
            token(),
            tmp_path,
            forbidden,
        )
    assert calls == [{"owner": "Claude Desktop", "check": True, "after": 999}]
    assert "unknown text" not in str(err.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [
        "not_matched",
        "uncertain",
        "changed",
        "open_failed",
        "other",
        "timeout",
        "composer_cleared",
    ],
)
async def test_no_second_attempt_after_uncertain_send(monkeypatch, tmp_path, outcome):
    calls = []

    async def run(argv, data):
        if isinstance(data, dict) and "message" in data:
            return "review"
        if data.get("check"):
            return "ready"
        calls.append(True)
        assert data["describe"]
        if outcome == "timeout":
            raise TimeoutError()
        return outcome

    async def validate():
        pass

    monkeypatch.setattr(delivery.sys, "platform", "darwin")
    monkeypatch.setattr(delivery, "compile_sender", lambda _: Path("/sender"))
    monkeypatch.setattr(delivery, "run", run)
    target = Target("Codex", "Grok Bot", "connector:sample", "", True)
    if outcome == "composer_cleared":
        receipt = await delivery.dispatch(target, token(), tmp_path, validate)
        assert "Awaiting acknowledgment" in receipt and "submitted" not in receipt
    elif outcome in {"uncertain", "timeout"}:
        assert "uncertain" in await delivery.dispatch(
            target, token(), tmp_path, validate
        )
    else:
        with pytest.raises(DeliveryBlocked):
            await delivery.dispatch(target, token(), tmp_path, validate)
    assert calls == [True]


def test_helper_cannot_receive_generic_text_or_press_an_approval_control():
    code = Path(delivery.__file__).with_suffix(".swift").read_text()
    assert code.count("AXUIElementPerformAction(") == 1
    assert "kAXPressAction" in code and "hasSendLabel(button)" in code
    assert "input,message,app" in code and "hasValue(initial" in code
    assert (
        "AXIsProcessTrusted()" in code and "AXIsProcessTrustedWithOptions" not in code
    )
    assert "SecCodeCheckValidity" in code
    assert "submitted" not in code and "composer_cleared" in code
    assert "view.review" in code and "view.selected" in code
    for raw in (
        "NSPasteboard",
        "CGEvent(",
        "AXUIElementSetAttributeValue",
        "kAXConfirmAction",
        "let message: String",
        "let arguments:",
    ):
        assert raw not in code


@pytest.mark.asyncio
async def test_one_mac_review_at_a_time(monkeypatch, tmp_path):
    from agenthub.storage import exclusive

    monkeypatch.setattr(delivery.sys, "platform", "darwin")
    tmp_path.chmod(0o700)
    target = Target("Claude Code", "Codex", "connector:sample", "read")

    async def forbidden():
        pytest.fail("A busy delivery was attempted")

    with exclusive(tmp_path / "mac-delivery.lock"):
        with pytest.raises(DeliveryBlocked, match="Another delivery"):
            await delivery.dispatch(target, token(), tmp_path, forbidden)


def test_sender_cache_rejects_writable_or_linked_files(tmp_path, monkeypatch):
    import hashlib

    monkeypatch.setattr(delivery.sys, "platform", "darwin")
    tmp_path.chmod(0o700)
    folder = tmp_path / "mac-delivery"
    folder.mkdir(mode=0o700)
    src = Path(delivery.__file__).with_suffix(".swift")
    path = folder / ("sender-" + hashlib.sha256(src.read_bytes()).hexdigest()[:24])
    path.write_text("test")
    path.chmod(0o755)
    with pytest.raises(DeliveryBlocked):
        delivery.compile_sender(tmp_path)
    path.unlink()
    path.symlink_to(src)
    with pytest.raises(DeliveryBlocked):
        delivery.compile_sender(tmp_path)
