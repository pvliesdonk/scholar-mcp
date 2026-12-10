import asyncio
import json
import logging

import httpx
import pytest
import respx

from scholar_mcp import _rate_limiter
from scholar_mcp._rate_limiter import RateLimitedError
from scholar_mcp._s2_client import (
    FIELD_SETS,
    KEEPALIVE_INTERVAL_SECONDS,
    KEEPALIVE_PAPER_ID,
    KEEPALIVE_RETRY_INTERVAL_SECONDS,
    S2Client,
    S2KeyStatus,
    format_s2_error,
    log_s2_error,
    run_keepalive,
    s2_error_payload,
    s2_paper_id,
)

S2_BASE = "https://api.semanticscholar.org/graph/v1"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> S2Client:
    # Keepalive tests replace asyncio.sleep without advancing the loop clock.
    # Cooldown timing is covered in test_rate_limiter.py instead.
    monkeypatch.setattr(_rate_limiter, "_S2_BASE_DELAY_S", 0.0)
    return S2Client(api_key=None, delay=0.0)


async def test_default_spacing_is_same_with_and_without_key() -> None:
    keyed = S2Client(api_key="test-key")
    anonymous = S2Client(api_key=None)
    try:
        assert keyed.limiter.delay == 1.1
        assert anonymous.limiter.delay == 1.1
    finally:
        await keyed.aclose()
        await anonymous.aclose()


@pytest.mark.respx(base_url=S2_BASE)
async def test_graph_429_cools_recommendations_endpoint(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_rate_limiter, "_S2_BASE_DELAY_S", 0.04)
    client = S2Client(api_key="test-key", delay=0.0)
    respx_mock.get("/paper/abc123").mock(return_value=httpx.Response(429))
    respx_mock.post("https://api.semanticscholar.org/recommendations/v1/papers").mock(
        return_value=httpx.Response(200, json={"recommendedPapers": []})
    )
    recommend = respx_mock.routes[-1]
    try:
        with pytest.raises(RateLimitedError):
            await client.get_paper("abc123", retry=False)

        # One try refuses during the shared cooldown without a request (#940)...
        with pytest.raises(RateLimitedError):
            await client.recommend(["abc123"], fields="title", retry=False)
        assert not recommend.called

        # ...and a retrying call waits it out.
        started = asyncio.get_running_loop().time()
        assert await client.recommend(["abc123"], fields="title") == []
        assert asyncio.get_running_loop().time() - started >= 0.03
    finally:
        await client.aclose()


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper(respx_mock: respx.MockRouter, client: S2Client) -> None:
    respx_mock.get("/paper/abc123").mock(
        return_value=httpx.Response(
            200, json={"paperId": "abc123", "title": "Test Paper", "year": 2024}
        )
    )
    result = await client.get_paper("abc123")
    assert result["paperId"] == "abc123"
    assert result["title"] == "Test Paper"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_not_found(
    respx_mock: respx.MockRouter, client: S2Client
) -> None:
    respx_mock.get("/paper/missing").mock(return_value=httpx.Response(404))
    with pytest.raises(httpx.HTTPStatusError):
        await client.get_paper("missing")


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers(respx_mock: respx.MockRouter, client: S2Client) -> None:
    respx_mock.get("/paper/search").mock(
        return_value=httpx.Response(
            200, json={"data": [{"paperId": "p1", "title": "Result 1"}], "total": 1}
        )
    )
    result = await client.search_papers(
        "machine learning", fields="compact", limit=10, offset=0
    )
    assert result["total"] == 1
    assert result["data"][0]["paperId"] == "p1"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations(respx_mock: respx.MockRouter, client: S2Client) -> None:
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200, json={"data": [{"citingPaper": {"paperId": "c1", "title": "Citer"}}]}
        )
    )
    result = await client.get_citations("p1", fields="compact", limit=10, offset=0)
    assert result["data"][0]["citingPaper"]["paperId"] == "c1"


@pytest.mark.respx(base_url=S2_BASE)
async def test_batch_resolve(respx_mock: respx.MockRouter, client: S2Client) -> None:
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200, json=[{"paperId": "p1", "title": "Paper 1"}, None]
        )
    )
    result = await client.batch_resolve(["p1", "unknown"], fields="standard")
    first = result[0]
    assert first is not None
    assert first["paperId"] == "p1"
    assert result[1] is None


