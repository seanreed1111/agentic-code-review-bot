"""The ``review-bot`` command. ``main()`` is the only place that reads configuration."""

import argparse
import sys
from collections.abc import Sequence

from pydantic import ValidationError

from review_bot import __version__
from review_bot.settings import Settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="review-bot",
        description="Reviews Python pull requests and tries to disprove its own findings. "
        "In progress: there are no commands yet.",
    )
    parser.add_argument("--version", action="version", version=f"review-bot {__version__}")
    return parser


def format_settings_error(error: ValidationError) -> str:
    """Name each bad setting without repeating its value, which could be a secret."""
    lines = [
        f"  REVIEW_BOT_{'.'.join(str(part) for part in item['loc']).upper()}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    ]
    return "\n".join(["review-bot: these settings can't be used:", *lines])


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)
    try:
        Settings()  # no command uses it yet, but a bad setting should fail at start-up
    except ValidationError as error:
        print(format_settings_error(error), file=sys.stderr)
        return 2
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
