"""Tests for search_books and get_book tools."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import Jobs, register_job_tools

from scholar_mcp._book_enrichment import resolve_book_by_isbn
from scholar_mcp._tools_books import register_book_tools
from scholar_mcp.domain import Service
from tests.conftest import PlainClient, tasks_server

OL_BASE = "https://openlibrary.org"

SAMPLE_SEARCH_RESPONSE = {
    "numFound": 1,
    "docs": [
        {
            "title": "Design Patterns",
            "author_name": ["Erich Gamma"],
            "publisher": ["Addison-Wesley"],
            "first_publish_year": 1994,
            "isbn": ["9780201633610"],
            "key": "/works/OL1168083W",
            "edition_key": ["OL1429049M"],
            "subject": ["Software patterns"],
            "number_of_pages_median": 395,
        }
    ],
}

SAMPLE_EDITION_RESPONSE = {
    "title": "Design Patterns",
    "publishers": ["Addison-Wesley"],
    "publish_date": "1994",
    "isbn_13": ["9780201633610"],
    "isbn_10": ["0201633612"],
    "number_of_pages": 395,
    "works": [{"key": "/works/OL1168083W"}],
    "key": "/books/OL1429049M",
    "subjects": ["Software patterns"],
}

SAMPLE_WORK_RESPONSE = {
    "title": "Design Patterns",
    "key": "/works/OL1168083W",
    "description": "A book about patterns.",
    "subjects": ["Software patterns"],
    "authors": [
        {"author": {"key": "/authors/OL239963A"}, "type": {"key": "/type/author_role"}},
        {"author": {"key": "/authors/OL239964A"}, "type": {"key": "/type/author_role"}},
    ],
    "covers": [12345],
}

SAMPLE_AUTHOR_GAMMA = {"name": "Erich Gamma", "key": "/authors/OL239963A"}
SAMPLE_AUTHOR_HELM = {"name": "Richard Helm", "key": "/authors/OL239964A"}

SAMPLE_SUBJECT_RESPONSE = {
    "name": "Machine learning",
    "work_count": 100,
    "works": [
        {
            "title": "Pattern Recognition",
            "key": "/works/OL8173450W",
            "authors": [{"name": "Christopher Bishop"}],
            "edition_count": 15,
            "cover_id": 12345,
        },
        {
            "title": "Deep Learning",
            "key": "/works/OL17930368W",
            "authors": [{"name": "Ian Goodfellow"}],
            "edition_count": 8,
            "cover_id": None,
        },
    ],
}


@pytest.fixture
def mcp(service: Service, slow_jobs: Jobs) -> FastMCP:
    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_book_tools(app, slow_jobs)
    return app


@pytest.mark.respx(base_url=OL_BASE)
async def test_search_books_returns_results(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/search.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_SEARCH_RESPONSE)
    )
    async with Client(mcp) as client:
        result = await client.call_tool("search_books", {"query": "design patterns"})
    data = json.loads(result.content[0].text)["books"]
    assert len(data) == 1
    assert data[0]["title"] == "Design Patterns"
    assert data[0]["isbn_13"] == "9780201633610"


@pytest.mark.respx(base_url=OL_BASE)
async def test_search_books_caches_results(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    respx_mock.get("/search.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_SEARCH_RESPONSE)
    )
    async with Client(mcp) as client:
        await client.call_tool("search_books", {"query": "design patterns"})
    # Second call should hit cache, not API
    cached = await service.cache.get_book_search(
        "q='design patterns':t=None:a=None:limit=10"
    )
    assert cached is not None
    assert len(cached) == 1


@pytest.mark.respx(base_url=OL_BASE)
async def test_search_books_uses_cache(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
    service: Service,  # noqa: ARG001
) -> None:
    """Second search_books call for same query returns cached results."""
    respx_mock.get("/search.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_SEARCH_RESPONSE)
    )
    async with Client(mcp) as client:
        await client.call_tool("search_books", {"query": "cached query"})
        # Second call — should come from cache
        result = await client.call_tool("search_books", {"query": "cached query"})
    data = json.loads(result.content[0].text)["books"]
    assert len(data) == 1
    assert data[0]["title"] == "Design Patterns"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_isbn_cache_hit(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
    service: Service,  # noqa: ARG001
) -> None:
    """get_book returns cached result on second call for same ISBN."""
    respx_mock.get("/isbn/9780201633610.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    async with Client(mcp) as client:
        await client.call_tool("get_book", {"identifier": "9780201633610"})
        result = await client.call_tool("get_book", {"identifier": "9780201633610"})
    data = json.loads(result.content[0].text)
    assert data["title"] == "Design Patterns"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_by_edition_id(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_book resolves OL edition IDs (OL...M) via /books/ endpoint."""
    respx_mock.get("/books/OL1429049M.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "OL1429049M"})
    data = json.loads(result.content[0].text)
    assert data["title"] == "Design Patterns"
    assert data["isbn_13"] == "9780201633610"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_by_edition_id_not_found(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/books/OL0000000M.json").mock(return_value=httpx.Response(404))
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "OL0000000M"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_edition_no_isbn_no_work(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """Edition without ISBN or work ID still returns a valid record."""
    edition = {
        "title": "Rare Book",
        "publishers": ["Obscure Press"],
        "publish_date": "1900",
        "key": "/books/OL9999999M",
    }
    respx_mock.get("/books/OL9999999M.json").mock(
        return_value=httpx.Response(200, json=edition)
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "OL9999999M"})
    data = json.loads(result.content[0].text)
    assert data["title"] == "Rare Book"
    assert data["isbn_13"] is None
    assert data["openlibrary_work_id"] is None


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_by_work_id_not_found(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/works/OL0000000W.json").mock(return_value=httpx.Response(404))
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "OL0000000W"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_by_isbn(respx_mock: respx.MockRouter, mcp: FastMCP) -> None:
    respx_mock.get("/isbn/9780201633610.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "9780201633610"})
    data = json.loads(result.content[0].text)
    assert data["title"] == "Design Patterns"
    assert data["isbn_13"] == "9780201633610"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_isbn_no_work_id(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """ISBN edition without a works key skips work cache write."""
    edition = {
        "title": "Standalone Edition",
        "publishers": ["Publisher"],
        "isbn_13": ["9781111111111"],
        "key": "/books/OL8888888M",
    }
    respx_mock.get("/isbn/9781111111111.json").mock(
        return_value=httpx.Response(200, json=edition)
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "9781111111111"})
    data = json.loads(result.content[0].text)
    assert data["title"] == "Standalone Edition"
    assert data["openlibrary_work_id"] is None


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_by_isbn_not_found(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/isbn/0000000000000.json").mock(return_value=httpx.Response(404))
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "0000000000000"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_by_work_id(respx_mock: respx.MockRouter, mcp: FastMCP) -> None:
    """Work-level lookup resolves authors and pulls edition data."""
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    respx_mock.get("/works/OL1168083W/editions.json").mock(
        return_value=httpx.Response(
            200, json={"entries": [SAMPLE_EDITION_RESPONSE], "size": 1}
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "OL1168083W"})
    data = json.loads(result.content[0].text)
    assert data["title"] == "Design Patterns"
    assert data["openlibrary_work_id"] == "OL1168083W"
    assert data["authors"] == ["Erich Gamma", "Richard Helm"]
    assert data["year"] == 1994
    assert data["publisher"] == "Addison-Wesley"
    assert data["isbn_13"] == "9780201633610"
    assert data["openlibrary_edition_id"] == "OL1429049M"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_by_work_id_no_editions(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """Work with no editions still returns title, authors, description."""
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    respx_mock.get("/works/OL1168083W/editions.json").mock(
        return_value=httpx.Response(200, json={"entries": [], "size": 0})
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "OL1168083W"})
    data = json.loads(result.content[0].text)
    assert data["title"] == "Design Patterns"
    assert data["authors"] == ["Erich Gamma", "Richard Helm"]
    assert data["isbn_13"] is None
    assert data["cover_url"] == "https://covers.openlibrary.org/b/id/12345-M.jpg"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_isbn_enriches_authors(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_book by ISBN should resolve authors from the work record."""
    respx_mock.get("/isbn/9780201633610.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "9780201633610"})
    data = json.loads(result.content[0].text)
    assert data["authors"] == ["Erich Gamma", "Richard Helm"]


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_edition_enriches_authors(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_book by edition ID should resolve authors from the work record."""
    respx_mock.get("/books/OL1429049M.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "OL1429049M"})
    data = json.loads(result.content[0].text)
    assert data["authors"] == ["Erich Gamma", "Richard Helm"]


@pytest.mark.respx(base_url=OL_BASE)
async def test_search_books_structured_params(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """search_books with title/author uses structured OL search fields."""
    respx_mock.get("/search.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_SEARCH_RESPONSE)
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_books", {"title": "Design Patterns", "author": "Gamma"}
        )
    data = json.loads(result.content[0].text)["books"]
    assert len(data) == 1
    assert data[0]["title"] == "Design Patterns"


async def test_search_books_no_params(mcp: FastMCP) -> None:
    """search_books with no params returns error."""
    async with Client(mcp) as client:
        result = await client.call_tool("search_books", {})
    data = json.loads(result.content[0].text)
    assert "error" in data


@pytest.mark.respx(base_url=OL_BASE)
async def test_search_books_author_broadening(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """When author+title returns <3 results, retries with individual tokens."""
    # Initial search with full author returns nothing
    respx_mock.get("/search.json").mock(
        side_effect=[
            httpx.Response(200, json={"numFound": 0, "docs": []}),
            # Retry with token "Frank" — also nothing
            httpx.Response(200, json={"numFound": 0, "docs": []}),
            # Retry with token "Duffy" — finds the book under "Francis Duffy"
            httpx.Response(
                200,
                json={
                    "numFound": 1,
                    "docs": [
                        {
                            "title": "Planning Office Space",
                            "author_name": ["Francis Duffy"],
                            "publisher": ["Architectural Press"],
                            "first_publish_year": 1976,
                            "isbn": ["9780750612920"],
                            "key": "/works/OL9486737W",
                            "edition_key": ["OL10808057M"],
                            "subject": [],
                        }
                    ],
                },
            ),
        ]
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_books",
            {"title": "Planning Office Space", "author": "Frank Duffy"},
        )
    data = json.loads(result.content[0].text)["books"]
    assert len(data) == 1
    assert data[0]["title"] == "Planning Office Space"


@pytest.mark.respx(base_url=OL_BASE)
async def test_search_books_query_falls_back_to_q(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """When query-as-title returns nothing, falls back to free-text q=."""
    respx_mock.get("/search.json").mock(
        side_effect=[
            # Title search returns nothing
            httpx.Response(200, json={"numFound": 0, "docs": []}),
            # Free-text fallback finds something
            httpx.Response(200, json=SAMPLE_SEARCH_RESPONSE),
        ]
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_books", {"query": "obscure keyword search"}
        )
    data = json.loads(result.content[0].text)["books"]
    assert len(data) == 1
    assert data[0]["title"] == "Design Patterns"


@pytest.mark.respx(base_url=OL_BASE)
async def test_recommend_books_returns_results(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/subjects/machine_learning.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_SUBJECT_RESPONSE)
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "recommend_books", {"subject": "machine learning"}
        )
    # The structured result is the mapping itself, not a JSON string under
    # "result" (#370).
    data = result.structured_content
    assert data is not None
    assert set(data) == {"books"}
    books = data["books"]
    assert len(books) == 2
    assert books[0]["title"] == "Pattern Recognition"
    assert books[0]["authors"] == ["Christopher Bishop"]
    assert books[0]["openlibrary_work_id"] == "OL8173450W"


@pytest.mark.respx(base_url=OL_BASE)
async def test_recommend_books_caches_results(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    respx_mock.get("/subjects/algorithms.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_SUBJECT_RESPONSE)
    )
    async with Client(mcp) as client:
        await client.call_tool("recommend_books", {"subject": "algorithms"})
    cached = await service.cache.get_book_subject("algorithms")
    assert cached is not None
    assert len(cached) == 2


@pytest.mark.respx(base_url=OL_BASE)
async def test_recommend_books_empty_subject(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/subjects/nonexistent.json").mock(
        return_value=httpx.Response(
            200, json={"name": "nonexistent", "work_count": 0, "works": []}
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("recommend_books", {"subject": "nonexistent"})
    assert result.structured_content == {"books": []}


async def test_recommend_books_serves_the_cache_as_a_mapping(
    mcp: FastMCP, service: Service
) -> None:
    """A cache hit is sliced to limit and wrapped like a fresh result."""
    await service.cache.set_book_subject(
        "algorithms", [{"title": "A"}, {"title": "B"}, {"title": "C"}]
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "recommend_books", {"subject": "algorithms", "limit": 2}
        )
    assert result.structured_content == {"books": [{"title": "A"}, {"title": "B"}]}


@pytest.mark.respx(base_url=OL_BASE)
async def test_recommend_books_upstream_failure_is_a_retryable_mapping(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/subjects/algorithms.json").mock(return_value=httpx.Response(500))
    async with Client(mcp) as client:
        result = await client.call_tool("recommend_books", {"subject": "algorithms"})
    assert result.structured_content is not None
    assert result.structured_content["error"] == "upstream_error"
    assert result.structured_content["retryable"] is True


COVERS_BASE = "https://covers.openlibrary.org"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_download_cover_saves_file(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
    service: Service,
) -> None:
    """download_cover=True downloads the cover image and returns cover_path."""
    from unittest.mock import AsyncMock, patch

    service.config = replace(service.config, read_only=False)
    respx_mock.get("/isbn/9780201633610.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    mock_resp = AsyncMock()
    mock_resp.content = b"FAKE_JPEG_DATA"
    mock_resp.raise_for_status = lambda: None

    mock_client = AsyncMock()
    mock_client.get.return_value = mock_resp
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    with patch("scholar_mcp._tools_books.httpx.AsyncClient", return_value=mock_client):
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_book",
                {"identifier": "9780201633610", "download_cover": True},
            )
    data = json.loads(result.content[0].text)
    assert "cover_path" in data
    mock_client.get.assert_called_once_with(
        "https://covers.openlibrary.org/b/isbn/9780201633610-M.jpg"
    )
    from pathlib import Path

    saved = Path(data["cover_path"])
    assert saved.exists()
    assert saved.read_bytes() == b"FAKE_JPEG_DATA"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_download_cover_uses_cache(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
    service: Service,
) -> None:
    """When cover file already exists on disk, no HTTP download is made."""
    service.config = replace(service.config, read_only=False)
    respx_mock.get("/isbn/9780201633610.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    # Pre-create the cover file
    covers_dir = service.config.cache_dir / "covers"
    covers_dir.mkdir(parents=True, exist_ok=True)
    cover_file = covers_dir / "9780201633610_M.jpg"
    cover_file.write_bytes(b"CACHED_IMAGE")

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_book",
            {"identifier": "9780201633610", "download_cover": True},
        )
    data = json.loads(result.content[0].text)
    assert data["cover_path"] == str(cover_file)
    # File content should be unchanged (no download happened)
    assert cover_file.read_bytes() == b"CACHED_IMAGE"


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_download_cover_read_only(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
    service: Service,
) -> None:
    """In read-only mode, download_cover returns cover_error instead."""
    service.config = replace(service.config, read_only=True)
    respx_mock.get("/isbn/9780201633610.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_book",
            {"identifier": "9780201633610", "download_cover": True},
        )
    data = json.loads(result.content[0].text)
    assert data["cover_error"] == "read_only_mode"
    assert "cover_path" not in data


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_download_cover_false_by_default(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
) -> None:
    """Normal get_book call without download_cover has no cover_path."""
    respx_mock.get("/isbn/9780201633610.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "9780201633610"})
    data = json.loads(result.content[0].text)
    assert "cover_path" not in data or data.get("cover_path") is None
    assert "cover_error" not in data


GB_BASE = "https://www.googleapis.com/books/v1"

SAMPLE_GB_VOLUME = {
    "volumeInfo": {
        "title": "Design Patterns",
        "description": "A classic software engineering book.",
        "previewLink": "https://books.google.com/books?id=abc123",
    },
    "accessInfo": {
        "viewability": "PARTIAL",
    },
    "searchInfo": {
        "textSnippet": "Gang of Four patterns explained.",
    },
}


@pytest.mark.respx(base_url=GB_BASE)
async def test_get_book_excerpt_returns_data(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_book_excerpt returns excerpt, description, and preview info."""
    respx_mock.get("/volumes").mock(
        return_value=httpx.Response(
            200, json={"totalItems": 1, "items": [SAMPLE_GB_VOLUME]}
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book_excerpt", {"isbn": "9780201633610"})
    # The structured result is the mapping itself, not a JSON string under
    # "result" (#370).
    data = result.structured_content
    assert data is not None
    assert data["source"] == "google_books"
    assert data["excerpt"] == "Gang of Four patterns explained."
    assert data["description"] == "A classic software engineering book."
    assert data["preview_available"] is True
    assert data["preview_link"] == "https://books.google.com/books?id=abc123"


@pytest.mark.respx(base_url=GB_BASE)
async def test_get_book_excerpt_not_found(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_book_excerpt returns error when ISBN not found."""
    respx_mock.get("/volumes").mock(
        return_value=httpx.Response(200, json={"totalItems": 0, "items": []})
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_book_excerpt", {"isbn": "0000000000000"})
    assert result.structured_content == {
        "error": "not_found",
        "isbn": "0000000000000",
    }


@pytest.mark.respx(base_url=GB_BASE)
async def test_get_book_excerpt_reports_rate_limit_not_absence(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A 429 is a refused request, not a missing book."""
    respx_mock.get("/volumes").mock(return_value=httpx.Response(429))
    async with Client(mcp) as client:
        result = await client.call_tool("get_book_excerpt", {"isbn": "9780201633610"})
    assert result.structured_content == {
        "error": "rate_limited",
        "isbn": "9780201633610",
        "retryable": True,
    }


@pytest.mark.respx(base_url=GB_BASE)
async def test_get_book_excerpt_reports_upstream_error_not_absence(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A non-429 upstream failure is also distinct from a missing book."""
    respx_mock.get("/volumes").mock(return_value=httpx.Response(500))
    async with Client(mcp) as client:
        result = await client.call_tool("get_book_excerpt", {"isbn": "9780201633610"})
    assert result.structured_content == {
        "error": "upstream_error",
        "isbn": "9780201633610",
        "status": 500,
    }


@pytest.mark.respx(base_url=GB_BASE)
async def test_get_book_excerpt_reports_transport_error_not_absence(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A transport failure carries no status but is still not a missing book."""
    respx_mock.get("/volumes").mock(side_effect=httpx.ConnectError("boom"))
    async with Client(mcp) as client:
        result = await client.call_tool("get_book_excerpt", {"isbn": "9780201633610"})
    assert result.structured_content == {
        "error": "upstream_error",
        "isbn": "9780201633610",
        "status": None,
    }


@pytest.mark.respx(base_url=GB_BASE)
async def test_get_book_excerpt_does_not_cache_a_failed_lookup(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A refused request must not poison the cache for the retry it invites."""
    respx_mock.get("/volumes").mock(return_value=httpx.Response(429))
    async with Client(mcp) as client:
        await client.call_tool("get_book_excerpt", {"isbn": "9780201633610"})
    assert await service.cache.get_google_books("9780201633610") is None


async def test_search_books_promotes_when_slow(service: Service, jobs: Jobs) -> None:
    """A slow Open Library answers with a handle, resolved by polling.

    Open Library serialises calls behind a politeness delay, so this is the
    tool most likely to promote in practice.
    """
    from unittest.mock import AsyncMock

    async def slow_search(*args: object, **kwargs: object) -> list[dict[str, Any]]:  # noqa: ARG001
        await asyncio.sleep(0.2)
        return [{"key": "/works/OL1W", "title": "Slow Book"}]

    service.openlibrary.search = AsyncMock(side_effect=slow_search)  # type: ignore[method-assign]

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_book_tools(app, jobs)
    register_job_tools(app, jobs)

    async with PlainClient(app) as client:
        result = await client.call_tool("search_books", {"title": "slow"})
        handle = json.loads(result.content[0].text)
        assert handle["status"] == "working"
        assert handle["poll_with"] == "get_job_result"

        for _ in range(40):
            polled = await client.call_tool(
                "get_job_result", {"job_id": handle["job_id"]}
            )
            settled = json.loads(polled.content[0].text)
            if settled["status"] != "working":
                break
            await asyncio.sleep(0.05)

    assert settled["status"] == "completed"
    assert settled["result"]["books"][0]["title"] == "Slow Book"


# ---------------------------------------------------------------------------
# #815, #835: Open Library not answering is a retryable upstream_error, not a
# fault and not an answer that holds nothing
# ---------------------------------------------------------------------------


# How the mock answers: no response, a server error, a rate limit.
_NO_ANSWER: list[dict[str, Any]] = [
    {"side_effect": httpx.ConnectError("reset")},
    {"return_value": httpx.Response(503)},
    {"return_value": httpx.Response(429)},
]
_NO_ANSWER_IDS = ["connect", "503", "429"]


def _assert_unreachable_payload(data: dict[str, Any], identifier: str) -> None:
    assert data["error"] == "upstream_error"
    assert data["identifier"] == identifier
    assert data["source"] == "openlibrary"
    assert data["retryable"] is True


@pytest.mark.parametrize("failure", _NO_ANSWER, ids=_NO_ANSWER_IDS)
@pytest.mark.parametrize(
    "identifier",
    ["9780201633610", "OL1168083W", "OL1429049M"],
    ids=["isbn", "work", "edition"],
)
@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_reports_unreachable_open_library(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
    caplog: pytest.LogCaptureFixture,
    identifier: str,
    failure: dict[str, Any],
) -> None:
    respx_mock.route().mock(**failure)
    with caplog.at_level("INFO"):
        async with Client(mcp) as client:
            result = await client.call_tool("get_book", {"identifier": identifier})
    _assert_unreachable_payload(json.loads(result.content[0].text), identifier)
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


@pytest.mark.parametrize("failure", _NO_ANSWER, ids=_NO_ANSWER_IDS)
@pytest.mark.respx(base_url=OL_BASE)
async def test_search_books_reports_unreachable_and_caches_nothing(
    respx_mock: respx.MockRouter, mcp: FastMCP, failure: dict[str, Any]
) -> None:
    route = respx_mock.get("/search.json")
    route.mock(**failure)
    async with Client(mcp) as client:
        first = await client.call_tool("search_books", {"title": "Design Patterns"})
        route.mock(
            return_value=httpx.Response(200, json=SAMPLE_SEARCH_RESPONSE),
            side_effect=None,
        )
        second = await client.call_tool("search_books", {"title": "Design Patterns"})
    _assert_unreachable_payload(json.loads(first.content[0].text), "Design Patterns")
    assert json.loads(second.content[0].text)["books"][0]["title"] == "Design Patterns"


@pytest.mark.parametrize("failure", _NO_ANSWER, ids=_NO_ANSWER_IDS)
@pytest.mark.respx(base_url=OL_BASE)
async def test_recommend_books_reports_unreachable_open_library(
    respx_mock: respx.MockRouter, mcp: FastMCP, failure: dict[str, Any]
) -> None:
    respx_mock.route().mock(**failure)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "recommend_books", {"subject": "machine learning"}
        )
    _assert_unreachable_payload(json.loads(result.content[0].text), "machine learning")


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_by_work_reports_an_author_open_library_failed(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A work whose author lookup failed is not cached without that author."""
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W/editions.json").mock(
        return_value=httpx.Response(200, json={"entries": []})
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(return_value=httpx.Response(503))
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "OL1168083W"})
    _assert_unreachable_payload(json.loads(result.content[0].text), "OL1168083W")
    assert await service.cache.get_book_by_work("OL1168083W") is None


# ---------------------------------------------------------------------------
# #838: a record whose authors Open Library did not answer for is not cached
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("failure", _NO_ANSWER, ids=_NO_ANSWER_IDS)
@pytest.mark.parametrize(
    "identifier", ["9780201633610", "OL1429049M"], ids=["isbn", "edition"]
)
@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_does_not_cache_authors_open_library_failed(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
    service: Service,
    identifier: str,
    failure: dict[str, Any],
) -> None:
    edition_path = (
        f"/books/{identifier}.json"
        if identifier.startswith("OL")
        else f"/isbn/{identifier}.json"
    )
    respx_mock.get(edition_path).mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    work = respx_mock.get("/works/OL1168083W.json")
    work.mock(**failure)
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    async with Client(mcp) as client:
        first = await client.call_tool("get_book", {"identifier": identifier})
        assert json.loads(first.content[0].text)["authors"] == []
        assert await service.cache.get_book_by_isbn("9780201633610") is None
        assert await service.cache.get_book_by_work("OL1168083W") is None
        work.mock(
            return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE),
            side_effect=None,
        )
        second = await client.call_tool("get_book", {"identifier": identifier})
    assert json.loads(second.content[0].text)["authors"] == [
        "Erich Gamma",
        "Richard Helm",
    ]


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_caches_a_work_that_lists_no_authors(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """Open Library answering with no authors is a fact, and is cached."""
    respx_mock.get("/isbn/9780201633610.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json={**SAMPLE_WORK_RESPONSE, "authors": []})
    )
    async with Client(mcp) as client:
        await client.call_tool("get_book", {"identifier": "9780201633610"})
    cached = await service.cache.get_book_by_isbn("9780201633610")
    assert cached is not None
    assert cached["authors"] == []


@pytest.mark.respx(base_url=OL_BASE)
async def test_get_book_completes_an_isbn_row_a_fan_out_cached_without_authors(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A batch lookup's author-less ISBN row does not stay author-less (#838)."""
    respx_mock.get("/isbn/9780201633610.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_EDITION_RESPONSE)
    )
    respx_mock.get("/works/OL1168083W.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_WORK_RESPONSE)
    )
    respx_mock.get("/authors/OL239963A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_GAMMA)
    )
    respx_mock.get("/authors/OL239964A.json").mock(
        return_value=httpx.Response(200, json=SAMPLE_AUTHOR_HELM)
    )
    await resolve_book_by_isbn("9780201633610", service)  # the fan-out path
    async with Client(mcp) as client:
        result = await client.call_tool("get_book", {"identifier": "9780201633610"})
    assert json.loads(result.content[0].text)["authors"] == [
        "Erich Gamma",
        "Richard Helm",
    ]
    cached = await service.cache.get_book_by_isbn("9780201633610")
    assert cached is not None
    assert cached["authors"] == ["Erich Gamma", "Richard Helm"]
