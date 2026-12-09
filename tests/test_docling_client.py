"""Tests for DoclingClient."""

from __future__ import annotations

import json
import time

import httpx
import pytest
import respx

from scholar_mcp._docling_client import (
    Conversion,
    DoclingClient,
    _enrichment_counts,
    parse_vlm_params,
)

DOCLING_BASE = "http://docling:5001"


@pytest.fixture
def client() -> DoclingClient:
    return DoclingClient(
        http_client=httpx.AsyncClient(base_url=DOCLING_BASE, timeout=30.0),
        vlm_api_url=None,
        vlm_api_key=None,
        vlm_model="gpt-4o",
    )


@pytest.mark.parametrize(
    "use_vlm,vlm_api_url,vlm_api_key,expected",
    [
        (False, None, None, None),
        (True, None, None, "vlm_api_url_not_configured"),
        (True, "http://vlm", None, "vlm_api_key_not_configured"),
        (True, "http://vlm", "key123", None),
    ],
)
def test_vlm_skip_reason(
    use_vlm: bool,
    vlm_api_url: str | None,
    vlm_api_key: str | None,
    expected: str | None,
) -> None:
    c = DoclingClient(
        http_client=httpx.AsyncClient(base_url=DOCLING_BASE, timeout=30.0),
        vlm_api_url=vlm_api_url,
        vlm_api_key=vlm_api_key,
        vlm_model="gpt-4o",
    )
    assert c.vlm_skip_reason(use_vlm) == expected


@pytest.mark.respx(base_url=DOCLING_BASE)
async def test_standard_convert(
    respx_mock: respx.MockRouter, client: DoclingClient
) -> None:
    task_id = "task-001"
    respx_mock.post("/v1/convert/file/async").mock(
        return_value=httpx.Response(200, json={"task_id": task_id})
    )
    respx_mock.get(f"/v1/status/poll/{task_id}").mock(
        return_value=httpx.Response(200, json={"task_status": "success"})
    )
    respx_mock.get(f"/v1/result/{task_id}").mock(
        return_value=httpx.Response(
            200, json={"document": {"md_content": "# Paper Title\n\nContent here."}}
        )
    )
    result = await client.convert(
        b"%PDF-1.4 fake", "paper.pdf", use_vlm=False, poll_interval=0.0
    )
    assert result == "# Paper Title\n\nContent here."


@pytest.mark.respx(base_url=DOCLING_BASE)
async def test_convert_polls_until_success(
    respx_mock: respx.MockRouter, client: DoclingClient
) -> None:
    task_id = "task-002"
    respx_mock.post("/v1/convert/file/async").mock(
        return_value=httpx.Response(200, json={"task_id": task_id})
    )
    call_count = 0

    def _status_side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            return httpx.Response(200, json={"task_status": "pending"})
        return httpx.Response(200, json={"task_status": "success"})

    respx_mock.get(f"/v1/status/poll/{task_id}").mock(side_effect=_status_side_effect)
    respx_mock.get(f"/v1/result/{task_id}").mock(
        return_value=httpx.Response(200, json={"document": {"md_content": "# Done"}})
    )
    result = await client.convert(b"pdf", "test.pdf", use_vlm=False, poll_interval=0.0)
    assert result == "# Done"
    assert call_count == 3


@pytest.mark.respx(base_url=DOCLING_BASE)
@pytest.mark.parametrize("timeout_s", [0.05, 0.2])
async def test_convert_gives_up_after_the_configured_timeout(
    respx_mock: respx.MockRouter, timeout_s: float
) -> None:
    """A task still pending at the deadline fails, after polling until then (#810)."""
    task_id = "task-slow"
    respx_mock.post("/v1/convert/file/async").mock(
        return_value=httpx.Response(200, json={"task_id": task_id})
    )
    poll = respx_mock.get(f"/v1/status/poll/{task_id}").mock(
        return_value=httpx.Response(200, json={"task_status": "pending"})
    )
    client = DoclingClient(
        http_client=httpx.AsyncClient(base_url=DOCLING_BASE, timeout=30.0),
        vlm_api_url=None,
        vlm_api_key=None,
        vlm_model="gpt-4o",
        timeout_s=timeout_s,
    )
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="timed out after"):
        await client.convert(b"pdf", "slow.pdf", use_vlm=False, poll_interval=0.01)
    elapsed = time.monotonic() - started
    assert timeout_s <= elapsed < timeout_s + 1.0
    assert poll.call_count >= 2


@pytest.mark.respx(base_url=DOCLING_BASE)
async def test_convert_task_failure(
    respx_mock: respx.MockRouter, client: DoclingClient
) -> None:
    task_id = "task-003"
    respx_mock.post("/v1/convert/file/async").mock(
        return_value=httpx.Response(200, json={"task_id": task_id})
    )
    respx_mock.get(f"/v1/status/poll/{task_id}").mock(
        return_value=httpx.Response(
            200, json={"task_status": "failure", "error_message": "Bad PDF"}
        )
    )
    with pytest.raises(RuntimeError, match="failed"):
        await client.convert(b"bad", "bad.pdf", use_vlm=False, poll_interval=0.0)


