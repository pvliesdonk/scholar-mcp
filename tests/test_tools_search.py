"""Tests for search_papers, get_paper, get_author tools."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qsl

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import Jobs, register_job_tools
from mcp.types import TextContent

from scholar_mcp._record_types import PaperRecord
from scholar_mcp._tools_search import (
    _bulk_phrase_hint,
    _long_query_hint,
    register_search_tools,
)
from scholar_mcp.domain import Service
from tests.conftest import PlainClient, tasks_server
from tests.fixtures.jobs import config_of
from tests.fixtures.openalex_works import (
    ATTENTION_DOI,
    NATURE_DOI,
    attention_work,
    attention_work_url,
    nature_work,
    nature_work_url,
)
from tests.fixtures.routes import s2_first

S2_BASE = "https://api.semanticscholar.org/graph/v1"


@pytest.fixture
def mcp(service: Service, slow_jobs: Jobs) -> FastMCP:
    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_search_tools(app, slow_jobs)
    return app


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_returns_results(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/paper/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "paperId": "p1",
                        "title": "Attention is All You Need",
                        "year": 2017,
                        "venue": "NeurIPS",
                        "citationCount": 50000,
                    }
                ],
                "total": 1,
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_papers", {"query": "attention transformer"}
        )
    data = json.loads(result.content[0].text)
    assert data["total"] == 1
    assert data["data"][0]["paperId"] == "p1"


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_sends_no_sort(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """Relevance search takes no sort, so none is sent or offered (#831)."""
    route = respx_mock.get("/paper/search").mock(
        return_value=httpx.Response(200, json={"data": [], "total": 0})
    )
    async with Client(mcp) as client:
        await client.call_tool("search_papers", {"query": "sbom", "min_citations": 10})
        tools = {tool.name: tool for tool in await client.list_tools()}
    params = dict(parse_qsl(route.calls.last.request.url.query.decode()))
    assert "sort" not in params
    assert params["minCitationCount"] == "10"
    assert "sort" not in tools["search_papers"].input_schema["properties"]


# Continuation tokens are opaque strings; named so the asserts read as such.
_FIRST_CONTINUATION = "TOKEN1"
_PAGE_TWO = "PAGE2"


def _bulk_papers(count: int) -> list[dict[str, Any]]:
    """Return *count* minimal bulk-search papers, ``b0`` upward."""
    return [{"paperId": f"b{i}", "citationCount": count - i} for i in range(count)]


@pytest.mark.respx(base_url=S2_BASE)
@pytest.mark.parametrize(
    ("sort", "sent"),
    [("citations", "citationCount:desc"), ("newest", "publicationDate:desc")],
)
async def test_search_papers_bulk_sends_sort_and_filters(
    respx_mock: respx.MockRouter, mcp: FastMCP, sort: str, sent: str
) -> None:
    """The order, the filters and the continuation token reach bulk search (#831)."""
    route = respx_mock.get("/paper/search/bulk").mock(
        return_value=httpx.Response(200, json={"data": [], "total": 0})
    )
    async with Client(mcp) as client:
        await client.call_tool(
            "search_papers_bulk",
            {
                "query": '"software bill of materials"',
                "sort": sort,
                "year_start": 2020,
                "min_citations": 5,
                "token": _FIRST_CONTINUATION,
            },
        )
    params = dict(parse_qsl(route.calls.last.request.url.query.decode()))
    assert params["query"] == '"software bill of materials"'
    assert params["sort"] == sent
    assert params["year"] == "2020-"
    assert params["minCitationCount"] == "5"
    assert params["token"] == _FIRST_CONTINUATION
    assert "limit" not in params


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_bulk_unsorted_sends_no_sort(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """``sort="none"`` leaves S2's default paperId order, the one stable under paging."""
    route = respx_mock.get("/paper/search/bulk").mock(
        return_value=httpx.Response(200, json={"data": [], "total": 0})
    )
    async with Client(mcp) as client:
        await client.call_tool("search_papers_bulk", {"query": "sbom", "sort": "none"})
    params = dict(parse_qsl(route.calls.last.request.url.query.decode()))
    assert "sort" not in params


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_bulk_never_asks_for_tldr(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """Bulk search rejects ``tldr`` with a 400, so no field set offered asks for it."""
    route = respx_mock.get("/paper/search/bulk").mock(
        return_value=httpx.Response(200, json={"data": [], "total": 0})
    )
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        offered = tools["search_papers_bulk"].input_schema["properties"]["fields"]
        for preset in offered["enum"]:
            await client.call_tool(
                "search_papers_bulk", {"query": "sbom", "fields": preset}
            )
    assert set(offered["enum"]) == {"compact", "standard"}
    for call in route.calls:
        params = dict(parse_qsl(call.request.url.query.decode()))
        assert "tldr" not in params["fields"].split(",")


@pytest.mark.respx(base_url=S2_BASE)
@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"limit": 20}, ("b0", 20, 20, None)),
        ({"limit": 20, "offset": 40}, ("b40", 20, 60, None)),
        ({"limit": 50, "offset": 980}, ("b980", 20, None, "NEXT")),
        ({"limit": 5000}, ("b0", 1000, None, "NEXT")),
    ],
    ids=["first-slice", "middle-slice", "page-end", "capped"],
)
async def test_search_papers_bulk_pages_through_the_answer(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
    arguments: dict[str, int],
    expected: tuple[str, int, int | None, str | None],
) -> None:
    """A call returns its slice of S2's 1,000 papers, then hands on the token (#831)."""
    respx_mock.get("/paper/search/bulk").mock(
        return_value=httpx.Response(
            200, json={"data": _bulk_papers(1000), "total": 21316, "token": "NEXT"}
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_papers_bulk", {"query": "privacy", **arguments}
        )
    data = json.loads(result.content[0].text)
    first, count, next_offset, token = expected
    assert data["data"][0]["paperId"] == first
    assert len(data["data"]) == count
    assert data["total"] == 21316
    assert data.get("next_offset") == next_offset
    assert data.get("token") == token


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_bulk_keeps_the_token_while_slicing_its_page(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """Slicing a page read with a token hands that token back with next_offset.

    Without it, the next call (``offset`` alone) would read the first 1,000
    matches again instead of the page the token named.
    """
    route = respx_mock.get("/paper/search/bulk").mock(
        return_value=httpx.Response(
            200, json={"data": _bulk_papers(1000), "total": 5000, "token": "PAGE3"}
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_papers_bulk",
            {"query": "privacy budget", "token": _PAGE_TWO, "offset": 20},
        )
    data = json.loads(result.content[0].text)
    params = dict(parse_qsl(route.calls.last.request.url.query.decode()))
    assert params["token"] == _PAGE_TWO
    assert data["data"][0]["paperId"] == "b20"
    assert data["next_offset"] == 40
    assert data["token"] == _PAGE_TWO
    assert "hint" not in data, "a continuation repeats a query already hinted"


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_bulk_hints_only_on_the_first_page(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A page turned by offset alone continues the hinted query: no hint."""
    respx_mock.get("/paper/search/bulk").mock(
        return_value=httpx.Response(
            200, json={"data": _bulk_papers(1000), "total": 5000}
        )
    )
    async with Client(mcp) as client:
        first = await client.call_tool(
            "search_papers_bulk", {"query": "privacy budget"}
        )
        later = await client.call_tool(
            "search_papers_bulk", {"query": "privacy budget", "offset": 20}
        )
    assert "hint" in json.loads(first.content[0].text)
    assert "hint" not in json.loads(later.content[0].text)


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_bulk_hints_on_a_first_unquoted_call(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """The phrase hint reaches the result of a first call with a loose query."""
    respx_mock.get("/paper/search/bulk").mock(
        return_value=httpx.Response(200, json={"data": [], "total": 1257})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_papers_bulk", {"query": "software bill of materials"}
        )
    assert "quoted as a phrase" in json.loads(result.content[0].text)["hint"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_bulk_last_page_carries_no_token(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """When S2 sends no token, the last slice says nothing more is there."""
    respx_mock.get("/paper/search/bulk").mock(
        return_value=httpx.Response(200, json={"data": _bulk_papers(30), "total": 30})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_papers_bulk", {"query": "privacy", "limit": 50}
        )
    data = json.loads(result.content[0].text)
    assert len(data["data"]) == 30
    assert "next_offset" not in data
    assert "token" not in data


@pytest.mark.parametrize(
    ("query", "hinted"),
    [
        ("software bill of materials", True),
        ('"software bill of materials"', False),
        ('"large language model" hallucination', False),
        ("sbom", False),
        ("SBOM | CycloneDX", False),
        ("privacy -differential", False),
        ("+privacy budget", False),
        ("(fish ladder) outflow", False),
        ("zero-knowledge proof", True),
    ],
)
def test_bulk_phrase_hint(query: str, hinted: bool) -> None:
    """Only an unquoted query of several words is advised to quote its concept."""
    hint = _bulk_phrase_hint(query)
    assert (hint is not None) == hinted
    if hint:
        assert "search_papers_bulk" in hint


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_bulk_upstream_error_is_a_payload(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """An S2 error reaches the model as the shared upstream-error payload."""
    respx_mock.get("/paper/search/bulk").mock(return_value=httpx.Response(400))
    async with Client(mcp) as client:
        result = await client.call_tool("search_papers_bulk", {"query": "sbom"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["status"] == 400


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_returns_full_metadata(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/paper/abc123").mock(
        return_value=httpx.Response(
            200,
            json={
                "paperId": "abc123",
                "title": "Test Paper",
                "year": 2024,
                "abstract": "An abstract.",
                "citationCount": 42,
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_paper", {"identifier": "abc123"})
    data = json.loads(result.content[0].text)
    assert data["paperId"] == "abc123"


async def test_get_paper_falls_back_to_openalex(mcp: FastMCP, service: Service) -> None:
    """#486: a DOI S2 does not hold returns OpenAlex's record."""
    s2_first(service)
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/DOI:{NATURE_DOI}").mock(
            return_value=httpx.Response(404)
        )
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        crossref = router.get(f"https://api.crossref.org/works/{NATURE_DOI}").mock(
            return_value=httpx.Response(404)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_paper", {"identifier": f"DOI:{NATURE_DOI}"}
            )
    data = json.loads(result.content[0].text)
    assert data["source"] == "openalex"
    assert data["paperId"] is None
    assert data["title"] == "Deep learning"
    assert data["venue"] == "Nature"
    assert data["externalIds"]["DOI"] == NATURE_DOI
    assert data["access_links"]
    # The record carries its DOI, so the CrossRef enrichment runs on it.
    assert crossref.called


async def test_get_paper_doi_unknown_to_openalex_is_not_found(mcp: FastMCP) -> None:
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/DOI:{NATURE_DOI}").mock(
            return_value=httpx.Response(404)
        )
        respx.get(nature_work_url()).mock(return_value=httpx.Response(404))
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_paper", {"identifier": f"DOI:{NATURE_DOI}"}
            )
    data = json.loads(result.content[0].text)
    assert data == {"error": "not_found", "identifier": f"DOI:{NATURE_DOI}"}


async def test_get_paper_openalex_refusal_is_reported(
    mcp: FastMCP,
) -> None:
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/DOI:{NATURE_DOI}").mock(
            return_value=httpx.Response(404)
        )
        # At the HTTP layer, so the test holds whichever client method asks.
        respx.get(f"https://api.openalex.org/works/https://doi.org/{NATURE_DOI}").mock(
            return_value=httpx.Response(429)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_paper", {"identifier": f"DOI:{NATURE_DOI}"}
            )
    data = json.loads(result.content[0].text)
    assert data["error"] == "rate_limited"
    assert data["retryable"] is True
    assert data["identifier"] == f"DOI:{NATURE_DOI}"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_not_found(respx_mock: respx.MockRouter, mcp: FastMCP) -> None:
    respx_mock.get("/paper/missing").mock(return_value=httpx.Response(404))
    async with Client(mcp) as client:
        result = await client.call_tool("get_paper", {"identifier": "missing"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_resolves_an_arxiv_doi_s2_does_not_hold(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """The DataCite DOI finds the paper by its arXiv ID (#816).

    S2's record for BERT holds the ACL DOI, so ``/paper/10.48550/...`` is a
    404 there; only the ``ARXIV:`` route is mocked here.
    """
    s2_first(service)
    respx_mock.get("/paper/ARXIV:1810.04805").mock(
        return_value=httpx.Response(
            200,
            json={
                "paperId": "df2b",
                "title": "BERT",
                "externalIds": {"ArXiv": "1810.04805", "DOI": "10.18653/v1/N19-1423"},
            },
        )
    )
    doi = "10.48550/arXiv.1810.04805"
    async with Client(mcp) as client:
        result = await client.call_tool("get_paper", {"identifier": doi})
    assert json.loads(result.content[0].text)["paperId"] == "df2b"
    assert await service.cache.get_alias(doi) == "df2b"


_ACCESS_LINKS = json.dumps(
    [
        {"label": "Library", "template": "https://resolver.example/link?{openurl}"},
        {"label": "Publisher", "template": "https://doi.org/{doi}"},
    ]
)
_LICENSED: PaperRecord = {
    "paperId": "lic1",
    "title": "Licensed paper",
    "externalIds": {"DOI": "10.1000/xyz"},
}


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_carries_configured_access_links(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """Configured templates come back filled, in order, and are never cached."""
    service.config = dataclasses.replace(service.config, access_links=_ACCESS_LINKS)
    respx_mock.get("/paper/lic1").mock(return_value=httpx.Response(200, json=_LICENSED))
    async with Client(mcp) as client:
        result = await client.call_tool("get_paper", {"identifier": "lic1"})
    data = json.loads(result.content[0].text)
    assert [link["label"] for link in data["access_links"]] == ["Library", "Publisher"]
    assert data["access_links"][0]["url"].startswith(
        "https://resolver.example/link?url_ver=Z39.88-2004"
    )
    assert data["access_links"][1]["url"] == "https://doi.org/10.1000/xyz"
    cached = await service.cache.get_paper("lic1")
    assert cached is not None
    assert "access_links" not in cached


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_access_links_carry_journal_details(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """get_paper asks S2 for journal details, and CrossRef adds the issue."""
    service.config = dataclasses.replace(service.config, access_links=_ACCESS_LINKS)
    s2_route = respx_mock.get("/paper/lic1").mock(
        return_value=httpx.Response(
            200,
            json={
                **_LICENSED,
                "journal": {"name": "J", "volume": "7", "pages": "10 - 20"},
                "publicationVenue": {"name": "J", "issn": "1234-5678"},
            },
        )
    )
    respx_mock.get("https://api.crossref.org/works/10.1000/xyz").mock(
        return_value=httpx.Response(200, json={"message": {"issue": "3"}})
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_paper", {"identifier": "lic1"})
    fields = s2_route.calls.last.request.url.params["fields"].split(",")
    assert {"journal", "publicationVenue"} <= set(fields)
    url = json.loads(result.content[0].text)["access_links"][0]["url"]
    query = dict(parse_qsl(url.split("?", 1)[1]))
    assert query["rft.issn"] == "1234-5678"
    assert query["rft.volume"] == "7"
    assert query["rft.issue"] == "3"
    assert (query["rft.spage"], query["rft.epage"]) == ("10", "20")


async def test_openalex_record_access_links_carry_journal_details(
    mcp: FastMCP, service: Service
) -> None:
    """#939: an OpenAlex-served record fills the OpenURL like an S2 one."""
    service.config = dataclasses.replace(service.config, access_links=_ACCESS_LINKS)
    with respx.mock(assert_all_called=False) as router:
        # The S2 augmenter asks for the record's DOI; S2 lacks it here.
        router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[None])
        )
        router.get(attention_work_url()).mock(
            return_value=httpx.Response(200, json=attention_work())
        )
        router.get(url__startswith="https://api.crossref.org/").mock(
            return_value=httpx.Response(404)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_paper", {"identifier": f"DOI:{ATTENTION_DOI}"}
            )
    data = json.loads(result.content[0].text)
    assert data["source"] == "openalex"
    assert data["externalIds"]["ArXiv"] == "1706.03762"
    query = dict(parse_qsl(data["access_links"][0]["url"].split("?", 1)[1]))
    assert query["rft.issn"] == "1049-5258"
    assert query["rft.volume"] == "30"
    assert (query["rft.spage"], query["rft.epage"]) == ("5998", "6008")


@pytest.mark.usefixtures("respx_mock")
async def test_get_paper_builds_access_links_for_a_cached_paper(
    mcp: FastMCP, service: Service
) -> None:
    """A paper cached before the links were configured still gets them.

    ``respx_mock`` keeps enrichment of the cached DOI off the network.
    """
    await service.cache.set_paper("lic1", _LICENSED)
    service.config = dataclasses.replace(service.config, access_links=_ACCESS_LINKS)
    async with Client(mcp) as client:
        result = await client.call_tool("get_paper", {"identifier": "lic1"})
    data = json.loads(result.content[0].text)
    assert len(data["access_links"]) == 2


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_without_access_links_config_offers_the_doi_link(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """With nothing configured the record carries the single doi.org link."""
    respx_mock.get("/paper/lic1").mock(return_value=httpx.Response(200, json=_LICENSED))
    async with Client(mcp) as client:
        result = await client.call_tool("get_paper", {"identifier": "lic1"})
    data = json.loads(result.content[0].text)
    assert data["access_links"] == [
        {"label": "Publisher (DOI)", "url": "https://doi.org/10.1000/xyz"}
    ]


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_with_empty_access_links_config_is_unchanged(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """An explicit empty list turns links off: no access_links key."""
    service.config = dataclasses.replace(service.config, access_links="[]")
    respx_mock.get("/paper/lic1").mock(return_value=httpx.Response(200, json=_LICENSED))
    async with Client(mcp) as client:
        result = await client.call_tool("get_paper", {"identifier": "lic1"})
    data = json.loads(result.content[0].text)
    assert "access_links" not in data


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_by_id(respx_mock: respx.MockRouter, mcp: FastMCP) -> None:
    respx_mock.get("/author/12345").mock(
        return_value=httpx.Response(
            200,
            json={
                "authorId": "12345",
                "name": "Ada Lovelace",
                "hIndex": 42,
                "paperCount": 100,
                "papers": [
                    {
                        "paperId": "p1",
                        "title": "Paper 1",
                        "year": 2020,
                        "citationCount": 5,
                    }
                ],
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_author", {"identifier": "12345"})
    data = json.loads(result.content[0].text)
    assert data["name"] == "Ada Lovelace"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_by_name_returns_candidates(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/author/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "authorId": "a1",
                        "name": "John Smith",
                        "hIndex": 10,
                        "paperCount": 50,
                    },
                    {
                        "authorId": "a2",
                        "name": "John Smith",
                        "hIndex": 5,
                        "paperCount": 20,
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_author", {"identifier": "John Smith"})
    data = json.loads(result.content[0].text)
    assert data["candidates"] is not None
    assert len(data["candidates"]) == 2


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_alias_caching(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """get_paper stores alias when identifier differs from paperId."""
    s2_first(service)
    respx_mock.get("/paper/ARXIV:2401.00001").mock(
        return_value=httpx.Response(
            200,
            json={"paperId": "abc123", "title": "Aliased Paper", "year": 2024},
        )
    )
    async with Client(mcp) as client:
        await client.call_tool("get_paper", {"identifier": "ARXIV:2401.00001"})
    resolved = await service.cache.get_alias("ARXIV:2401.00001")
    assert resolved == "abc123"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_cache_hit(
    respx_mock: respx.MockRouter,  # noqa: ARG001
    mcp: FastMCP,
    service: Service,
) -> None:
    """get_paper returns cached data without a network call."""
    cached_data: PaperRecord = {
        "paperId": "cached123",
        "title": "Cached Paper",
        "year": 2023,
    }
    await service.cache.set_paper("cached123", cached_data)
    # No mock registered — if a network call is made, respx will raise
    async with Client(mcp) as client:
        result = await client.call_tool("get_paper", {"identifier": "cached123"})
    data = json.loads(result.content[0].text)
    assert data["paperId"] == "cached123"


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_upstream_error(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """search_papers returns error JSON on upstream HTTP error."""
    respx_mock.get("/paper/search").mock(
        return_value=httpx.Response(500, text="Internal Server Error")
    )
    async with Client(mcp) as client:
        result = await client.call_tool("search_papers", {"query": "test"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["status"] == 500


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_404_returns_not_found(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """search_papers returns not_found on 404."""
    respx_mock.get("/paper/search").mock(return_value=httpx.Response(404))
    async with Client(mcp) as client:
        result = await client.call_tool("search_papers", {"query": "nonexistent"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"
    assert data["identifier"] == "nonexistent"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_paper_upstream_error_non_404(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_paper returns upstream_error on non-404 HTTP error."""
    respx_mock.get("/paper/p1").mock(
        return_value=httpx.Response(500, text="Server Error")
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_paper", {"identifier": "p1"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["status"] == 500
    assert "Server Error" not in data["detail"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_by_id_404(respx_mock: respx.MockRouter, mcp: FastMCP) -> None:
    """get_author returns not_found when author ID is not found (404)."""
    respx_mock.get("/author/99999").mock(return_value=httpx.Response(404))
    async with Client(mcp) as client:
        result = await client.call_tool("get_author", {"identifier": "99999"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"
    assert data["identifier"] == "99999"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_by_id_upstream_error(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_author returns upstream_error on non-404 for author by ID."""
    respx_mock.get("/author/11111").mock(return_value=httpx.Response(503))
    async with Client(mcp) as client:
        result = await client.call_tool("get_author", {"identifier": "11111"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["status"] == 503


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_by_id_retries_on_429(
    respx_mock: respx.MockRouter, service: Service, slow_jobs: Jobs
) -> None:
    """A 429 on the by-ID path is retried in-client; the caller gets the author."""
    call_count = 0

    def _side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={
                "authorId": "12345",
                "name": "Ada Lovelace",
                "hIndex": 42,
                "paperCount": 100,
                "papers": [],
            },
        )

    respx_mock.get("/author/12345").mock(side_effect=_side_effect)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_search_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool("get_author", {"identifier": "12345"})
        inner = json.loads(result.content[0].text)
        assert inner["name"] == "Ada Lovelace"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_name_search_upstream_error(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_author name search returns upstream_error on HTTP error."""
    respx_mock.get("/author/search").mock(return_value=httpx.Response(502))
    async with Client(mcp) as client:
        result = await client.call_tool("get_author", {"identifier": "John Smith"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["status"] == 502


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_name_search_retries_on_429(
    respx_mock: respx.MockRouter, service: Service, slow_jobs: Jobs
) -> None:
    """A 429 on the name-search path is retried in-client; candidates come back."""
    call_count = 0

    def _side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={"data": [{"authorId": "a1", "name": "John Smith", "hIndex": 10}]},
        )

    respx_mock.get("/author/search").mock(side_effect=_side_effect)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_search_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool("get_author", {"identifier": "John Smith"})
        inner = json.loads(result.content[0].text)
        assert inner["candidates"][0]["name"] == "John Smith"


# ---------------------------------------------------------------------------
# Promotion: the migrated tools under a deadline they cannot meet
# ---------------------------------------------------------------------------


async def _poll_job(
    client: Client[Any], job_id: str, attempts: int = 40
) -> dict[str, Any]:
    """Poll ``get_job_result`` until the job settles.

    Args:
        client: Connected FastMCP client.
        job_id: Identifier from the tool's job handle.
        attempts: Polls before giving up.

    Returns:
        The terminal polling payload.

    Raises:
        TimeoutError: If the job never settles.
    """
    for _ in range(attempts):
        polled = await client.call_tool("get_job_result", {"job_id": job_id})
        block = polled.content[0]
        assert isinstance(block, TextContent)
        data: dict[str, Any] = json.loads(block.text)
        if data["status"] != "working":
            return data
        await asyncio.sleep(0.05)
    raise TimeoutError(f"job {job_id} did not settle")


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_promotes_when_slow(
    respx_mock: respx.MockRouter, service: Service, jobs: Jobs
) -> None:
    """Work past the soft deadline hands back a handle, and polling resolves it.

    The migrated tools are almost always fast enough to answer inline, so
    without an explicitly slow upstream this branch would never be exercised
    -- and it is the branch where a wrong return annotation would surface, as
    a `JobHandle` failing the tool's own output schema.
    """

    async def slow_response(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        await asyncio.sleep(0.2)
        return httpx.Response(200, json={"data": [{"paperId": "s1"}], "total": 1})

    respx_mock.get("/paper/search").mock(side_effect=slow_response)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_search_tools(app, jobs, config_of(jobs))
    register_job_tools(app, jobs)

    async with PlainClient(app) as client:
        result = await client.call_tool("search_papers", {"query": "slow"})
        handle = json.loads(result.content[0].text)
        assert handle["status"] == "working"
        assert handle["poll_with"] == "get_job_result"
        assert "search_papers" in handle["message"]

        settled = await _poll_job(client, handle["job_id"])

    assert settled["status"] == "completed"
    assert settled["result"]["data"][0]["paperId"] == "s1"


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_answers_inline_when_fast(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """The counterpart: a quick call is not promoted.

    Without this, the test above would pass equally against a wiring that
    promoted everything.
    """
    respx_mock.get("/paper/search").mock(
        return_value=httpx.Response(200, json={"data": [{"paperId": "f1"}], "total": 1})
    )
    async with Client(mcp) as client:
        result = await client.call_tool("search_papers", {"query": "fast"})
    data = json.loads(result.content[0].text)
    assert "job_id" not in data
    assert data["data"][0]["paperId"] == "f1"


def _author_record(paper_count: int, papers: int) -> dict[str, object]:
    """Build an author record carrying *papers* entries out of *paper_count*."""
    return {
        "authorId": "12345",
        "name": "Ada Lovelace",
        "paperCount": paper_count,
        "papers": [
            {"paperId": f"p{i}", "title": f"Paper {i}", "year": 2020}
            for i in range(papers)
        ],
    }


@pytest.mark.respx(base_url=S2_BASE, assert_all_called=False)
async def test_get_author_applies_limit_to_cached_papers(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A cached author record is cut to the caller's limit (#367)."""
    route = respx_mock.get("/author/12345").mock(return_value=httpx.Response(500))
    await service.cache.set_author("12345", _author_record(5, 5))

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_author", {"identifier": "12345", "limit": 3}
        )

    data = json.loads(result.content[0].text)
    assert len(data["papers"]) == 3
    assert not route.called


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_refetches_when_cached_window_is_narrower_than_limit(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A cache holding fewer papers than asked for goes live (#367)."""
    route = respx_mock.get("/author/12345").mock(
        return_value=httpx.Response(200, json=_author_record(35, 10))
    )
    await service.cache.set_author("12345", _author_record(35, 3))

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_author", {"identifier": "12345", "limit": 10}
        )

    data = json.loads(result.content[0].text)
    assert len(data["papers"]) == 10
    assert route.called


@pytest.mark.respx(base_url=S2_BASE, assert_all_called=False)
async def test_get_author_serves_cache_when_author_has_fewer_papers_than_limit(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A short cache is authoritative when the author has no more papers (#367)."""
    route = respx_mock.get("/author/12345").mock(return_value=httpx.Response(500))
    await service.cache.set_author("12345", _author_record(3, 3))

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_author", {"identifier": "12345", "limit": 10}
        )

    data = json.loads(result.content[0].text)
    assert len(data["papers"]) == 3
    assert not route.called


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_handles_a_record_without_a_papers_list(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """An author record carrying no papers list survives pagination (#367)."""
    respx_mock.get("/author/12345").mock(
        return_value=httpx.Response(
            200, json={"authorId": "12345", "name": "Ada Lovelace", "paperCount": 0}
        )
    )

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_author", {"identifier": "12345", "limit": 3}
        )

    data = json.loads(result.content[0].text)
    assert data["name"] == "Ada Lovelace"
    assert "papers" not in data


@pytest.mark.respx(base_url=S2_BASE, assert_all_called=False)
async def test_get_author_cuts_a_cached_record_that_has_no_paper_count(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A cached record lacking paperCount is still cut to limit (#367)."""
    route = respx_mock.get("/author/12345").mock(return_value=httpx.Response(500))
    record = _author_record(5, 5)
    del record["paperCount"]
    await service.cache.set_author("12345", record)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_author", {"identifier": "12345", "limit": 3}
        )

    data = json.loads(result.content[0].text)
    assert len(data["papers"]) == 3
    assert not route.called


@pytest.mark.respx(base_url=S2_BASE, assert_all_called=False)
async def test_get_author_with_an_offset_is_served_from_the_cached_record(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A non-zero offset pages the cached full record (#490).

    #367 sent an offset upstream and kept the cache out of it, on the
    assumption that S2 paged ``/author/{id}``. It does not: the record holds
    every paper, so any page it covers is served from it.
    """
    route = respx_mock.get("/author/12345").mock(return_value=httpx.Response(500))
    await service.cache.set_author("12345", _author_record(35, 35))

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_author", {"identifier": "12345", "limit": 5, "offset": 10}
        )

    data = json.loads(result.content[0].text)
    assert [p["paperId"] for p in data["papers"]] == [f"p{i}" for i in range(10, 15)]
    assert data["next_offset"] == 15
    assert not route.called


@pytest.mark.respx(base_url=S2_BASE, assert_all_called=False)
async def test_get_author_does_not_truncate_from_the_end_for_a_negative_limit(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A negative limit yields nothing rather than dropping the last papers."""
    respx_mock.get("/author/12345").mock(return_value=httpx.Response(500))
    await service.cache.set_author("12345", _author_record(5, 5))

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_author", {"identifier": "12345", "limit": -2}
        )

    data = json.loads(result.content[0].text)
    assert data["papers"] == []


@pytest.mark.parametrize(("requested", "sent"), [(500, 100), (0, 1), (-3, 1), (40, 40)])
@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_clamps_limit_to_s2_maximum(
    respx_mock: respx.MockRouter, mcp: FastMCP, requested: int, sent: int
) -> None:
    """search_papers never sends S2 a limit outside 1..100 (#476)."""
    route = respx_mock.get("/paper/search").mock(
        return_value=httpx.Response(200, json={"data": [], "total": 0})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_papers", {"query": "quantum", "limit": requested}
        )
    assert "error" not in json.loads(result.content[0].text)
    assert route.calls.last.request.url.params["limit"] == str(sent)


async def test_search_papers_query_asks_for_keywords_not_a_question(
    mcp: FastMCP,
) -> None:
    """The advertised ``query`` text names the form S2's search answers (#822).

    A natural-language question returned ``total: 0`` where four of its
    keywords returned thousands, and "semantic search query" invited it.
    """
    async with Client(mcp) as client:
        tools = {t.name: t for t in await client.list_tools()}
    query = tools["search_papers"].input_schema["properties"]["query"]
    text = " ".join(query["description"].split())
    assert "semantic" not in text.lower()
    assert "keywords" in text
    assert "whole question" in text


# ---------------------------------------------------------------------------
# #490: /author/{id} returns every paper and takes no offset, so pages are
# cut locally
# ---------------------------------------------------------------------------


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_offset_returns_the_next_page(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """offset=5 returns papers 5-9, not the first page again."""
    route = respx_mock.get("/author/12345").mock(
        return_value=httpx.Response(200, json=_author_record(12, 12))
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_author", {"identifier": "12345", "limit": 5, "offset": 5}
        )
    data = json.loads(result.content[0].text)
    assert [p["paperId"] for p in data["papers"]] == ["p5", "p6", "p7", "p8", "p9"]
    assert data["next_offset"] == 10
    # The endpoint documents neither parameter; sending them implied paging.
    params = route.calls.last.request.url.params
    assert "offset" not in params
    assert "limit" not in params


@pytest.mark.respx(base_url=S2_BASE, assert_all_called=False)
async def test_get_author_pages_from_the_cache_at_any_offset(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A cached full record answers every page without a request."""
    route = respx_mock.get("/author/12345").mock(return_value=httpx.Response(500))
    await service.cache.set_author("12345", _author_record(12, 12))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_author", {"identifier": "12345", "limit": 5, "offset": 10}
        )
    data = json.loads(result.content[0].text)
    assert [p["paperId"] for p in data["papers"]] == ["p10", "p11"]
    assert "next_offset" not in data
    assert not route.called


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_author_caches_a_record_fetched_for_a_later_page(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """The record does not depend on the offset asked for, so it is cached."""
    respx_mock.get("/author/12345").mock(
        return_value=httpx.Response(200, json=_author_record(12, 12))
    )
    async with Client(mcp) as client:
        await client.call_tool(
            "get_author", {"identifier": "12345", "limit": 5, "offset": 5}
        )
    cached = await service.cache.get_author("12345")
    assert cached is not None
    assert len(cached["papers"]) == 12


# ---------------------------------------------------------------------------
# #832: a long query's empty or near-empty result says length may be the cause
# ---------------------------------------------------------------------------

_QUESTION = (
    "how can manufacturers verify that the software bill of materials "
    "delivered with an embedded device is complete and accurate"
)


@pytest.mark.parametrize(
    ("query", "total", "expected"),
    [
        (_QUESTION, 0, "No papers matched this 19-term query"),
        ("verify software bill of materials embedded device", 7, "Only 7 papers"),
        (
            "verify software bill of materials embedded device",
            1,
            "Only 1 paper matched",
        ),
        ("one two three four five six", 0, "No papers matched this 6-term query"),
        ("one two three four five", 0, None),
        ("SBOM completeness accuracy embedded", 0, None),
        (_QUESTION, 10, None),
    ],
    ids=[
        "question-0",
        "keywords-7",
        "keywords-1",
        "six-terms",
        "five-terms",
        "four-terms",
        "ten",
    ],
)
def test_long_query_hint(query: str, total: int, expected: str | None) -> None:
    hint = _long_query_hint(query, total)
    if expected is None:
        assert hint is None
    else:
        assert hint is not None
        assert hint.startswith(expected)
        assert "search_papers" in hint


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_hints_at_length_for_a_long_query_that_matched_none(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/paper/search").mock(
        return_value=httpx.Response(200, json={"total": 0, "offset": 0})
    )
    async with Client(mcp) as client:
        result = await client.call_tool("search_papers", {"query": _QUESTION})
    data = json.loads(result.content[0].text)
    assert data["total"] == 0
    assert data["hint"].startswith("No papers matched this 19-term query")


@pytest.mark.respx(base_url=S2_BASE)
async def test_search_papers_gives_no_hint_for_a_short_query(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/paper/search").mock(
        return_value=httpx.Response(200, json={"total": 0, "offset": 0})
    )
    async with Client(mcp) as client:
        result = await client.call_tool("search_papers", {"query": "quantum"})
    assert "hint" not in json.loads(result.content[0].text)
