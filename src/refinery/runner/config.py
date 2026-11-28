"""The runner's configuration, from the environment only (runner D6).

Tokens come from the environment, never from flags or files (AGENTS.md).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from refinery.adapters.claude_code import AgentSettings

DEFAULT_URL = "http://127.0.0.1:8740"
DEFAULT_MAX_JOBS = 1
DEFAULT_POLL_S = 10.0
DEFAULT_CLAIM_INTERVAL_S = 5.0
DEFAULT_AGENT_TIMEOUT_S = 4 * 3600.0


class RunnerConfigError(Exception):
    """The environment does not configure a runner (e.g. no token)."""


@dataclass(frozen=True)
class RunnerConfig:
    """Everything one runner process needs."""

    url: str
    token: str
    directory: Path  # registry and jobs/<job>/{agent.log,mcp.json}
    max_jobs: int = DEFAULT_MAX_JOBS
    poll_s: float = DEFAULT_POLL_S
    claim_interval_s: float = DEFAULT_CLAIM_INTERVAL_S
    agent_timeout_s: float = DEFAULT_AGENT_TIMEOUT_S
    agent: AgentSettings = field(default_factory=AgentSettings)
    env: Mapping[str, str] = field(default_factory=dict[str, str])  # the agents' base

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> "RunnerConfig":
        """From REFINE_URL, REFINERY_RUNNER_TOKEN (required), REFINERY_RUNNER_DIR,
        REFINERY_RUNNER_MAX_JOBS, REFINERY_RUNNER_POLL,
        REFINERY_RUNNER_CLAIM_INTERVAL and REFINERY_AGENT_TIMEOUT (seconds)."""
        token = environ.get("REFINERY_RUNNER_TOKEN")
        if not token:
            raise RunnerConfigError(
                "REFINERY_RUNNER_TOKEN is not set: export a runner token "
                "(refinery token create --role runner)"
            )
        directory = environ.get("REFINERY_RUNNER_DIR")
        return cls(
            url=environ.get("REFINE_URL") or DEFAULT_URL,
            token=token,
            directory=Path(directory) if directory else default_directory(environ),
            max_jobs=int(
                _number(environ, "REFINERY_RUNNER_MAX_JOBS", DEFAULT_MAX_JOBS)
            ),
            poll_s=_number(environ, "REFINERY_RUNNER_POLL", DEFAULT_POLL_S),
            claim_interval_s=_number(
                environ, "REFINERY_RUNNER_CLAIM_INTERVAL", DEFAULT_CLAIM_INTERVAL_S
            ),
            agent_timeout_s=_number(
                environ, "REFINERY_AGENT_TIMEOUT", DEFAULT_AGENT_TIMEOUT_S
            ),
            agent=AgentSettings.from_env(environ),
            env=dict(environ),
        )


def default_directory(environ: Mapping[str, str]) -> Path:
    """``$XDG_DATA_HOME/refinery-runner``, else ``~/.local/share/refinery-runner``."""
    xdg = environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "refinery-runner"
    home = environ.get("HOME")
    base = Path(home) if home else Path.home()
    return base / ".local" / "share" / "refinery-runner"


def _number(environ: Mapping[str, str], name: str, default: float) -> float:
    """A positive number from ``name``; ``default`` if unset or empty."""
    raw = environ.get(name)
    if not raw:
        return float(default)
    try:
        value = float(raw)
    except ValueError:
        raise RunnerConfigError(f"{name} must be a number, not {raw!r}") from None
    if value <= 0:
        raise RunnerConfigError(f"{name} must be positive, not {raw!r}")
    return value