# ---------------------------------------------------------------------------
# #816: an arXiv DataCite DOI is sent as ARXIV:<id>, which S2 always resolves
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("identifier", "sent"),
    [
        ("10.48550/arXiv.1810.04805", "ARXIV:1810.04805"),
        ("DOI:10.48550/arXiv.1810.04805", "ARXIV:1810.04805"),
        ("doi:10.48550/ARXIV.1810.04805", "ARXIV:1810.04805"),
        ("https://doi.org/10.48550/arXiv.2402.03300v2", "ARXIV:2402.03300"),
        ("10.48550/arXiv.hep-th/9711200", "ARXIV:hep-th/9711200"),
        ("10.18653/v1/N19-1423", "10.18653/v1/N19-1423"),
        ("DOI:10.18653/v1/N19-1423", "DOI:10.18653/v1/N19-1423"),
        ("ARXIV:1810.04805", "ARXIV:1810.04805"),
        (
            "649def34f8be52c8b66281af98ae884c09aef38b",
            "649def34f8be52c8b66281af98ae884c09aef38b",
        ),
        ("CorpusId:52967399", "CorpusId:52967399"),
    ],
    ids=[
        "bare",
        "doi-prefix",
        "any-case",
        "resolver-url-and-version",
        "old-scheme",
        "publisher-doi",
        "publisher-doi-prefixed",
        "arxiv-id",
        "s2-id",
        "corpus-id",
    ],
)
def test_s2_paper_id_maps_only_an_arxiv_datacite_doi(
    identifier: str, sent: str
) -> None:
    assert s2_paper_id(identifier) == sent


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_sends_an_arxiv_doi_as_its_arxiv_id(
    respx_mock: respx.MockRouter, client: S2Client
) -> None:
    """S2's record for BERT holds the ACL DOI, not the DataCite one (#816)."""
    route = respx_mock.get("/paper/ARXIV:1810.04805").mock(
        return_value=httpx.Response(200, json={"paperId": "df2b", "title": "BERT"})
    )
    result = await client.get_paper("10.48550/arXiv.1810.04805")
    assert route.called
    assert result["paperId"] == "df2b"


@pytest.mark.respx(base_url=S2_BASE)
async def test_graph_pages_send_an_arxiv_doi_as_its_arxiv_id(
    respx_mock: respx.MockRouter, client: S2Client
) -> None:
    citations = respx_mock.get("/paper/ARXIV:1810.04805/citations").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    references = respx_mock.get("/paper/ARXIV:1810.04805/references").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    doi = "10.48550/arXiv.1810.04805"
    await client.get_citations(doi, fields="compact", limit=10, offset=0)
    await client.get_references(doi, fields="compact", limit=10, offset=0)
    assert citations.called
    assert references.called


@pytest.mark.respx(base_url=S2_BASE)
async def test_batch_resolve_sends_an_arxiv_doi_as_its_arxiv_id(
    respx_mock: respx.MockRouter, client: S2Client
) -> None:
    """Only the DataCite DOI is rewritten, and the answer keeps its position."""
    route = respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(200, json=[{"paperId": "p1"}, {"paperId": "df2b"}])
    )
    result = await client.batch_resolve(
        ["DOI:10.1/x", "DOI:10.48550/arXiv.1810.04805"], fields="compact"
    )
    sent = json.loads(route.calls.last.request.content)["ids"]
    assert sent == ["DOI:10.1/x", "ARXIV:1810.04805"]
    assert [r["paperId"] for r in result if r] == ["p1", "df2b"]


def test_field_sets_exist() -> None:
    for preset in ("compact", "standard", "full"):
        assert preset in FIELD_SETS
        assert "title" in FIELD_SETS[preset]


def _make_error(status_code: int, text: str = "boom") -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://api.semanticscholar.org/graph/v1/paper/x")
    response = httpx.Response(status_code, text=text, request=request)
    return httpx.HTTPStatusError(
        f"{status_code} error", request=request, response=response
    )


