"""
claude/service.py — Shared Claude Code subprocess service.

Three variants:
  run_blocking(prompt, cwd=None, timeout, tools="") → ClaudeResult
  stream(prompt, cwd)               → Generator[str, None, None]
  get_or_spawn / send_to_session    → stream-json interactive session (Phase 2C)

Constraints (from planning/catalyst/claude-code-ingest-architecture.md):
  - Do NOT pass --model — silently hangs in non-interactive mode.
  - Prompts via stdin only — never as CLI arguments (ARG_MAX risk on large prompts).
  - --dangerously-skip-permissions is correct for server-side automation.
  - stream-json turns must have hard timeouts; stalled subprocesses are dropped.

Lockdown (Service Trust ST-2, CTO 2026-10-27):
  - No tools unless the caller names them. `tools=""` (the default) disables every
    built-in tool; a caller that needs tools passes them by name ("Read,Grep,Glob").
    MCP servers and hooks are always off.
  - Each run gets an empty scratch directory as its working directory, removed
    afterwards, so no CLAUDE.md or code checkout is read by accident. A caller
    passes `cwd` only when the run must read that directory (Atrium's canon).
  - Sessions are not saved to disk (`--no-session-persistence`) where the
    installed CLI supports it.

Interactive session notes (stream-json mode):
  - One persistent subprocess per session key, kept in _session_registry (LinkedIn, Catalyst).
  - stream_turn(): one process per Atrium Dialogue turn, resuming a saved session (ST-3 Part B).
  - Process runs: claude -p --dangerously-skip-permissions --verbose
      --input-format stream-json --output-format stream-json --include-partial-messages
  - Each turn: write one JSONL user message to stdin, read JSON events from stdout
    until a "result" event signals turn complete.
  - No PTY, no ANSI stripping, no TUI chrome parsing.
  - Safe for local dev (single-process Uvicorn). Not safe for multi-worker production.
"""

from __future__ import annotations

import json
import logging
import os
import select
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from cloud_agents.subprocess import require_person, run_as_argv

logger = logging.getLogger(__name__)

DEFAULT_SESSION_TURN_TIMEOUT = int(os.getenv("CLAUDE_SESSION_TURN_TIMEOUT", "300"))


@dataclass
class ClaudeResult:
    output: str | None
    failure: Literal["auth_failure", "timeout", "error", "empty"] | None = None
    usage: dict | None = None
    elapsed_ms: int | None = None


def _claude_bin() -> str:
    return shutil.which("claude") or os.getenv("CLAUDE_CODE_PATH", "claude")


def _strip_api_key(env: dict) -> dict:
    """Remove API key vars so Claude Code uses the subscription account."""
    env = env.copy()
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("ANTHROPIC_API_KEY_HELPER", None)
    return env


# ---------------------------------------------------------------------------
# Lockdown helpers (ST-2)
# ---------------------------------------------------------------------------

NO_TOOLS = ""
READ_ONLY_TOOLS = "Read,Grep,Glob"
# The Course interview, with staging on (D2): may also change files in its own working folder. Never Bash.
STAGING_TOOLS = "Read,Edit,Write,Grep,Glob"


@lru_cache(maxsize=None)
def _cli_supports(flag: str) -> bool:
    """True when the installed claude CLI lists `flag` in its --help output."""
    try:
        out = subprocess.run(
            [_claude_bin(), "--help"], capture_output=True, text=True, timeout=15,
        )
    except Exception as exc:
        logger.warning("[claude] could not read CLI help to check %s: %s", flag, exc)
        return False
    return flag in (out.stdout or "")


def _lockdown_args(tools: str, allow_slash_commands: bool = False, persist_session: bool = False) -> list[str]:
    """
    CLI args restricting a run to the named tools, with no MCP, hooks or saved session.

    persist_session: keep the CLI's session file so the next turn can --resume it. Only
    for Atrium Dialogue turns, which run as the person's own Linux user, so the file
    lands in their own home (ST-3 Part B); every other run stays unsaved (ST-2).
    """
    args = ["--tools", tools]
    if not allow_slash_commands:
        args.append("--disable-slash-commands")
    args.extend([
        "--strict-mcp-config", "--mcp-config", "{\"mcpServers\":{}}",
        "--settings", "{\"disableAllHooks\":true}",
    ])
    if not persist_session and _cli_supports("--no-session-persistence"):
        args.append("--no-session-persistence")
    return args


