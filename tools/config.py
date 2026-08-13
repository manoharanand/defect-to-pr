"""Configuration loader: settings.yaml overlaid with environment variables.

Environment variables always win over settings.yaml. Required variables are
mode-dependent: mock needs no tokens at all, dry-run needs read access to
Jira, live needs everything.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.yaml"

VALID_MODES = ("mock", "dry-run", "live")

# Vars required beyond what mock needs, keyed by mode. dry-run only needs
# read access to Jira; live needs Jira + full GitHub write access.
REQUIRED_VARS_BY_MODE: dict[str, tuple[str, ...]] = {
    "mock": (),
    "dry-run": ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN"),
    "live": (
        "JIRA_BASE_URL",
        "JIRA_EMAIL",
        "JIRA_API_TOKEN",
        "GIT_PROVIDER",
        "GIT_API_BASE",
        "GIT_OWNER",
        "GITHUB_TOKEN",
    ),
}

# Paths a commit may not touch unless explicitly allowlisted for that run.
# Overridable via config/settings.yaml's blast_radius_denylist.
DEFAULT_BLAST_RADIUS_DENYLIST: tuple[str, ...] = (
    "**/migrations/**",
    "**/*.tf",
    "**/pom.xml",
    ".github/workflows/**",
    "**/*.pem",
    "**/*secret*",
    "**/.env",
)


class ConfigError(RuntimeError):
    """Raised when configuration is missing or invalid. Message is precise."""


@dataclass(frozen=True)
class Settings:
    mode: str
    workspace_dir: str
    runs_dir: str
    sufficiency_threshold: int
    max_repos_per_defect: int
    max_files_changed: int
    branch_prefix: str
    require_human_approval_before_pr: bool
    blast_radius_denylist: tuple[str, ...]

    jira_base_url: str | None
    jira_email: str | None
    jira_api_token: str | None

    git_provider: str | None
    git_api_base: str | None
    git_owner: str | None
    github_token: str | None

    log_source_dir: str | None


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"settings file not found: {path}")
    with path.open() as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"settings file must contain a mapping: {path}")
    return data


def _env_or(name: str, default: str | None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def load(settings_path: Path = SETTINGS_PATH) -> Settings:
    yaml_data = _load_yaml(settings_path)

    mode = os.environ.get("RESOLVER_MODE") or yaml_data.get("mode")
    if mode not in VALID_MODES:
        raise ConfigError(
            f"invalid or missing mode {mode!r}; RESOLVER_MODE or config/settings.yaml "
            f"'mode' must be one of {VALID_MODES}"
        )

    required = REQUIRED_VARS_BY_MODE[mode]
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise ConfigError(
            f"mode={mode!r} requires the following environment variables, "
            f"which are missing or empty: {', '.join(missing)}. "
            f"See .env.example for descriptions."
        )

    settings = Settings(
        mode=mode,
        workspace_dir=_env_or("WORKSPACE_DIR", yaml_data.get("workspace_dir", "./workspace")),
        runs_dir=_env_or("RUNS_DIR", yaml_data.get("runs_dir", "./runs")),
        sufficiency_threshold=int(yaml_data.get("sufficiency_threshold", 70)),
        max_repos_per_defect=int(yaml_data.get("max_repos_per_defect", 3)),
        max_files_changed=int(yaml_data.get("max_files_changed", 10)),
        branch_prefix=str(yaml_data.get("branch_prefix", "bugfix")),
        require_human_approval_before_pr=bool(
            yaml_data.get("require_human_approval_before_pr", True)
        ),
        blast_radius_denylist=tuple(
            yaml_data.get("blast_radius_denylist", DEFAULT_BLAST_RADIUS_DENYLIST)
        ),
        jira_base_url=_env_or("JIRA_BASE_URL", None),
        jira_email=_env_or("JIRA_EMAIL", None),
        jira_api_token=_env_or("JIRA_API_TOKEN", None),
        git_provider=_env_or("GIT_PROVIDER", None),
        git_api_base=_env_or("GIT_API_BASE", None),
        git_owner=_env_or("GIT_OWNER", None),
        github_token=_env_or("GITHUB_TOKEN", None),
        log_source_dir=_env_or("LOG_SOURCE_DIR", None),
    )
    return settings