def test_log_s2_error_403_logs_key_forbidden(caplog: pytest.LogCaptureFixture) -> None:
    exc = _make_error(403, text='{"message":"Forbidden"}')
    with caplog.at_level(logging.WARNING, logger="scholar_mcp._s2_client"):
        log_s2_error(exc)
    assert "s2_key_forbidden" in caplog.text
    assert '{"message":"Forbidden"}' in caplog.text


def test_log_s2_error_404_is_info_not_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A paper S2 lacks is the caller's to act on, not an operator's."""
    with caplog.at_level(logging.INFO, logger="scholar_mcp._s2_client"):
        log_s2_error(_make_error(404))
    (record,) = caplog.records
    assert record.levelno == logging.INFO
    assert record.msg.startswith("s2_not_found ")


def test_log_s2_error_non_403_logs_upstream_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    exc = _make_error(500, text="Internal Server Error")
    with caplog.at_level(logging.WARNING, logger="scholar_mcp._s2_client"):
        log_s2_error(exc)
    assert "s2_upstream_error" in caplog.text
    assert "s2_key_forbidden" not in caplog.text
    assert "Internal Server Error" in caplog.text


def test_format_s2_error_returns_generic_detail_and_status() -> None:
    exc = _make_error(403, text='{"message":"Forbidden"}')
    result = json.loads(format_s2_error(exc))
    assert result["error"] == "upstream_error"
    assert result["status"] == 403
    assert "Forbidden" not in result["detail"]
    assert "message" not in result["detail"]


def test_format_s2_error_non_403_status_preserved() -> None:
    exc = _make_error(500, text="Internal Server Error")
    result = json.loads(format_s2_error(exc))
    assert result["error"] == "upstream_error"
    assert result["status"] == 500
    assert "Internal Server Error" not in result["detail"]


@pytest.mark.parametrize(
    ("status", "error", "retryable"),
    [
        (404, "not_found", False),
        (429, "rate_limited", True),
        (500, "upstream_error", True),
        (503, "upstream_error", True),
        (403, "upstream_error", False),
        (401, "upstream_error", False),
        (400, "upstream_error", False),
    ],
)
def test_s2_error_payload_says_whether_to_retry(
    status: int, error: str, retryable: bool
) -> None:
    """#954: every S2 failure says whether retrying can help."""
    payload = s2_error_payload(_make_error(status, text="upstream body"))
    assert payload["error"] == error
    assert payload["retryable"] is retryable
    assert payload["status"] == status
    assert payload["source"] == "s2"
    assert "upstream body" not in payload["detail"]