def _make_scratch_dir(run_as_user: str | None) -> str:
    """Create an empty working directory for one run, owned by the user who runs it."""
    root = os.getenv("CLAUDE_SCRATCH_ROOT") or None
    path = tempfile.mkdtemp(prefix="claude-run-", dir=root)
    if run_as_user:
        # Workers run unprivileged and cannot chown to the runtime user; the run needs
        # only to enter an empty folder, so make it traversable. Under root, hand it over.
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            shutil.chown(path, user=run_as_user)
        else:
            os.chmod(path, 0o755)
    return path


def _remove_scratch_dir(path: str | None) -> None:
    if path:
        shutil.rmtree(path, ignore_errors=True)


@contextmanager
def _working_dir(cwd: str | None, run_as_user: str | None) -> Iterator[str]:
    """Yield `cwd` when given; otherwise a fresh scratch directory removed on exit."""
    if cwd:
        yield cwd
        return
    path = _make_scratch_dir(run_as_user)
    try:
        yield path
    finally:
        _remove_scratch_dir(path)


# ---------------------------------------------------------------------------
# run_blocking / stream — one-shot -p variants
# ---------------------------------------------------------------------------


def auth_status(run_as_user: str, home_dir: str | None = None, timeout: int = 20) -> dict | None:
    """
    Ask the CLI whether the runtime user is signed in, without a model call.

    Returns the parsed `claude auth status --json` (loggedIn, authMethod, …) or None
    when the CLI could not be run or its output was not JSON. Callers keep only the
    non-identifying fields they need; the email and org are never stored.
    """
    cmd = run_as_argv(run_as_user, [_claude_bin(), "auth", "status", "--json"])
    env = _strip_api_key(os.environ.copy())
    env["HOME"] = home_dir or f"/home/{run_as_user}"
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("[claude] auth status failed to run for %s: %s", run_as_user, exc)
        return None
    try:
        data = json.loads(result.stdout or "")
    except ValueError:
        logger.warning(
            "[claude] auth status for %s exit=%s gave no JSON: %r",
            run_as_user, result.returncode, (result.stderr or result.stdout or "")[:300],
        )
        return None
    return data if isinstance(data, dict) else None


def login_argv(run_as_user: str) -> list[str]:
    """The `claude auth login` command line for a runtime user (run by tenant_runtime's login task)."""
    return run_as_argv(run_as_user, [_claude_bin(), "auth", "login"])


def logout(run_as_user: str, home_dir: str | None = None, timeout: int = 30) -> bool:
    """Sign the runtime user out of the CLI, removing its saved login. True on success."""
    cmd = run_as_argv(run_as_user, [_claude_bin(), "auth", "logout"])
    env = _strip_api_key(os.environ.copy())
    env["HOME"] = home_dir or f"/home/{run_as_user}"
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("[claude] auth logout failed to run for %s: %s", run_as_user, exc)
        return False
    if result.returncode != 0:
        logger.warning(
            "[claude] auth logout for %s exit=%s: %r",
            run_as_user, result.returncode, (result.stderr or result.stdout or "")[:300],
        )
    return result.returncode == 0


