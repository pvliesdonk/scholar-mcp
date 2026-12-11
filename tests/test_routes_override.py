"""SCHOLAR_MCP_ROUTES replaces a capability's automatic route (#946)."""

from __future__ import annotations

import dataclasses
import json
import re
from typing import Any

import httpx
import pytest
import respx

from scholar_mcp._paper_providers import (
    OPENALEX_FIRST,
    PAPER_KNOWN_ITEM,
    PAPER_LOOKUP,
    PAPER_LOOKUP_BATCH,
    S2_FIRST,
    default_paper_routes,
    lookup_batch,
    paper_registry,
    paper_routes,
)
from scholar_mcp._providers import parse_routes
from scholar_mcp._s2_client import FIELD_SETS
from scholar_mcp.config import ConfigurationError, ProjectConfig
from scholar_mcp.domain import Service
from tests.fixtures.openalex_works import (
    ATTENTION_DOI,
    NATURE_DOI,
    attention_work,
    nature_work,
)

S2_BATCH = "https://api.semanticscholar.org/graph/v1/paper/batch"
S2_ID = "0123456789abcdef0123456789abcdef01234567"


def test_parse_reads_each_route_in_order() -> None:
    assert parse_routes(" paper.lookup = openalex , s2 ;paper.lookup.batch=s2; ") == {
        "paper.lookup": ("openalex", "s2"),
        "paper.lookup.batch": ("s2",),
    }


_UNKEYED = {"s2_keyed": False, "openalex_keyed": False}


@pytest.mark.parametrize(
    ("s2_keyed", "openalex_keyed", "order"),
    [
        (False, False, OPENALEX_FIRST),
        (False, True, OPENALEX_FIRST),
        (True, True, OPENALEX_FIRST),
        (True, False, S2_FIRST),
    ],
    ids=["no-keys", "openalex-keyed", "both-keyed", "only-s2-keyed"],
)
def test_openalex_goes_first_unless_only_s2_is_keyed(
    s2_keyed: bool, openalex_keyed: bool, order: tuple[str, ...]
) -> None:
    """#949: the automatic order, from the deployment's keys."""
    routes = default_paper_routes(s2_keyed=s2_keyed, openalex_keyed=openalex_keyed)
    assert routes[PAPER_LOOKUP] == order
    assert routes[PAPER_LOOKUP_BATCH] == order


@pytest.mark.parametrize(
    ("s2_keyed", "openalex_keyed", "order"),
    [
        (False, False, ("crossref",)),
        (False, True, ("crossref", "openalex")),
        (True, True, ("s2", "crossref", "openalex")),
        (True, False, ("s2", "crossref")),
    ],
    ids=["no-keys", "openalex-keyed", "both-keyed", "only-s2-keyed"],
)
def test_known_item_search_asks_keyed_sources_and_crossref(
    s2_keyed: bool, openalex_keyed: bool, order: tuple[str, ...]
) -> None:
    """#951: S2 and OpenAlex only with a key; CrossRef spends no credits."""
    routes = default_paper_routes(s2_keyed=s2_keyed, openalex_keyed=openalex_keyed)
    assert routes[PAPER_KNOWN_ITEM] == order


def test_crossref_serves_only_known_item_search() -> None:
    assert paper_routes("paper.search.known_item=crossref", **_UNKEYED)[
        PAPER_KNOWN_ITEM
    ] == ("crossref",)
    with pytest.raises(ValueError, match=re.escape("'crossref' does not serve")):
        paper_routes("paper.lookup=crossref", **_UNKEYED)
    with pytest.raises(ValueError, match=re.escape("'crossref' does not serve")):
        paper_routes("paper.search.topical=crossref", **_UNKEYED)


def test_a_topical_route_can_be_named() -> None:
    """#952: OpenAlex may be put on a keyless relevance route by hand."""
    routes = paper_routes("paper.search.topical=s2,openalex", **_UNKEYED)
    assert routes["paper.search.topical"] == ("s2", "openalex")
    routes = paper_routes("paper.search.filtered=openalex", **_UNKEYED)
    assert routes["paper.search.filtered"] == ("openalex",)


@pytest.mark.parametrize("text", [None, "", " ; "])
def test_no_override_keeps_the_automatic_routes(text: str | None) -> None:
    assert paper_routes(text, **_UNKEYED) == default_paper_routes(**_UNKEYED)


def test_a_named_route_replaces_only_its_own() -> None:
    routes = paper_routes("paper.lookup=openalex", **_UNKEYED)
    assert routes[PAPER_LOOKUP] == ("openalex",)
    assert routes[PAPER_LOOKUP_BATCH] == OPENALEX_FIRST


