"""
How a command talks to the person running it.
"""

import dataclasses
from collections.abc import Callable


@dataclasses.dataclass(frozen=True, kw_only=True)
class Console:
    """
    The three ways a command reaches its user.

    ``say`` reports one line, ``ask`` puts a question and returns the typed answer, and
    ``on_terminal`` tells whether a person is there to answer at all.
    """

    say: Callable[[str], None]
    ask: Callable[[str], str]
    on_terminal: bool