def run_blocking(
    prompt: str,
    cwd: str | None = None,
    timeout: int = 90,
    run_as_user: str | None = None,
    log_context: dict | None = None,
    tools: str = NO_TOOLS,
    home_dir: str | None = None,
) -> ClaudeResult:
    """
    Run claude -p with a prompt via stdin. Returns a ClaudeResult.
    When run_as_user is set, the subprocess runs as that Linux user (sudo, see run_as_argv)
    with HOME set explicitly so ~/.claude/ credentials resolve correctly.
    tools: "" (default) disables all tools; name them to allow some.
    cwd: omit for an empty scratch directory (the default and the safe choice).
    Raises PersonRuntimeRequired without run_as_user (ST-3 Part C); otherwise
    raises nothing — logs warnings on any error.
    """
    require_person(run_as_user, "claude.run_blocking")
    bin_path = _claude_bin()
    logger.info(
        "[claude] run_blocking: cwd=%s tools=%r timeout=%ds run_as_user=%s",
        cwd or "(scratch)", tools, timeout, run_as_user,
    )

    env = _strip_api_key(os.environ.copy())
    if run_as_user:
        cmd = run_as_argv(run_as_user, [
            bin_path, "-p", "--dangerously-skip-permissions", "--output-format", "json",
        ])
        env["HOME"] = home_dir or f"/home/{run_as_user}"
    else:
        cmd = [bin_path, "-p", "--dangerously-skip-permissions", "--output-format", "json"]

    cmd.extend(_lockdown_args(tools))

    try:
        with _working_dir(cwd, run_as_user) as run_cwd:
            result = subprocess.run(
                cmd,
                input=prompt,
                cwd=run_cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            stdout = (result.stdout or "").strip()
            if "Not logged in" in stdout or "Please run /login" in stdout:
                logger.warning(
                    "[claude] run_blocking auth failure exit=%s stdout=%r stderr=%r",
                    result.returncode,
                    stdout[:500],
                    stderr[:500],
                )
                return ClaudeResult(output=None, failure="auth_failure")
            logger.warning(
                "[claude] run_blocking non-zero exit %s: stdout=%r stderr=%r",
                result.returncode,
                stdout[:500],
                stderr[:500],
            )
            return ClaudeResult(output=None, failure="error")
        output = result.stdout.strip()
        if not output:
            logger.warning("[claude] run_blocking: empty stdout")
            return ClaudeResult(output=None, failure="empty")
        usage = None
        elapsed_ms = None
        try:
            payload = json.loads(output)
        except json.JSONDecodeError:
            parsed_output = output
        else:
            if isinstance(payload, dict):
                parsed_output = str(payload.get("result") or "").strip()
                usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else None
                elapsed_ms = payload.get("duration_ms") or payload.get("duration_api_ms")
            else:
                parsed_output = output
        if usage or elapsed_ms:
            logger.info(
                "[claude] run_blocking usage context=%s input_tokens=%s output_tokens=%s elapsed_ms=%s",
                log_context or {},
                (usage or {}).get("input_tokens"),
                (usage or {}).get("output_tokens"),
                elapsed_ms,
            )
        if not parsed_output:
            logger.warning("[claude] run_blocking: empty parsed result context=%s", log_context or {})
            return ClaudeResult(output=None, failure="empty", usage=usage, elapsed_ms=elapsed_ms)
        return ClaudeResult(output=parsed_output, failure=None, usage=usage, elapsed_ms=elapsed_ms)
    except subprocess.TimeoutExpired:
        logger.warning("[claude] run_blocking: timed out after %ds", timeout)
        return ClaudeResult(output=None, failure="timeout")
    except Exception as exc:
        logger.warning("[claude] run_blocking: %s", exc)
        return ClaudeResult(output=None, failure="error")


def stream(prompt: str, cwd: str | None = None, tools: str = NO_TOOLS) -> Generator[str, None, None]:
    """
    Stream claude -p output line-by-line via Popen stdout pipe.
    Caller is responsible for lifecycle management (no hard timeout here).
    Cleans up the process on error via try/finally.
    """
    require_person(None, "claude.stream")
    bin_path = _claude_bin()
    logger.info("[claude] stream: cwd=%s tools=%r", cwd or "(scratch)", tools)
    scratch = None if cwd else _make_scratch_dir(None)
    proc = subprocess.Popen(
        [bin_path, "-p", "--dangerously-skip-permissions", *_lockdown_args(tools)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd or scratch,
        text=True,
        env=_strip_api_key(os.environ.copy()),
    )
    try:
        proc.stdin.write(prompt)
        proc.stdin.close()
        for line in proc.stdout:
            yield line
        proc.wait()
        if proc.returncode != 0:
            err = proc.stderr.read(200) if proc.stderr else ""
            logger.warning("[claude] stream: non-zero exit %s: %s", proc.returncode, err)
    except Exception:
        proc.kill()
        proc.wait()
        raise
    finally:
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
        _remove_scratch_dir(scratch)


# ---------------------------------------------------------------------------
# Interactive session — stream-json subprocess (Phase 2C)
# ---------------------------------------------------------------------------

# Session UUID → subprocess.Popen handle.
_session_registry: dict[str, subprocess.Popen] = {}
# Session UUID → the scratch directory created for it (removed when the session ends).
_session_scratch: dict[str, str] = {}
# Per-session lock — prevents two concurrent requests interleaving on the same process.
_session_locks: dict[str, threading.RLock] = {}
_session_locks_mu = threading.Lock()


def _session_lock(session_id: str) -> threading.RLock:
    with _session_locks_mu:
        if session_id not in _session_locks:
            _session_locks[session_id] = threading.RLock()
        return _session_locks[session_id]


def _is_alive(proc: subprocess.Popen) -> bool:
    return proc.poll() is None


def _forget_session(session_id: str) -> None:
    """Drop a session from the registry and remove its scratch directory, if any."""
    _session_registry.pop(session_id, None)
    _remove_scratch_dir(_session_scratch.pop(session_id, None))


def get_or_spawn(
    session_id: str,
    cwd: str | None = None,
    opening_context: str | None = None,
    run_as_user: str | None = None,
    tools: str = NO_TOOLS,
    allow_slash_commands: bool = False,
    home_dir: str | None = None,
) -> subprocess.Popen:
    """
    Return the live stream-json subprocess for session_id, spawning a new one
    if the registry entry is missing or the process has exited.

    opening_context: if provided, sent as the first user message before returning.
    run_as_user: when set, spawns the subprocess as that Linux user (sudo, see run_as_argv).
    tools / cwd: as for run_blocking; a scratch cwd lives as long as the session.
    allow_slash_commands: Atrium needs /compact; batch callers do not.
    """
    require_person(run_as_user, "claude.get_or_spawn")
    with _session_lock(session_id):
        existing = _session_registry.get(session_id)
        if existing is not None and _is_alive(existing):
            return existing
        if existing is not None:
            _forget_session(session_id)

        bin_path = _claude_bin()
        if not cwd:
            cwd = _make_scratch_dir(run_as_user)
            _session_scratch[session_id] = cwd
        logger.info(
            "[claude] spawning stream-json session: session=%s cwd=%s tools=%r run_as_user=%s",
            session_id, cwd, tools, run_as_user,
        )

        env = _strip_api_key(os.environ.copy())
        session_args = [
            "-p",
            "--dangerously-skip-permissions",
            "--verbose",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--include-partial-messages",
            *_lockdown_args(tools, allow_slash_commands=allow_slash_commands),
        ]
        if run_as_user:
            cmd = run_as_argv(run_as_user, [bin_path, *session_args])
            env["HOME"] = home_dir or f"/home/{run_as_user}"
        else:
            cmd = [bin_path, *session_args]

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            text=True,
            env=env,
        )

        _session_registry[session_id] = proc

        if opening_context:
            # Drain the opening context response before returning — caller expects
            # the session to be ready for their first real message.
            _send_message(proc, opening_context)
            for _ in _read_turn(proc, session_id, timeout=DEFAULT_SESSION_TURN_TIMEOUT):
                pass  # discard opening context response

        return proc


def _send_message(proc: subprocess.Popen, text: str) -> None:
    """Write one user message as a JSONL line to the process stdin."""
    msg = json.dumps({
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "text", "text": text}],
        },
    })
    proc.stdin.write(msg + "\n")
    proc.stdin.flush()


