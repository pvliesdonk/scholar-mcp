"""OpenAlex works the paper tools map onto S2-shaped records (#486, #939)."""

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


#: Vaswani et al., *Attention Is All You Need*, NeurIPS 30 (2017): arXiv's
#: DOI for the paper, which OpenAlex answers with the proceedings version.
ATTENTION_DOI = "10.48550/arxiv.1706.03762"


def attention_work() -> dict[str, Any]:
    """Return the OpenAlex work W2626778328, trimmed to the fields mapped.

    The ``ids``, ``type``, ``biblio`` and ``primary_location.source`` values
    are those ``GET /works/W2626778328`` served on 2026-12-10.

    Returns:
        The work, as ``/works/https://doi.org/<doi>`` answers it.
    """
    return {
        "id": "https://openalex.org/W2626778328",
        "doi": f"https://doi.org/{ATTENTION_DOI}",
        "title": "Attention Is All You Need",
        "publication_year": 2017,
        "ids": {
            "openalex": "https://openalex.org/W2626778328",
            "doi": f"https://doi.org/{ATTENTION_DOI}",
            "mag": "2626778328",
            "arxiv": "https://arxiv.org/abs/1706.03762",
        },
        "type": "conference-paper",
        "biblio": {
            "volume": "30",
            "issue": None,
            "first_page": "5998",
            "last_page": "6008",
        },
        "primary_location": {
            "source": {
                "id": "https://openalex.org/S4363606243",
                "display_name": "neural information processing systems",
                "issn_l": "1049-5258",
                "issn": ["1049-5258"],
                "type": "conference",
            }
        },
        "authorships": [{"author": {"display_name": "Ashish Vaswani"}}],
    }


def attention_work_url() -> str:
    """Return the OpenAlex URL that looks up :data:`ATTENTION_DOI`.

    Returns:
        The work's lookup URL.
    """
    return f"{OA_BASE}/works/https://doi.org/{ATTENTION_DOI}"