@pytest.mark.respx(base_url=DOCLING_BASE)
async def test_vlm_convert_limits_tokens_with_max_completion_tokens(
    respx_mock: respx.MockRouter,
) -> None:
    """Every VLM engine sends max_completion_tokens and never max_tokens (#603).

    Current OpenAI models reject max_tokens; docling drops its own max_tokens
    only when the engine params carry max_completion_tokens.
    """
    client = DoclingClient(
        http_client=httpx.AsyncClient(base_url=DOCLING_BASE, timeout=30.0),
        vlm_api_url="http://vlm",
        vlm_api_key="key123",
        vlm_model="gpt-6-luna",
    )
    task_id = "task-vlm"
    submit = respx_mock.post("/v1/convert/source/async").mock(
        return_value=httpx.Response(200, json={"task_id": task_id})
    )
    respx_mock.get(f"/v1/status/poll/{task_id}").mock(
        return_value=httpx.Response(200, json={"task_status": "success"})
    )
    respx_mock.get(f"/v1/result/{task_id}").mock(
        return_value=httpx.Response(200, json={"document": {"md_content": "# T"}})
    )
    await client.convert(b"%PDF-1.4 fake", "paper.pdf", use_vlm=True, poll_interval=0.0)

    options = json.loads(submit.calls.last.request.content)["options"]
    engines = [
        options["code_formula_custom_config"]["engine_options"],
        options["picture_description_custom_config"]["engine_options"],
    ]
    for engine in engines:
        assert "max_tokens" not in engine["params"]
        assert engine["params"]["max_completion_tokens"] > 0
        assert engine["params"]["model"] == "gpt-6-luna"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, {}), ("", {}), ('{"temperature": 1}', {"temperature": 1})],
)
def test_parse_vlm_params(raw: str | None, expected: dict[str, object]) -> None:
    assert parse_vlm_params(raw) == expected


@pytest.mark.parametrize("raw", ["{not json", "[1, 2]", '"text"'])
def test_parse_vlm_params_rejects_non_objects(raw: str) -> None:
    with pytest.raises(ValueError, match="JSON object"):
        parse_vlm_params(raw)


@pytest.mark.respx(base_url=DOCLING_BASE)
async def test_vlm_convert_merges_operator_params(
    respx_mock: respx.MockRouter,
) -> None:
    """Operator VLM params override the defaults in every engine (#606)."""
    client = DoclingClient(
        http_client=httpx.AsyncClient(base_url=DOCLING_BASE, timeout=30.0),
        vlm_api_url="http://vlm",
        vlm_api_key="key123",
        vlm_model="gpt-6-luna",
        vlm_params={"temperature": 1, "max_completion_tokens": 4096},
    )
    task_id = "task-params"
    submit = respx_mock.post("/v1/convert/source/async").mock(
        return_value=httpx.Response(200, json={"task_id": task_id})
    )
    respx_mock.get(f"/v1/status/poll/{task_id}").mock(
        return_value=httpx.Response(200, json={"task_status": "success"})
    )
    respx_mock.get(f"/v1/result/{task_id}").mock(
        return_value=httpx.Response(200, json={"document": {"md_content": "# T"}})
    )
    await client.convert(b"%PDF-1.4 fake", "paper.pdf", use_vlm=True, poll_interval=0.0)

    options = json.loads(submit.calls.last.request.content)["options"]
    for key in ("code_formula_custom_config", "picture_description_custom_config"):
        params = options[key]["engine_options"]["params"]
        assert params == {
            "model": "gpt-6-luna",
            "max_completion_tokens": 4096,
            "temperature": 1,
        }


def _formula(text: str) -> dict[str, object]:
    return {"label": "formula", "text": text, "orig": "x^2"}


def _picture(description: str | None) -> dict[str, object]:
    if description is None:
        return {"label": "picture"}
    return {"label": "picture", "meta": {"description": {"text": description}}}


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ({}, (0, 0)),
        ({"texts": [{"label": "text", "text": "prose"}]}, (0, 0)),
        ({"texts": [_formula(""), _formula("x^2")]}, (2, 1)),
        ({"texts": [{"label": "code", "text": "  "}]}, (1, 0)),
        ({"pictures": [_picture(None), _picture(""), _picture("A chart")]}, (2, 1)),
        (
            {
                "pictures": [
                    {"annotations": [{"kind": "description", "text": "A plot"}]},
                    {"annotations": [{"kind": "classification"}]},
                ]
            },
            (1, 1),
        ),
    ],
    ids=["empty", "no-enrichable", "formulas", "blank-code", "pictures", "annotations"],
)
def test_enrichment_counts(
    document: dict[str, object], expected: tuple[int, int]
) -> None:
    """Formulas, code and described pictures count; skipped pictures do not."""
    assert _enrichment_counts(document) == expected