def _stream_json_events(obj: dict, state: dict) -> Generator[tuple[str, str], None, None]:
    """
    Turn one stream-json object from the CLI into Atrium event pairs:
      ("delta",            text)     — response text chunk
      ("activity",         text)     — tool call in progress (file read, bash, etc.)
      ("context_status",   json_str) — token-count update
      ("provider_session", id)       — the CLI's session id, from its init event
      ("error",            message)  — is_error result
    Sets state["done"] when the "result" event closes the turn. Silently drops
    rate_limit_event, message_start/stop, assistant and user (tool-result routing)
    events and thinking blocks.
    """
    t = obj.get("type")
    session_id = state.get("session_id", "")

    # ── turn complete ────────────────────────────────────────────────────────
    if t == "result":
        state["done"] = True
        if obj.get("is_error"):
            msg = (obj.get("error") or {}).get("message") or obj.get("result") or "Claude Code returned an error."
            logger.warning("[claude] stream-json error result: session=%s msg=%s", session_id, str(msg)[:200])
            yield ("error", str(msg))
            return
        logger.info(
            "[claude] stream-json turn complete: session=%s turns=%s duration_ms=%s",
            session_id,
            obj.get("num_turns"),
            obj.get("duration_api_ms"),
        )
        usage = obj.get("usage") or {}
        input_tokens = usage.get("input_tokens") or 0
        if input_tokens:
            context_limit = 200_000
            yield ("context_status", json.dumps({
                "used": input_tokens,
                "total": context_limit,
                "pct": round(input_tokens / context_limit * 100, 1),
            }))
        return

    # ── stream events ────────────────────────────────────────────────────────
    if t == "stream_event":
        event = obj.get("event", {})
        et = event.get("type")
        if et == "content_block_start":
            block = event.get("content_block", {})
            if block.get("type") == "tool_use":
                name = block.get("name", "tool")
                logger.debug("[claude] tool call started: %s", name)
                yield ("activity", name)
            elif block.get("type") == "text" and state.get("had_text"):
                # A second text block (usually after tool calls) starts a new paragraph: the CLI sends
                # no separator, so without this the two run together ("...there.Hello"). Deferred until
                # the block has text, so an empty block leaves no stray blank.
                state["break_before_text"] = True
        elif et == "content_block_delta":
            delta = event.get("delta", {})
            if delta.get("type") == "text_delta":
                text = delta.get("text", "")
                if text:
                    if state.pop("break_before_text", False):
                        text = "\n\n" + text
                    state["had_text"] = True
                    yield ("delta", text)
            # input_json_delta (tool arguments) and thinking_delta are not surfaced.
        # content_block_stop, message_start, message_delta, message_stop — no payload.
        return

    # ── system events ────────────────────────────────────────────────────────
    if t == "system":
        sub = obj.get("subtype")
        if sub == "init":
            logger.info("[claude] stream-json init: session=%s", obj.get("session_id"))
            if obj.get("session_id"):
                yield ("provider_session", str(obj["session_id"]))
        elif sub == "status":
            logger.debug("[claude] system status: %s", obj.get("status"))
        return

    if t not in ("assistant", "user", "rate_limit_event"):
        logger.debug("[claude] stream-json unknown event type=%s", t)


