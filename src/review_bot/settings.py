"""All configuration, read once at start-up.

``cli.main()`` builds one ``Settings`` and passes it down. Nothing else reads environment
variables: ruff's banned-api rule and ``tests/unit/test_no_env_access.py`` fail the build if
anything does. Tests build their own ``Settings`` with keyword arguments.

The only settings file is ``~/.config/review-bot/env``. The bot runs inside other projects'
folders, so a ``.env`` there is never read: it could belong to a pull request, and would let
that pull request change the bot's settings.
"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

SETTINGS_FILE = "~/.config/review-bot/env"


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
