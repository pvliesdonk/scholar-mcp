"""Typed handles on the mocks tests put in place of a real object's methods.

Assigning a mock to a method (``client.search = AsyncMock(...)``) is what
mypy reports as ``method-assign``, and reading it back
(``client.search.assert_not_called()``) as ``attr-defined``, because the
declared type is still the method.  Inside a test, ``monkeypatch.setattr``
or ``patch.object`` does the replacement; these two helpers cover the rest.
"""

from __future__ import annotations

from typing import TypeVar
from unittest.mock import AsyncMock, NonCallableMock

_MockT = TypeVar("_MockT", bound=NonCallableMock)


def install(target: object, name: str, mock: _MockT) -> _MockT:
    """Replace ``target.name`` with *mock* for the life of *target*.

    For a fake built by a helper and handed to several tests, where no test
    scope exists to undo the replacement.

    Args:
        target: The object whose attribute is replaced.
        name: The attribute to replace.
        mock: The mock that takes its place.

    Returns:
        The installed mock, so the caller can configure it further.
    """
    setattr(target, name, mock)
    return mock


def mocked(method: object) -> AsyncMock:
    """Return *method* as the ``AsyncMock`` a test put in its place.

    Args:
        method: An attribute a test replaced, read back through the
            object's declared type.

    Returns:
        The same object, narrowed to ``AsyncMock``.

    Raises:
        AssertionError: If nothing replaced the method, which is a test bug.
    """
    assert isinstance(method, AsyncMock), f"{method!r} was not replaced by an AsyncMock"
    return method