def _read_turn(
    proc: subprocess.Popen,
    session_id: str,
    timeout: int | None = None,
) -> Generator[tuple[str, str], None, None]:
    """
    Read JSON events from a live session's stdout until a "result" event signals the
    turn is complete, yielding the pairs _stream_json_events describes (except
    provider_session, which long-lived session callers don't use).
    """
    started_at = time.monotonic()
    turn_timeout = timeout or DEFAULT_SESSION_TURN_TIMEOUT
    state = {"session_id": session_id, "done": False}

    while True:
        remaining = turn_timeout - (time.monotonic() - started_at)
        if remaining <= 0:
            logger.warning(
                "[claude] stream-json turn timeout: session=%s timeout=%ss",
                session_id,
                turn_timeout,
            )
            _forget_session(session_id)
            try:
                proc.kill()
            except Exception:
                pass
            yield ("error", f"Claude Code timed out after {turn_timeout}s.")
            return

        ready, _, _ = select.select([proc.stdout], [], [], min(remaining, 1.0))
        if not ready:
            continue

        raw = proc.stdout.readline()
        if raw == "":
            logger.warning(
                "[claude] stream-json ended before result: session=%s returncode=%s",
                session_id,
                proc.poll(),
            )
            _forget_session(session_id)
            yield ("error", "Claude Code exited before completing the turn.")
            return

        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            logger.debug("[claude] stream-json non-JSON line: %r", raw[:120])
            continue

        for event in _stream_json_events(obj, state):
            if event[0] != "provider_session":
                yield event
        if state["done"]:
            return


