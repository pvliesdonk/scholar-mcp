"""Docling conversion outcomes for tests that stub the docling client."""

from __future__ import annotations

from scholar_mcp._docling_client import Conversion


def converted(
    markdown: str, *, vlm_used: bool = False, vlm_skip_reason: str | None = None
) -> Conversion:
    """Return the outcome a stubbed ``DoclingClient.convert_outcome`` gives.

    Args:
        markdown: The converted Markdown.
        vlm_used: Whether VLM enrichment ran.
        vlm_skip_reason: Why it was asked for and did not run.

    Returns:
        The conversion outcome.
    """
    return Conversion(markdown, vlm_used=vlm_used, vlm_skip_reason=vlm_skip_reason)
