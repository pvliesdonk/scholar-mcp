"""docling-serve client for PDF-to-Markdown conversion."""

from __future__ import annotations

import asyncio
import base64
import html
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_FORMULA_PROMPT = (
    "Extract the mathematical formula from this image. "
    "Output ONLY the LaTeX expression, nothing else. "
    "Use display math format. Include the equation number in \\tag{} if visible."
)

_PICTURE_PROMPT = (
    "Describe this figure from an academic paper. Include: "
    "axis labels and units, all data series with labels, key trends and intersections, "
    "and the figure caption if visible. Use LaTeX ($...$) for mathematical notation. "
    "Be precise and concise."
)


def parse_vlm_params(raw: str | None) -> dict[str, Any]:
    """Parse operator VLM request parameters from their JSON form.

    Args:
        raw: A JSON object, as ``SCHOLAR_MCP_VLM_PARAMS`` holds it, or
            None or empty for none.

    Returns:
        The parameters as a dict; empty when *raw* is None or empty.

    Raises:
        ValueError: When *raw* is not valid JSON or not a JSON object.
    """
    if not raw:
        return {}
    try:
        params = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"must be a JSON object: {exc.msg}") from None
    if not isinstance(params, dict):
        raise ValueError(f"must be a JSON object, got {type(params).__name__}")
    return params


@dataclass(frozen=True)
class Conversion:
    """A PDF's Markdown and what became of the VLM enrichment asked for.

    Attributes:
        markdown: The converted Markdown.
        vlm_used: Whether VLM enrichment ran: at least one formula, code
            block or figure came back enriched, or the document had none.
        vlm_skip_reason: Why enrichment was asked for and did not run, or
            ``None``.
    """

    markdown: str
    vlm_used: bool
    vlm_skip_reason: str | None

    def md_name(self, stem: str) -> str:
        """Return the cache file name for this conversion of *stem*.

        Only an enriched conversion goes to ``<stem>_vlm.md``; one whose
        enrichment failed is a standard conversion and is cached as such.

        Args:
            stem: The document's cache stem.

        Returns:
            ``<stem>_vlm.md`` or ``<stem>.md``.
        """
        return f"{stem}{'_vlm' if self.vlm_used else ''}.md"

    def report(self) -> dict[str, Any]:
        """Return the ``vlm_used`` and ``vlm_skip_reason`` result fields.

        Returns:
            ``vlm_used``, plus ``vlm_skip_reason`` when there is one.
        """
        fields: dict[str, Any] = {"vlm_used": self.vlm_used}
        if self.vlm_skip_reason:
            fields["vlm_skip_reason"] = self.vlm_skip_reason
        return fields


def _markdown(result: dict[str, Any], task_id: str) -> str:
    """Return the Markdown of a docling-serve task result.

    Args:
        result: The result object of a finished task.
        task_id: The task, for the error message.

    Returns:
        The Markdown.

    Raises:
        RuntimeError: The result holds no Markdown.
    """
    doc = result.get("document") or {}
    md = doc.get("md_content") or doc.get("markdown") or result.get("md_content")
    if not md:
        raise RuntimeError(f"docling task {task_id} returned no markdown")
    return str(md)


# The text items a VLM enrichment rewrites. docling builds a formula with
# empty text and fills it from the VLM; a failed request leaves it empty, and
# empties a code block too (docling 2.155, code_formula_vlm_model.py).
_ENRICHED_TEXT_LABELS = frozenset({"formula", "code"})


def _description_text(picture: dict[str, Any]) -> str | None:
    """Return a picture's VLM description, or ``None`` if none was attempted.

    docling stores a failed description as empty text (docling 2.155,
    picture_description_base_model.py); a picture it skipped has none.
    Older documents keep it as a ``description`` annotation.

    Args:
        picture: One entry of a DoclingDocument's ``pictures``.

    Returns:
        The description text, possibly empty, or ``None``.
    """
    description = (picture.get("meta") or {}).get("description")
    if isinstance(description, dict):
        return str(description.get("text") or "")
    for annotation in picture.get("annotations") or []:
        if isinstance(annotation, dict) and annotation.get("kind") == "description":
            return str(annotation.get("text") or "")
    return None


def _enrichment_counts(document: dict[str, Any]) -> tuple[int, int]:
    """Count the enrichments a converted document shows attempted and done.

    Args:
        document: The DoclingDocument JSON of a VLM conversion.

    Returns:
        ``(attempted, enriched)``.
    """
    outputs = [
        str(item.get("text") or "")
        for item in document.get("texts") or []
        if isinstance(item, dict) and item.get("label") in _ENRICHED_TEXT_LABELS
    ]
    for picture in document.get("pictures") or []:
        if isinstance(picture, dict):
            text = _description_text(picture)
            if text is not None:
                outputs.append(text)
    return len(outputs), sum(1 for text in outputs if text.strip())


