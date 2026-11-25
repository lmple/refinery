"""The Claude Code adapter: argv, MCP config and environment of a headless
``claude -p`` run for one job (runner D7)."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

MCP_SERVER = "refinery"
# Never passed to the agent: it holds only its own run's agent token.
SECRET_VARIABLES = ("REFINERY_RUNNER_TOKEN", "REFINE_TOKEN")


@dataclass(frozen=True)
class AgentSettings:
    """From REFINERY_AGENT_COMMAND, _PERMISSION_MODE, _MODEL, _MAX_BUDGET_USD."""

    command: str = "claude"
    permission_mode: str = "auto"
    model: str | None = None
    max_budget_usd: str | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> "AgentSettings":
        """Settings from the environment; unset or empty variables keep defaults."""
        defaults = cls()
        return cls(
            command=environ.get("REFINERY_AGENT_COMMAND") or defaults.command,
            permission_mode=environ.get("REFINERY_AGENT_PERMISSION_MODE")
            or defaults.permission_mode,
            model=environ.get("REFINERY_AGENT_MODEL") or defaults.model,
            max_budget_usd=environ.get("REFINERY_AGENT_MAX_BUDGET_USD")
            or defaults.max_budget_usd,
        )


def prompt(run_id: str) -> str:
    """The fixed prompt: call get_task, follow it, stop when it is not your turn."""
    return (
        f"You are the Refinery agent for run `{run_id}`. Call the `get_task` tool "
        f"of the `{MCP_SERVER}` MCP server and follow its instructions. When "
        "`get_task` says it is not the agent's turn, stop."
    )


def argv(
    prompt_text: str, mcp_config: Path, run_id: str, settings: AgentSettings
) -> list[str]:
    """``claude -p ... --mcp-config <file> --strict-mcp-config ...``."""
    built = [
        settings.command,
        "-p",
        prompt_text,
        "--mcp-config",
        str(mcp_config),
        # Only our server: the user's own `refinery` entry may hold a stale token.
        "--strict-mcp-config",
        "--output-format",
        "stream-json",
        "--verbose",
        "--permission-mode",
        settings.permission_mode,
        "-n",
        run_id,
    ]
    if settings.model is not None:
        built += ["--model", settings.model]
    if settings.max_budget_usd is not None:
        built += ["--max-budget-usd", settings.max_budget_usd]
    return built


def mcp_config(url: str, token: str) -> dict[str, object]:
    """The MCP config naming server ``refinery`` at ``url`` with the token."""
    return {
        "mcpServers": {
            MCP_SERVER: {
                "type": "http",
                "url": url,
                "headers": {"Authorization": f"Bearer {token}"},
            }
        }
    }


def agent_env(environ: Mapping[str, str]) -> dict[str, str]:
    """``environ`` without the runner's and the human's tokens."""
    return {k: v for k, v in environ.items() if k not in SECRET_VARIABLES}