def _vlm_client() -> DoclingClient:
    return DoclingClient(
        http_client=httpx.AsyncClient(base_url=DOCLING_BASE, timeout=30.0),
        vlm_api_url="http://vlm",
        vlm_api_key="key123",
        vlm_model="gpt-6-luna",
    )


def _mock_vlm_result(respx_mock: respx.MockRouter, document: dict[str, object]) -> None:
    task_id = "task-outcome"
    respx_mock.post("/v1/convert/source/async").mock(
        return_value=httpx.Response(200, json={"task_id": task_id})
    )
    respx_mock.get(f"/v1/status/poll/{task_id}").mock(
        return_value=httpx.Response(200, json={"task_status": "success"})
    )
    respx_mock.get(f"/v1/result/{task_id}").mock(
        return_value=httpx.Response(200, json={"document": document})
    )


@pytest.mark.parametrize(
    ("json_content", "vlm_used", "reason"),
    [
        ({"texts": [_formula(""), _formula("x^2")]}, True, None),
        ({"texts": [{"label": "text", "text": "prose"}]}, True, None),
        (None, True, None),
    ],
    ids=["some-enriched", "nothing-to-enrich", "no-json"],
)
async def test_vlm_outcome_is_read_from_the_document(
    respx_mock: respx.MockRouter,
    json_content: dict[str, object] | None,
    vlm_used: bool,
    reason: str | None,
) -> None:
    """vlm_used reflects what the VLM returned, not the configuration (#604)."""
    document: dict[str, object] = {"md_content": "# T &amp; U"}
    if json_content is not None:
        document["json_content"] = json_content
    _mock_vlm_result(respx_mock, document)

    outcome = await _vlm_client().convert_outcome(
        b"%PDF-1.4 fake", "paper.pdf", use_vlm=True, poll_interval=0.0
    )

    assert outcome == Conversion("# T & U", vlm_used=vlm_used, vlm_skip_reason=reason)
    assert outcome.md_name("p") == ("p_vlm.md" if vlm_used else "p.md")


async def test_failed_enrichment_returns_a_standard_conversion(
    respx_mock: respx.MockRouter,
) -> None:
    """Every enrichment empty: the PDF is converted again without VLM (#604).

    A failed request empties a code block too, so the VLM Markdown is not a
    standard conversion and is not returned.
    """
    _mock_vlm_result(
        respx_mock,
        {
            "md_content": "# T",
            "json_content": {"texts": [_formula(""), {"label": "code", "text": ""}]},
        },
    )
    standard = respx_mock.post("/v1/convert/file/async").mock(
        return_value=httpx.Response(200, json={"task_id": "task-std"})
    )
    respx_mock.get("/v1/status/poll/task-std").mock(
        return_value=httpx.Response(200, json={"task_status": "success"})
    )
    respx_mock.get("/v1/result/task-std").mock(
        return_value=httpx.Response(
            200, json={"document": {"md_content": "# T\n\n```\nprint(1)\n```"}}
        )
    )

    outcome = await _vlm_client().convert_outcome(
        b"%PDF-1.4 fake", "paper.pdf", use_vlm=True, poll_interval=0.0
    )

    assert standard.called
    assert outcome == Conversion(
        "# T\n\n```\nprint(1)\n```",
        vlm_used=False,
        vlm_skip_reason="vlm_enrichment_failed",
    )
    assert outcome.md_name("p") == "p.md"


async def test_vlm_conversion_asks_for_the_json_document(
    respx_mock: respx.MockRouter,
) -> None:
    """The VLM request asks for the JSON the outcome is read from."""
    _mock_vlm_result(respx_mock, {"md_content": "# T"})
    await _vlm_client().convert(
        b"%PDF-1.4 fake", "p.pdf", use_vlm=True, poll_interval=0
    )
    submit = respx_mock.calls[0].request
    assert json.loads(submit.content)["options"]["to_formats"] == ["md", "json"]


async def test_standard_conversion_reports_the_skip_reason(
    client: DoclingClient, respx_mock: respx.MockRouter
) -> None:
    """A VLM request without VLM configured converts plainly and says why."""
    task_id = "task-plain"
    respx_mock.post("/v1/convert/file/async").mock(
        return_value=httpx.Response(200, json={"task_id": task_id})
    )
    respx_mock.get(f"/v1/status/poll/{task_id}").mock(
        return_value=httpx.Response(200, json={"task_status": "success"})
    )
    respx_mock.get(f"/v1/result/{task_id}").mock(
        return_value=httpx.Response(200, json={"document": {"md_content": "# P"}})
    )
    outcome = await client.convert_outcome(
        b"%PDF", "p.pdf", use_vlm=True, poll_interval=0.0
    )
    assert outcome.report() == {
        "vlm_used": False,
        "vlm_skip_reason": "vlm_api_url_not_configured",
    }