def test_s2_error_payload_detail_says_what_to_do() -> None:
    not_held = s2_error_payload(_make_error(404))["detail"]
    assert "will not help" in not_held
    assert "get_paper" in not_held
    assert "retry" in s2_error_payload(_make_error(502))["detail"]
    assert "operator" in s2_error_payload(_make_error(403))["detail"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_run_keepalive_calls_immediately_then_on_interval(
    respx_mock: respx.MockRouter,
    client: S2Client,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """First call happens before any sleep; loop continues after success."""
    route = respx_mock.get(f"/paper/{KEEPALIVE_PAPER_ID}").mock(
        return_value=httpx.Response(200, json={"paperId": "x"})
    )
    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        if len(sleep_calls) >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr("scholar_mcp._s2_client.asyncio.sleep", fake_sleep)
    with (
        caplog.at_level(logging.DEBUG, logger="scholar_mcp._s2_client"),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_keepalive(client)

    assert route.call_count == 2
    assert sleep_calls == [KEEPALIVE_INTERVAL_SECONDS, KEEPALIVE_INTERVAL_SECONDS]
    assert "s2_keepalive_ok" in caplog.text


@pytest.mark.respx(base_url=S2_BASE)
async def test_run_keepalive_403_logs_and_continues(
    respx_mock: respx.MockRouter,
    client: S2Client,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 403 mid-loop logs s2_keepalive_key_forbidden but does not kill the loop."""
    route = respx_mock.get(f"/paper/{KEEPALIVE_PAPER_ID}").mock(
        side_effect=[
            httpx.Response(403, json={"message": "Forbidden"}),
            httpx.Response(200, json={"paperId": "x"}),
        ]
    )
    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        if len(sleep_calls) >= 1:
            raise asyncio.CancelledError

    monkeypatch.setattr("scholar_mcp._s2_client.asyncio.sleep", fake_sleep)
    with (
        caplog.at_level(logging.DEBUG, logger="scholar_mcp._s2_client"),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_keepalive(client)

    assert route.call_count == 1
    assert "s2_keepalive_key_forbidden" in caplog.text


@pytest.mark.respx(base_url=S2_BASE)
async def test_run_keepalive_other_failure_logs_warning_and_continues(
    respx_mock: respx.MockRouter,
    client: S2Client,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-403 failure logs s2_keepalive_failed but does not kill the loop."""
    route = respx_mock.get(f"/paper/{KEEPALIVE_PAPER_ID}").mock(
        return_value=httpx.Response(500, text="boom")
    )
    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        if len(sleep_calls) >= 1:
            raise asyncio.CancelledError

    monkeypatch.setattr("scholar_mcp._s2_client.asyncio.sleep", fake_sleep)
    with (
        caplog.at_level(logging.DEBUG, logger="scholar_mcp._s2_client"),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_keepalive(client)

    assert route.call_count == 1
    assert "s2_keepalive_failed" in caplog.text


@pytest.mark.respx(base_url=S2_BASE)
async def test_run_keepalive_rate_limited_logs_and_continues(
    respx_mock: respx.MockRouter,
    client: S2Client,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 429 (RateLimitedError, since get_paper is called with retry=False)
    logs s2_keepalive_rate_limited but does not kill the loop."""
    route = respx_mock.get(f"/paper/{KEEPALIVE_PAPER_ID}").mock(
        return_value=httpx.Response(429, text="slow down")
    )
    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        if len(sleep_calls) >= 1:
            raise asyncio.CancelledError

    monkeypatch.setattr("scholar_mcp._s2_client.asyncio.sleep", fake_sleep)
    with (
        caplog.at_level(logging.DEBUG, logger="scholar_mcp._s2_client"),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_keepalive(client)

    assert route.call_count == 1
    assert "s2_keepalive_rate_limited" in caplog.text


@pytest.mark.respx(base_url=S2_BASE)
async def test_run_keepalive_network_error_logs_and_continues(
    respx_mock: respx.MockRouter,
    client: S2Client,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A network-level failure (httpx.HTTPError, not HTTPStatusError) logs
    s2_keepalive_failed status=network_error but does not kill the loop."""
    route = respx_mock.get(f"/paper/{KEEPALIVE_PAPER_ID}").mock(
        side_effect=httpx.ConnectError("connection refused")
    )
    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        if len(sleep_calls) >= 1:
            raise asyncio.CancelledError

    monkeypatch.setattr("scholar_mcp._s2_client.asyncio.sleep", fake_sleep)
    with (
        caplog.at_level(logging.DEBUG, logger="scholar_mcp._s2_client"),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_keepalive(client)

    assert route.call_count == 1
    assert "s2_keepalive_failed status=network_error" in caplog.text


# --- A refused ping costs a retry interval, not the whole cycle (#368) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_run_keepalive_retries_soon_after_a_refused_ping(
    respx_mock: respx.MockRouter,
    client: S2Client,
    caplog: pytest.LogCaptureFixture,  # noqa: ARG001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 429 sleeps the short retry interval, not the full 7-day cycle."""
    respx_mock.get(f"/paper/{KEEPALIVE_PAPER_ID}").mock(
        return_value=httpx.Response(429, text="slow down")
    )
    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        if len(sleep_calls) >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr("scholar_mcp._s2_client.asyncio.sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await run_keepalive(client)

    assert sleep_calls == [
        KEEPALIVE_RETRY_INTERVAL_SECONDS,
        KEEPALIVE_RETRY_INTERVAL_SECONDS,
    ]


@pytest.mark.respx(base_url=S2_BASE)
async def test_run_keepalive_returns_to_full_interval_after_recovery(
    respx_mock: respx.MockRouter,
    client: S2Client,
    caplog: pytest.LogCaptureFixture,  # noqa: ARG001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once a ping lands, the loop goes back to the full cycle."""
    respx_mock.get(f"/paper/{KEEPALIVE_PAPER_ID}").mock(
        side_effect=[
            httpx.Response(429, text="slow down"),
            httpx.Response(200, json={"paperId": "x"}),
        ]
    )
    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        if len(sleep_calls) >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr("scholar_mcp._s2_client.asyncio.sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await run_keepalive(client)

    assert sleep_calls == [
        KEEPALIVE_RETRY_INTERVAL_SECONDS,
        KEEPALIVE_INTERVAL_SECONDS,
    ]


# --- What S2 shows about the key is readable, not only loggable (#229, #882) ---


def test_key_status_is_unknown_until_s2_answers() -> None:
    """A configured key S2 has not yet answered for is unknown, never accepted.

    The window matters: the keepalive pings on startup, so anything reading
    this in the first moments of a process must not be told the key works.
    """
    status = S2KeyStatus()
    status.bind(configured=True)
    assert status.as_dict()["key_status"] == "unknown"


def test_key_status_reports_not_configured_without_a_key() -> None:
    """No key is a deployment choice, not a fault: the anonymous tier works."""
    status = S2KeyStatus()
    status.bind(configured=False)
    status.observe(200)
    payload = status.as_dict()
    assert payload["key_status"] == "not_configured"
    assert payload["key_configured"] is False


def test_key_status_payload_says_only_what_the_key_shows() -> None:
    """No failure streak and no throttling field beside the verdict (#882)."""
    assert set(S2KeyStatus().as_dict()) == {
        "key_configured",
        "key_status",
        "last_accepted",
        "last_rejected",
    }


@pytest.mark.parametrize("code", [200, 400, 404])
def test_key_status_counts_any_answer_as_accepted(code: int) -> None:
    """S2 answered a request carrying the key, so it accepted the key.

    A 404 for an unknown paper or a 400 for a bad parameter is still an
    answer: S2 rejects an invalid key with 403 before it looks at the request.
    """
    status = S2KeyStatus()
    status.bind(configured=True)
    status.observe(code)
    payload = status.as_dict()
    assert payload["key_status"] == "accepted"
    assert payload["last_accepted"] is not None


def test_key_status_reports_a_403_as_rejected() -> None:
    status = S2KeyStatus()
    status.bind(configured=True)
    status.observe(403)
    payload = status.as_dict()
    assert payload["key_status"] == "rejected"
    assert payload["last_rejected"] is not None


@pytest.mark.parametrize("code", [429, 500, 503])
def test_key_status_ignores_throttling_and_server_errors(code: int) -> None:
    """A 429 or a 5xx says nothing about the key, so the verdict stands (#882)."""
    status = S2KeyStatus()
    status.bind(configured=True)
    status.observe(code)
    assert status.as_dict()["key_status"] == "unknown"

    status.observe(200)
    status.observe(code)
    assert status.as_dict()["key_status"] == "accepted"

    status.observe(403)
    status.observe(code)
    assert status.as_dict()["key_status"] == "rejected"


def test_key_status_follows_the_latest_answer() -> None:
    """A rejected key S2 accepts again reports accepted, and keeps the history."""
    status = S2KeyStatus()
    status.bind(configured=True)
    status.observe(403)
    status.observe(200)
    payload = status.as_dict()
    assert payload["key_status"] == "accepted"
    assert payload["last_rejected"] is not None, "the rejection stays visible"


def test_binding_a_key_starts_a_fresh_record() -> None:
    """A new client's key owes nothing to the verdict on the previous one."""
    status = S2KeyStatus()
    status.bind(configured=True)
    status.observe(403)
    status.bind(configured=True)
    payload = status.as_dict()
    assert payload["key_status"] == "unknown"
    assert payload["last_rejected"] is None


@pytest.mark.respx(base_url=S2_BASE)
async def test_a_throttled_ping_then_a_tool_answer_reports_the_key_accepted(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The #882 sequence: a 429 on the startup ping, then a tool's 404.

    The 429 must not report the key as broken, and the tool call S2 answered
    must count, though it came from a tool rather than the keepalive.
    """
    monkeypatch.setattr(_rate_limiter, "_S2_BASE_DELAY_S", 0.0)
    status = S2KeyStatus()
    keyed = S2Client(api_key="test-key", delay=0.0, key_status=status)
    respx_mock.get(f"/paper/{KEEPALIVE_PAPER_ID}").mock(
        return_value=httpx.Response(429, text="slow down")
    )
    respx_mock.get("/paper/unknown-id").mock(
        return_value=httpx.Response(404, json={"error": "Paper not found"})
    )
    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        raise asyncio.CancelledError

    monkeypatch.setattr("scholar_mcp._s2_client.asyncio.sleep", fake_sleep)
    try:
        with pytest.raises(asyncio.CancelledError):
            await run_keepalive(keyed)
        assert status.as_dict()["key_status"] == "unknown"

        with pytest.raises(httpx.HTTPStatusError):
            await keyed.get_paper("unknown-id", retry=False)
        assert status.as_dict()["key_status"] == "accepted"
    finally:
        await keyed.aclose()


@pytest.mark.respx(base_url=S2_BASE)
async def test_a_tool_403_reports_the_key_rejected(
    respx_mock: respx.MockRouter,
) -> None:
    """Every request carrying the key reports what S2 made of it."""
    status = S2KeyStatus()
    keyed = S2Client(api_key="test-key", delay=0.0, key_status=status)
    respx_mock.post("https://api.semanticscholar.org/recommendations/v1/papers").mock(
        return_value=httpx.Response(403, json={"message": "Forbidden"})
    )
    try:
        with pytest.raises(httpx.HTTPStatusError):
            await keyed.recommend(["abc"], fields="paperId", retry=False)
        assert status.as_dict()["key_status"] == "rejected"
    finally:
        await keyed.aclose()


@pytest.mark.respx(base_url=S2_BASE)
async def test_an_anonymous_client_reports_nothing_about_a_key(
    respx_mock: respx.MockRouter,
) -> None:
    """Without a key there is no key for an answer to vouch for."""
    status = S2KeyStatus()
    anonymous = S2Client(api_key=None, delay=0.0, key_status=status)
    respx_mock.get("/paper/abc").mock(
        return_value=httpx.Response(200, json={"paperId": "abc"})
    )
    try:
        await anonymous.get_paper("abc", retry=False)
        payload = status.as_dict()
        assert payload["key_status"] == "not_configured"
        assert payload["last_accepted"] is None
    finally:
        await anonymous.aclose()


@pytest.mark.respx(base_url=S2_BASE)
async def test_run_keepalive_treats_a_404_as_an_answer(
    respx_mock: respx.MockRouter, client: S2Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S2 answered, so the key had its activity: wait out the full cycle."""
    respx_mock.get(f"/paper/{KEEPALIVE_PAPER_ID}").mock(
        return_value=httpx.Response(404, json={"error": "Paper not found"})
    )
    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        raise asyncio.CancelledError

    monkeypatch.setattr("scholar_mcp._s2_client.asyncio.sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await run_keepalive(client)

    assert sleep_calls == [KEEPALIVE_INTERVAL_SECONDS]


# ---------------------------------------------------------------------------
# #729: a batch none of whose ids S2 knows
# ---------------------------------------------------------------------------


@pytest.mark.respx(base_url=S2_BASE)
async def test_batch_of_only_unknown_ids_gives_none_each(
    client: S2Client, respx_mock: respx.MockRouter
) -> None:
    """S2 answers it with 400 "No valid paper ids given", not with nulls."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(400, json={"error": "No valid paper ids given"})
    )
    result = await client.batch_resolve(
        ["DOI:10.1038/nature14539", "DOI:10.0/none"], fields="title"
    )
    assert result == [None, None]


@pytest.mark.respx(base_url=S2_BASE)
async def test_batch_other_bad_request_still_raises(
    client: S2Client, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(400, json={"error": "Unrecognized field: x"})
    )
    with pytest.raises(httpx.HTTPStatusError):
        await client.batch_resolve(["DOI:10.1/x"], fields="x")
