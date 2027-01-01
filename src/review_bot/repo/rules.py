"""The reviewed repo's own rules, read from the merge base.

A pull request can edit ``.review-bot.toml``, but the edit has no effect until it is merged.
"""

import tomllib

from pydantic import ValidationError

from review_bot.models import RepoRules
from review_bot.ports import CodeReader

RULES_FILE = ".review-bot.toml"


class RulesError(Exception):
    """The rules file can't be used. A typo there must not quietly switch a rule off."""


async def read_rules(code: CodeReader) -> RepoRules:
    lines = await code.read_lines("base", RULES_FILE)
    if lines is None:
        if await code.exists("base", RULES_FILE):
            raise RulesError(f"{RULES_FILE} at the merge base isn't a plain UTF-8 text file")
        return RepoRules()
    try:
        return RepoRules.model_validate(tomllib.loads("\n".join(lines)), strict=True)
    except tomllib.TOMLDecodeError as error:
        raise RulesError(f"{RULES_FILE} at the merge base isn't valid TOML: {error}") from error
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors()
        )
        raise RulesError(f"{RULES_FILE} at the merge base can't be used: {problems}") from error
