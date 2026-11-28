"""The ``refinery`` admin command: serve, run a runner, and manage tokens."""

import asyncio
import dataclasses
import faulthandler
import logging
import math
import os
import signal
import socket
from pathlib import Path
from types import FrameType
from typing import Annotated, cast

import typer
import uvicorn

from refinery.auth.tokens import Role, TokenStore
from refinery.factoryd.app import create_app, shutdown
from refinery.factoryd.config import ServerConfig, default_data_dir
from refinery.runner.config import RunnerConfig, RunnerConfigError
from refinery.runner.loop import RunnerError
from refinery.runner.loop import serve as serve_runner

app = typer.Typer(help="factoryd administration.", no_args_is_help=True)
token_app = typer.Typer(help="Manage access tokens.", no_args_is_help=True)
app.add_typer(token_app, name="token")

DataDir = Annotated[
    Path | None,
    typer.Option(
        "--data-dir",
        envvar="REFINERY_DATA_DIR",
        help="factoryd's data directory (default: $XDG_DATA_HOME/refinery).",
    ),
]


def _data_dir(data_dir: Path | None) -> Path:
    return data_dir if data_dir is not None else default_data_dir(os.environ)


@app.command()
def serve(
    data_dir: DataDir = None,
    root: Annotated[
        list[Path] | None,
        typer.Option("--root", help="A worktree factoryd manages (repeatable)."),
    ] = None,
    host: Annotated[str | None, typer.Option(envvar="REFINERY_HOST")] = None,
    port: Annotated[int | None, typer.Option(envvar="REFINERY_PORT")] = None,
) -> None:
    """Run factoryd."""
    config = ServerConfig.from_env(os.environ)
    config = dataclasses.replace(
        config,
        data_dir=data_dir or config.data_dir,
        roots=tuple(root) if root else config.roots,
        host=host or config.host,
        port=port or config.port,
    )
    # Diagnostics: `kill -USR1 <pid>` dumps every thread's stack to stderr,
    # for a hang like the one seen during the review-queue run (D10).
    faulthandler.register(signal.SIGUSR1, all_threads=True)
    if not config.roots:
        typer.echo(
            "refinery serve needs at least one --root (or REFINERY_ROOTS)", err=True
        )
        raise typer.Exit(2)
    app = create_app(config)
    server = _Server(
        cast(asyncio.Event, app.state.closing),
        uvicorn.Config(
            app,
            host=config.host,
            port=config.port,
            lifespan="on",
            # Bounded shutdown: without it uvicorn waits forever for a client
            # that keeps its connection open, even after a second Ctrl-C (D1).
            # uvicorn takes whole seconds: round up, never shorter than asked.
            timeout_graceful_shutdown=math.ceil(config.shutdown_timeout_s),
        ),
    )
    # After uvicorn.Config, which configures uvicorn's loggers (D3).
    logging.getLogger("uvicorn.error").addFilter(_report_cut_off_requests)

    async def run() -> None:
        try:
            await server.serve()
        finally:
            await shutdown(app)  # a no-op unless uvicorn skipped the lifespan (D2)

    asyncio.run(run())
    if not server.started:
        raise typer.Exit(3)  # could not start, e.g. the port is in use


class _Server(uvicorn.Server):
    """uvicorn's server, telling the UI's streams when it starts to exit.

    uvicorn waits for open requests before the lifespan shutdown, so an open
    stream would hold every shutdown for the whole timeout and be logged as
    cut off; ``closing`` ends the streams first (web-ui D8).
    """

    def __init__(self, closing: asyncio.Event, config: uvicorn.Config) -> None:
        super().__init__(config)
        self.closing = closing
        self.loop: asyncio.AbstractEventLoop | None = None

    async def serve(self, sockets: list[socket.socket] | None = None) -> None:
        self.loop = asyncio.get_running_loop()
        await super().serve(sockets)

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        # A signal handler: it may interrupt the loop anywhere, so the event
        # is set from the loop itself.
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.closing.set)
        super().handle_exit(sig, frame)


def _report_cut_off_requests(record: logging.LogRecord) -> bool:
    """One warning for the requests the shutdown timeout cut off (D3).

    uvicorn logs the count as an error, then one "Exception in ASGI
    application" traceback per cancelled request. The count becomes a single
    warning; tracebacks of cancelled requests are dropped. Every other
    record passes unchanged.
    """
    if record.msg == "Cancel %s running task(s), timeout graceful shutdown exceeded":
        count = record.args[0] if isinstance(record.args, tuple) else "?"
        plural = "" if count == 1 else "s"
        record.msg = f"shutdown timeout: cut off {count} request{plural} still open"
        record.args = ()
        record.levelno, record.levelname = logging.WARNING, "WARNING"
        return True
    exc_type = record.exc_info[0] if record.exc_info else None
    return not (exc_type is not None and issubclass(exc_type, asyncio.CancelledError))


@app.command()
def runner() -> None:
    """Run a runner: claim jobs from factoryd and launch agents.

    Configured from the environment only: REFINERY_RUNNER_TOKEN (required),
    REFINE_URL, REFINERY_RUNNER_* and REFINERY_AGENT_*.
    """
    try:
        config = RunnerConfig.from_env(os.environ)
    except RunnerConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)  # a line per poll otherwise
    try:
        asyncio.run(serve_runner(config))
    except RunnerError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@token_app.command("create")
def token_create(
    role: Annotated[
        str,
        typer.Option(help="'human' or 'runner': agent tokens come from a claim."),
    ],
    data_dir: DataDir = None,
) -> None:
    """Create a human or runner token and print it once."""
    if role not in (Role.HUMAN.value, Role.RUNNER.value):
        typer.echo(
            f"cannot create a {role!r} token: agent tokens come from a runner's "
            "claim, bound to the run it claims",
            err=True,
        )
        raise typer.Exit(2)
    issued = TokenStore(_data_dir(data_dir)).create(Role(role))
    typer.echo(issued.secret)
    typer.echo(f"token {issued.token.id} ({role}): shown once, keep it safe", err=True)


@token_app.command("list")
def token_list(data_dir: DataDir = None) -> None:
    """List tokens (never their secrets)."""
    for token in TokenStore(_data_dir(data_dir)).list():
        state = (
            f"revoked {token.revoked_at:%Y-%m-%d %H:%M}"
            if token.revoked_at
            else "active"
        )
        typer.echo(
            f"{token.id}  {token.role.value:<6}  {token.run_id or '-':<20}  "
            f"{token.created_at:%Y-%m-%d %H:%M}  {state}"
        )


@token_app.command("revoke")
def token_revoke(
    token_id: Annotated[
        str, typer.Argument(help="The token's id (from `token list`).")
    ],
    data_dir: DataDir = None,
) -> None:
    """Revoke a token by id."""
    if not TokenStore(_data_dir(data_dir)).revoke(token_id):
        typer.echo(f"no token {token_id}", err=True)
        raise typer.Exit(1)
    typer.echo(f"revoked {token_id}")