def stream_turn(
    prompt: str,
    *,
    cwd: str,
    run_as_user: str,
    home_dir: str | None = None,
    tools: str = READ_ONLY_TOOLS,
    resume_session_id: str | None = None,
    timeout: int | None = None,
) -> Generator[tuple[str, str], None, None]:
    """
    Run one Atrium Dialogue turn as its own process, as the person's Linux user.

    `claude -p --output-format stream-json`, resuming `resume_session_id` when given,
    in `cwd`, which must be the same path on every turn of a Dialogue (the CLI keeps
    its sessions per working directory). The session file is kept, in the person's own
    home, so the next turn can resume it. Yields the pairs _stream_json_events
    describes, plus ("auth_failure", text) when the CLI says it isn't signed in.
    No process outlives the turn (ST-3 Part B): a restart or a second worker loses
    nothing, because the next turn resumes from the saved session.
    """
    if not run_as_user:
        raise ValueError("stream_turn runs only as a person's runtime user (ST-3).")
    args = [
        _claude_bin(),
        "-p",
        "--dangerously-skip-permissions",
        "--verbose",
        "--output-format", "stream-json",
        "--include-partial-messages",
        *_lockdown_args(tools, persist_session=True),
    ]
    if resume_session_id:
        args.extend(["--resume", resume_session_id])
    cmd = run_as_argv(run_as_user, args)
    env = _strip_api_key(os.environ.copy())
    env["HOME"] = home_dir or f"/home/{run_as_user}"
    turn_timeout = timeout or DEFAULT_SESSION_TURN_TIMEOUT
    logger.info(
        "[claude] stream_turn: cwd=%s tools=%r resume=%s run_as_user=%s",
        cwd, tools, bool(resume_session_id), run_as_user,
    )

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        text=True,
        env=env,
    )
    state = {"session_id": resume_session_id or "(new)", "done": False}
    non_json: list[str] = []
    started_at = time.monotonic()
    try:
        proc.stdin.write(prompt)
        proc.stdin.close()
        while True:
            remaining = turn_timeout - (time.monotonic() - started_at)
            if remaining <= 0:
                logger.warning("[claude] stream_turn timeout after %ss", turn_timeout)
                yield ("error", f"Claude Code timed out after {turn_timeout}s.")
                return
            ready, _, _ = select.select([proc.stdout], [], [], min(remaining, 1.0))
            if not ready:
                continue
            raw = proc.stdout.readline()
            if raw == "":
                break
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                non_json.append(raw[:300])
                continue
            yield from _stream_json_events(obj, state)
            if state["done"]:
                return
        # stdout closed before a result event.
        proc.wait(timeout=10)
        said = " ".join(non_json) + " " + (proc.stderr.read(500) if proc.stderr else "")
        if "Not logged in" in said or "Please run /login" in said:
            yield ("auth_failure", "Claude Code is not signed in.")
        else:
            logger.warning("[claude] stream_turn ended before result: exit=%s said=%r", proc.returncode, said[:300])
            yield ("error", "Claude Code exited before completing the turn.")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for pipe in (proc.stdout, proc.stderr):
            if pipe:
                pipe.close()


def is_session_alive(session_id: str) -> bool:
    proc = _session_registry.get(session_id)
    return proc is not None and _is_alive(proc)