def test_a_named_route_beats_the_key_rule() -> None:
    """The operator restores S2 first even where OpenAlex has a key."""
    routes = paper_routes(
        "paper.lookup=s2,openalex", s2_keyed=False, openalex_keyed=True
    )
    assert routes[PAPER_LOOKUP] == S2_FIRST
    assert routes[PAPER_LOOKUP_BATCH] == OPENALEX_FIRST


def test_the_registry_takes_its_order_from_the_keys(service: Service) -> None:
    service.config = dataclasses.replace(service.config, s2_api_key="test-key")
    assert paper_registry(service).routes[PAPER_LOOKUP] == S2_FIRST


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("paper.lookup", "is not capability=provider"),
        ("=s2", "is not capability=provider"),
        ("paper.lookup=", "is not capability=provider"),
        ("paper.lookup=s2,,openalex", "is not capability=provider"),
        ("paper.lookup=s2;paper.lookup=openalex", "named twice"),
        ("paper.lookup=s2,s2", "names a provider twice"),
        ("paper.search=s2", "unknown capability 'paper.search'"),
        ("paper.lookup=epo", "unknown provider 'epo'"),
    ],
)
def test_a_bad_override_stops_the_server_at_start(text: str, message: str) -> None:
    with pytest.raises(ConfigurationError, match="SCHOLAR_MCP_ROUTES is invalid") as e:
        ProjectConfig(routes=text)
    assert message in str(e.value)


def test_a_provider_that_does_not_serve_the_capability_is_refused() -> None:
    from scholar_mcp._paper_providers import OpenAlexPaperProvider, S2PaperProvider
    from scholar_mcp._providers import check_routes

    capabilities = {
        "s2": S2PaperProvider.capabilities,
        "openalex": OpenAlexPaperProvider.capabilities[:1],
    }
    with pytest.raises(ValueError, match="'openalex' does not serve"):
        check_routes({"paper.lookup.batch": ("openalex",)}, capabilities)


def _route(service: Service, routes: str) -> None:
    service.config = dataclasses.replace(service.config, routes=routes)
    service.registry = paper_registry(service)


def _s2_answers_nothing(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=[None] * len(json.loads(request.content)["ids"]))


def _s2_ids(route: respx.Route) -> list[list[str]]:
    return [json.loads(call.request.content)["ids"] for call in route.calls]


async def test_get_paper_follows_the_configured_order(service: Service) -> None:
    _route(service, "paper.lookup=openalex,s2")
    route = service.registry.route(PAPER_LOOKUP, "doi")
    assert [provider.name for provider, _ in route] == ["openalex", "s2"]


async def test_a_batch_asks_openalex_first_when_routed_so(service: Service) -> None:
    _route(service, "paper.lookup.batch=openalex,s2")
    with respx.mock(assert_all_called=False) as router:
        router.get(host="api.openalex.org", path="/works").mock(
            return_value=httpx.Response(
                200, json={"results": [nature_work(), attention_work()]}
            )
        )
        s2 = router.post(S2_BATCH).mock(side_effect=_s2_answers_nothing)
        results = await lookup_batch(
            service,
            [f"DOI:{NATURE_DOI}", S2_ID, f"DOI:{ATTENTION_DOI}"],
            FIELD_SETS["compact"],
        )
    # S2 is asked only for what OpenAlex cannot take; the later request
    # fills paperId on the OpenAlex records.
    assert _s2_ids(s2)[0] == [S2_ID]
    sources = [r.answered.provider if r.answered else None for r in results]
    assert sources == ["openalex", None, "openalex"]
    assert results[1].consulted == ("s2",)


async def test_a_batch_without_openalex_never_asks_it(service: Service) -> None:
    _route(service, "paper.lookup.batch=s2")
    with respx.mock(assert_all_called=False) as router:
        openalex = router.get(host="api.openalex.org")
        router.post(S2_BATCH).mock(side_effect=_s2_answers_nothing)
        results = await lookup_batch(
            service, [f"DOI:{NATURE_DOI}"], FIELD_SETS["compact"]
        )
    assert not openalex.called
    assert results[0].answered is None
    assert results[0].consulted == ("s2",)


async def test_a_batch_without_s2_leaves_its_own_ids_unanswered(
    service: Service,
) -> None:
    _route(service, "paper.lookup.batch=openalex")
    with respx.mock(assert_all_called=False) as router:
        listed = router.get(host="api.openalex.org", path="/works")
        router.get(url__startswith="https://api.openalex.org/works/").mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        s2 = router.post(S2_BATCH).mock(side_effect=_s2_answers_nothing)
        results = await lookup_batch(
            service, [S2_ID, f"DOI:{NATURE_DOI}"], FIELD_SETS["standard"]
        )
    assert not listed.called
    assert results[0].answered is None
    assert results[0].consulted == ()
    answered: Any = results[1].answered
    assert answered.provider == "openalex"
    # Only the augmenter asked S2, by DOI.
    assert _s2_ids(s2) == [[f"DOI:{NATURE_DOI}"]]