@dataclass
class DoclingClient:
    """Client for docling-serve async conversion API.

    Args:
        http_client: httpx.AsyncClient pointed at docling-serve.
        vlm_api_url: OpenAI-compatible VLM endpoint URL, or None.
        vlm_api_key: API key for the VLM endpoint.
        vlm_model: Model name for VLM enrichment.
        vlm_params: Request parameters merged over the defaults in every
            VLM call, for model-specific settings such as ``temperature``.
        timeout_s: How long to wait for one conversion task, from its
            submission, before giving up on it.
    """

    http_client: httpx.AsyncClient
    vlm_api_url: str | None
    vlm_api_key: str | None
    vlm_model: str
    vlm_params: dict[str, Any] = field(default_factory=dict)
    timeout_s: float = 600.0

    def _engine_params(self, max_completion_tokens: int) -> dict[str, Any]:
        """Build the request parameters for one VLM engine.

        Engine params go to /chat/completions verbatim and override docling's
        own. Current OpenAI models reject max_tokens, and docling drops the
        max_tokens it derives from max_new_tokens only when
        max_completion_tokens is present (#603). Operator params win (#606).
        """
        return {
            "model": self.vlm_model,
            "max_completion_tokens": max_completion_tokens,
            **self.vlm_params,
        }

    @property
    def vlm_available(self) -> bool:
        """True if VLM enrichment is configured."""
        return bool(self.vlm_api_url and self.vlm_api_key)

    async def _poll(self, task_id: str, poll_interval: float = 3.0) -> dict[str, Any]:
        """Poll task until complete, then fetch and return its result.

        Polls until the task ends or :attr:`timeout_s` has passed (#810).

        Args:
            task_id: Task ID returned by the async submit endpoint.
            poll_interval: Seconds between status polls.

        Returns:
            The task's result object, as docling-serve returns it.

        Raises:
            RuntimeError: If the task fails or times out.
        """
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            await asyncio.sleep(poll_interval)
            r = await self.http_client.get(f"/v1/status/poll/{task_id}", timeout=30)
            r.raise_for_status()
            status_data = r.json()
            status = status_data.get("task_status") or status_data.get("status", "")

            if status.lower() in ("failure", "error"):
                raise RuntimeError(
                    f"docling task {task_id} failed: "
                    f"{status_data.get('error_message', status_data)}"
                )

            if status.lower() == "success":
                result_r = await self.http_client.get(
                    f"/v1/result/{task_id}", timeout=30
                )
                result_r.raise_for_status()
                result: dict[str, Any] = result_r.json()
                return result

            logger.debug("docling_polling task_id=%s status=%s", task_id, status)
        raise RuntimeError(
            f"docling task {task_id} timed out after {self.timeout_s:g} s"
        )

    def vlm_skip_reason(self, use_vlm: bool) -> str | None:
        """Return why VLM was skipped, or None if it was used or not requested.

        Args:
            use_vlm: Whether the caller requested VLM enrichment.

        Returns:
            A reason string if VLM was requested but skipped, otherwise None.
        """
        if not use_vlm:
            return None
        if not self.vlm_api_url:
            return "vlm_api_url_not_configured"
        if not self.vlm_api_key:
            return "vlm_api_key_not_configured"
        return None

    async def convert(
        self,
        pdf_bytes: bytes,
        filename: str,
        *,
        use_vlm: bool = False,
        poll_interval: float = 3.0,
    ) -> str:
        """Convert a PDF to Markdown using docling-serve.

        Chooses the VLM-enhanced path if ``use_vlm=True`` and VLM is
        configured; otherwise falls back to the standard path automatically.
        :meth:`convert_outcome` also says whether the enrichment ran.

        Args:
            pdf_bytes: Raw PDF bytes.
            filename: Filename hint for docling.
            use_vlm: Request VLM enrichment for formulas and figures.
            poll_interval: Seconds between status poll requests.

        Returns:
            Markdown string.
        """
        outcome = await self.convert_outcome(
            pdf_bytes, filename, use_vlm=use_vlm, poll_interval=poll_interval
        )
        return outcome.markdown

    async def convert_outcome(
        self,
        pdf_bytes: bytes,
        filename: str,
        *,
        use_vlm: bool = False,
        poll_interval: float = 3.0,
    ) -> Conversion:
        """Convert a PDF to Markdown and say whether VLM enrichment ran.

        docling keeps converting when a VLM request fails: the formula or
        figure is left without its enrichment, and the task still reports
        success (#604). So whether the enrichment ran is read from the
        converted document, not from the configuration. A failed request
        also empties a code block, so when every enrichment failed the PDF
        is converted again without VLM and that conversion is returned.

        Args:
            pdf_bytes: Raw PDF bytes.
            filename: Filename hint for docling.
            use_vlm: Request VLM enrichment for formulas and figures.
            poll_interval: Seconds between status poll requests.

        Returns:
            The Markdown with ``vlm_used`` and ``vlm_skip_reason``.
        """
        if use_vlm and self.vlm_available:
            outcome = await self._convert_vlm(pdf_bytes, filename, poll_interval)
            if outcome.vlm_used:
                return outcome
            markdown = await self._convert_standard(pdf_bytes, filename, poll_interval)
            return Conversion(markdown, False, outcome.vlm_skip_reason)
        reason = self.vlm_skip_reason(use_vlm)
        if reason:
            logger.warning("vlm_requested_but_skipped reason=%s", reason)
        markdown = await self._convert_standard(pdf_bytes, filename, poll_interval)
        return Conversion(markdown, vlm_used=False, vlm_skip_reason=reason)

    async def _convert_standard(
        self, pdf_bytes: bytes, filename: str, poll_interval: float
    ) -> str:
        r = await self.http_client.post(
            "/v1/convert/file/async",
            files={"files": (filename, pdf_bytes, "application/pdf")},
            data={
                "to_formats": "md",
                "do_ocr": "true",
                "image_export_mode": "placeholder",
            },
            timeout=60,
        )
        r.raise_for_status()
        task_id = r.json().get("task_id") or r.json().get("id")
        if not task_id:
            raise RuntimeError(f"docling did not return task_id: {r.text[:200]}")
        return _markdown(await self._poll(task_id, poll_interval), task_id)

    async def _convert_vlm(
        self, pdf_bytes: bytes, filename: str, poll_interval: float
    ) -> Conversion:
        b64 = base64.b64encode(pdf_bytes).decode("ascii")
        payload = {
            "options": {
                # The JSON document shows which enrichments produced text.
                "to_formats": ["md", "json"],
                "pipeline": "standard",
                "do_ocr": True,
                "image_export_mode": "placeholder",
                "pdf_backend": "dlparse_v4",
                "do_formula_enrichment": True,
                "do_code_enrichment": True,
                "code_formula_custom_config": {
                    "engine_options": {
                        "engine_type": "api_openai",
                        "url": f"{self.vlm_api_url}/chat/completions",
                        "headers": {"Authorization": f"Bearer {self.vlm_api_key}"},
                        "params": self._engine_params(1024),
                        "timeout": 120,
                        "concurrency": 2,
                    },
                    "model_spec": {
                        "name": f"{self.vlm_model}-formula",
                        "default_repo_id": self.vlm_model,
                        "prompt": _FORMULA_PROMPT,
                        "response_format": "markdown",
                        "max_new_tokens": 1024,
                    },
                    "scale": 2.0,
                    "extract_code": True,
                    "extract_formulas": True,
                },
                "do_picture_description": True,
                "do_picture_classification": True,
                "picture_description_custom_config": {
                    "engine_options": {
                        "engine_type": "api_openai",
                        "url": f"{self.vlm_api_url}/chat/completions",
                        "headers": {"Authorization": f"Bearer {self.vlm_api_key}"},
                        "params": self._engine_params(512),
                        "timeout": 120,
                        "concurrency": 2,
                    },
                    "model_spec": {
                        "name": f"{self.vlm_model}-figures",
                        "default_repo_id": self.vlm_model,
                        "prompt": _PICTURE_PROMPT,
                        "response_format": "markdown",
                        "max_new_tokens": 512,
                    },
                    "scale": 2.0,
                    "batch_size": 1,
                    "prompt": _PICTURE_PROMPT,
                    "generation_config": {"max_new_tokens": 512, "do_sample": False},
                },
            },
            "sources": [{"kind": "file", "base64_string": b64, "filename": filename}],
        }
        r = await self.http_client.post(
            "/v1/convert/source/async", json=payload, timeout=60
        )
        r.raise_for_status()
        task_id = r.json().get("task_id") or r.json().get("id")
        if not task_id:
            raise RuntimeError(f"docling VLM did not return task_id: {r.text[:200]}")
        result = await self._poll(task_id, poll_interval)
        markdown = html.unescape(_markdown(result, task_id))
        document = (result.get("document") or {}).get("json_content")
        if not isinstance(document, dict):
            # An answer without the document cannot show a failure; report
            # what was asked for, as before #604.
            logger.debug("vlm_outcome_unknown task_id=%s", task_id)
            return Conversion(markdown, vlm_used=True, vlm_skip_reason=None)
        attempted, enriched = _enrichment_counts(document)
        if attempted and not enriched:
            logger.warning(
                "vlm_enrichment_failed task_id=%s attempted=%d", task_id, attempted
            )
            return Conversion(
                markdown, vlm_used=False, vlm_skip_reason="vlm_enrichment_failed"
            )
        return Conversion(markdown, vlm_used=True, vlm_skip_reason=None)
