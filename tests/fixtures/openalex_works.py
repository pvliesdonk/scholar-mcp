"""An OpenAlex work for a DOI Semantic Scholar does not hold (#486)."""

from __future__ import annotations

from typing import Any

OA_BASE = "https://api.openalex.org"

#: LeCun, Bengio and Hinton, *Deep learning*, Nature 521 (2015).
NATURE_DOI = "10.1038/nature14539"


def nature_work() -> dict[str, Any]:
    """Return the OpenAlex work for :data:`NATURE_DOI`, trimmed.

    Returns:
        The work, as ``/works/https://doi.org/<doi>`` answers it.
    """
    return {
        "id": "https://openalex.org/W2919115771",
        "doi": f"https://doi.org/{NATURE_DOI}",
        "title": "Deep learning",
        "publication_year": 2015,
        "cited_by_count": 60000,
        "primary_location": {"source": {"display_name": "Nature"}},
        "authorships": [
            {"author": {"display_name": "Yann LeCun"}},
            {"author": {"display_name": "Yoshua Bengio"}},
            {"author": {"display_name": "Geoffrey E. Hinton"}},
        ],
    }


def nature_work_url() -> str:
    """Return the OpenAlex URL that looks up :data:`NATURE_DOI`.

    Returns:
        The work's lookup URL.
    """
    return f"{OA_BASE}/works/https://doi.org/{NATURE_DOI}"
