"""All configuration, read once at start-up.

``cli.main()`` builds one ``Settings`` and passes it down. Nothing else reads environment
variables: ruff's banned-api rule and ``tests/unit/test_no_env_access.py`` fail the build if
anything does.

The only settings file is ``~/.config/review-bot/env``. The bot runs inside other projects'
folders, so a ``.env`` there is never read: it could belong to a pull request, and would let
that pull request change the bot's settings.
"""

from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

SETTINGS_FILE = "~/.config/review-bot/env"
RUNS_DIR = "~/.local/state/review-bot/runs"


class Settings(BaseSettings):
    """Typed config from ``REVIEW_BOT_*`` variables and the settings file in the home folder."""

    model_config = SettingsConfigDict(
        env_prefix="REVIEW_BOT_",
        env_file=SETTINGS_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    allows_paid_calls: bool = Field(
        default=False,
        description="Lets commands call Claude, which costs money. No command does so yet.",
    )
    inline_comment_cap: int = Field(
        default=5,
        ge=0,
        description="How many findings may be inline comments. The rest go to the digest.",
    )
    proof_timeout_seconds: int = Field(
        default=60,
        ge=1,
        description="How long a generated test may run, each time, before it is stopped.",
    )
    proof_runs: int = Field(
        default=3,
        ge=1,
        description="How often a generated test runs on the pull request. One can't show a flake.",
    )
    runs_dir: Annotated[Path, AfterValidator(Path.expanduser)] = Field(
        default=Path(RUNS_DIR),
        validate_default=True,
        description="Where each review leaves its run folder.",
    )