def send_to_session(
    session_id: str,
    message: str,
    cwd: str | None = None,
    opening_context: str | None = None,
    run_as_user: str | None = None,
    timeout: int | None = None,
    tools: str = NO_TOOLS,
    allow_slash_commands: bool = False,
    home_dir: str | None = None,
) -> Generator[tuple[str, str], None, None]:
    """
    Send message to the session's stream-json subprocess and yield SSE event pairs.
    Acquires a per-session lock so concurrent Django requests serialize cleanly.

    opening_context: injected only on cold spawn (process was dead or missing).
    run_as_user: passed to get_or_spawn on cold spawn; ignored if session already live.
    timeout: max seconds to wait for this turn's stream-json result event.
    """
    lock = _session_lock(session_id)
    if not lock.acquire(timeout=90):
        logger.warning("[claude] send_to_session: lock timeout session=%s", session_id)
        yield ("error", "Session busy — another exchange is still running.")
        return

    try:
        proc = get_or_spawn(
            session_id, cwd, opening_context, run_as_user=run_as_user,
            tools=tools, allow_slash_commands=allow_slash_commands, home_dir=home_dir,
        )
        _send_message(proc, message)
        yield from _read_turn(proc, session_id, timeout=timeout)
    except BrokenPipeError:
        logger.warning("[claude] send_to_session: broken pipe — process died session=%s", session_id)
        _forget_session(session_id)
        yield ("error", "Session process exited unexpectedly.")
    except Exception as exc:
        logger.exception("[claude] send_to_session: unexpected error session=%s", session_id)
        yield ("error", str(exc))
    finally:
        lock.release()


def run_session_blocking(
    session_id: str,
    prompt: str,
    cwd: str | None = None,
    opening_context: str | None = None,
    run_as_user: str | None = None,
    timeout: int | None = None,
    tools: str = NO_TOOLS,
    home_dir: str | None = None,
) -> str | None:
    """
    Run one prompt through the persistent stream-json subprocess and collect text.

    This is for batch workers that need the speed/context benefits of the Atrium
    wrapper but want a simple blocking string result instead of SSE events.
    When run_as_user is set, the subprocess spawns as that Linux user (sudo, see run_as_argv).
    """
    chunks: list[str] = []
    errors: list[str] = []
    for event_type, text in send_to_session(
        session_id,
        prompt,
        cwd,
        opening_context,
        run_as_user=run_as_user,
        timeout=timeout,
        tools=tools,
        home_dir=home_dir,
    ):
        if event_type == "delta":
            chunks.append(text)
        elif event_type == "error":
            errors.append(text)

    output = "".join(chunks).strip()
    if output:
        return output
    if errors:
        logger.warning(
            "[claude] run_session_blocking: no output session=%s error=%s",
            session_id,
            errors[-1][:300],
        )
    else:
        logger.warning("[claude] run_session_blocking: no output session=%s", session_id)
    return None


def terminate_session(session_id: str) -> None:
    """Terminate the stream-json subprocess for session_id."""
    proc = _session_registry.get(session_id)
    try:
        if proc is not None and _is_alive(proc):
            proc.stdin.close()
            proc.terminate()
            proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    finally:
        # After the process has stopped, so its working directory isn't pulled out from under it.
        _forget_session(session_id)


# ---------------------------------------------------------------------------
# Backwards-compat shims — callers still using PTY names
# ---------------------------------------------------------------------------

def get_or_spawn_pty(session_id: str, cwd: str, opening_context: str | None = None):
    """Deprecated name — delegates to get_or_spawn."""
    return get_or_spawn(session_id, cwd, opening_context)


def send_to_pty(
    session_id: str,
    message: str,
    cwd: str,
    opening_context: str | None = None,
) -> Generator[tuple[str, str], None, None]:
    """Deprecated name — delegates to send_to_session."""
    yield from send_to_session(session_id, message, cwd, opening_context)


def is_pty_alive(session_id: str) -> bool:
    """Deprecated name — delegates to is_session_alive."""
    return is_session_alive(session_id)


def terminate_pty(session_id: str) -> None:
    """Deprecated name — delegates to terminate_session."""
    terminate_session(session_id)


def compact_pty(
    session_id: str,
    cwd: str | None = None,
    tools: str = NO_TOOLS,
) -> str | None:
    """
    Send /compact to the session and collect the summary text.
    Returns the response text or None on failure.
    """
    lock = _session_lock(session_id)
    if not lock.acquire(timeout=30):
        return None
    try:
        proc = get_or_spawn(session_id, cwd, tools=tools, allow_slash_commands=True)
        _send_message(proc, "/compact")
        parts = []
        for event_type, payload in _read_turn(proc, session_id):
            if event_type == "delta":
                parts.append(payload)
        return "".join(parts).strip() or None
    except Exception:
        return None
    finally:
        lock.release()
