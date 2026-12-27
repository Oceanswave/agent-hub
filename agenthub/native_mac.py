"""Optional Mac review UI. No caller-selected executable, permission flags or automatic clicks."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import stat
import sys
from pathlib import Path
from urllib.parse import quote

from .native import prompt
from .native_ipc import TICKET
from .native_policy import principal

APP_LINKS = {
    "Claude Desktop": ("com.anthropic.claudefordesktop", "claude://claude.ai/new?q="),
    "Grok Bot": ("com.anysphere.sand", "grokbot://app/v1/prompt?text="),
}
COMMANDS = {"Codex": "codex", "Claude Code": "claude", "Antigravity": "agy"}

# Only static code is evaluated. The dialog values and the fixed invocation are
# read as JSON from stdin. Native apps remain responsible for their own prompts.
DIALOG = """
ObjC.import('Foundation')
function run() {
  const raw = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile
  const query = JSON.parse(ObjC.unwrap($.NSString.alloc.initWithDataEncoding(raw, $.NSUTF8StringEncoding)))
  const app = Application.currentApplication()
  app.includeStandardAdditions = true
  try {
    const a = app.displayDialog(query.message, {
      withTitle: 'Agent Hub · Private request',
      buttons: ['Cancel','Review in app'], defaultButton: 'Cancel', cancelButton:'Cancel',
      givingUpAfter: 40
    })
    if (a.gaveUp || a.buttonReturned !== 'Review in app') return 'cancel'
    return 'review'
  } catch (e) {return 'cancel'}
}
"""
TERMINAL = """
ObjC.import('Foundation')
function run() {
  const raw = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile
  const cmd = JSON.parse(ObjC.unwrap($.NSString.alloc.initWithDataEncoding(raw, $.NSUTF8StringEncoding)))
  const app = Application('com.apple.Terminal')
  app.doScript(cmd)
  app.activate()
  return 'opened'
}
"""


async def run(args, value=None):
    process = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(48):
            out, _ = await process.communicate(json.dumps(value).encode())
        if process.returncode:
            raise RuntimeError("Interactive review could not open")
        return out.decode().strip()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


def executable(owner):
    # Intentionally no PATH search in an agent's execution environment.
    name = COMMANDS[owner]
    for directory in (
        Path.home() / ".local/bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ):
        try:
            binary = (directory / name).resolve(strict=True)
            if not binary.is_file() or not os.access(binary, os.X_OK):
                continue
            for p in (binary, *binary.parents):
                st = p.stat()
                if st.st_uid not in (os.getuid(), 0) or st.st_mode & stat.S_IWOTH:
                    raise ValueError("Unsafe CLI installation")
            return binary
        except FileNotFoundError:
            continue
    raise ValueError("No interactive CLI installation found")


def launch_args(owner, ticket, describe=False):
    if not TICKET.fullmatch(ticket):
        raise ValueError("Invalid private ticket")
    message = prompt(ticket, describe)
    if owner in APP_LINKS:
        bundle, prefix = APP_LINKS[owner]
        return ["/usr/bin/open", "-b", bundle, prefix + quote(message, safe="")], None
    if owner not in COMMANDS:
        raise ValueError("Unsupported owner")
    # No connector names, private arguments, paths from configuration, system
    # instructions or caller-provided strings can become a command.
    cli = [str(executable(owner))]
    if owner == "Antigravity":
        cli.append("--prompt-interactive")
    cli.append(message)
    return ["/usr/bin/osascript", "-l", "JavaScript", "-e", TERMINAL], (
        " cd -- " + shlex.quote(str(Path.home())) + " && " + shlex.join(cli)
    )


async def present(target, ticket):
    if sys.platform != "darwin":
        raise RuntimeError("Mac interactive review only")
    owner = principal(target.owner)
    args, command = launch_args(owner, ticket, target.describe)
    task = (
        "Describe this connector only" if target.describe else "Check this exact method"
    )
    mode = (
        "Open a private draft. Check the selected chat and send it yourself."
        if owner in APP_LINKS
        else "Start one interactive CLI session in Terminal with normal permissions. It may use your model quota."
    )
    message = (
        f"{target.sender} requests review in {owner}.\n\n{task}\n{target.connector}  {target.method}\n\n"
        f"{mode}\n\nThe owner's model can see the request after pickup. A reply goes back to {target.sender}. "
        "This opens review only. The owner's usual approvals still apply."
    )
    answer = await run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", DIALOG], {"message": message}
    )
    if answer != "review":
        return False
    out = await run(args, command)
    if command and out != "opened":
        raise RuntimeError("Terminal did not accept the review")
    if owner in APP_LINKS:
        return "Draft requested. Check the intended owner chat and send the draft to begin. No automatic send."
    return "Interactive owner requested in Terminal. Check for native sign-in and permission prompts."
