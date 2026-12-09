"""Tests for the OpenAlex fallback helpers (#486)."""

from __future__ import annotations

import pytest

from scholar_mcp._doi_fallback import doi_of, openalex_paper
from scholar_mcp.domain import Service


@pytest.mark.parametrize(
    ("identifier", "expected"),
    [
        ("DOI:10.1038/nature14539", "10.1038/nature14539"),
        ("doi:10.1007/978-3-031-93275-5_2", "10.1007/978-3-031-93275-5_2"),
        ("10.1038/Nature14539", "10.1038/nature14539"),
        ("https://doi.org/10.1038/nature14539", "10.1038/nature14539"),
        ("ARXIV:1810.04805", None),
        ("2913c2bf3f92b5ae369400a42b2d27cc5bc05ecb", None),
        ("", None),
    ],
)
def test_doi_of(identifier: str, expected: str | None) -> None:
    assert doi_of(identifier) == expected


async def test_openalex_paper_skips_a_non_doi(service: Service) -> None:
    """An identifier that names no DOI makes no OpenAlex request."""
    assert await openalex_paper("ARXIV:1810.04805", "title", service) is None
