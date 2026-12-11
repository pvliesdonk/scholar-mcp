"""Configuration for Scholar MCP.

Composes :class:`fastmcp_pvl_core.ServerConfig` via the domain
:class:`ProjectConfig` dataclass — never inherits.

Add domain-specific fields between the CONFIG-FIELDS sentinels, populate
them in ``from_env`` between the CONFIG-FROM-ENV sentinels, and enforce
their invariants in ``__post_init__`` between the CONFIG-VALIDATE
sentinels; copier update preserves all three blocks across template
updates.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from fastmcp_pvl_core import (
    # For CONFIG-VALIDATE, which raises it.  The redundant alias marks an
    # explicit re-export, so ruff accepts the import whether or not a check
    # uses it; a `noqa: F401` would become an unused directive (RUF100) the
    # moment one does, and fixing that means editing outside the sentinels.
    ConfigurationError as ConfigurationError,
)

# isort: split
# (keeps the import above in its own statement, so adding a name to the one
#  below never makes ruff re-sort the two — that fix would be outside the
#  sentinels.)
from fastmcp_pvl_core import (
    JobsConfig,
    ServerConfig,
    TransferConfig,
    # Used by `_default_server_name` below, and re-exported so CONFIG-FROM-ENV
    # additions don't need a new import.  No `noqa: F401` — that factory makes
    # the import genuinely used, and a redundant directive fails RUF100.
    env,
    parse_bool,
)

_ENV_PREFIX = "SCHOLAR_MCP"


def _default_server_name() -> str:
    """``SCHOLAR_MCP_SERVER_NAME``, falling back to the project name.

    A module-level factory rather than a read inside `from_env`, for two
    reasons that both bite if it moves:

    - The generator AST-scans `ProjectConfig.from_env` for literal
      ``env(prefix, "SUFFIX")`` calls and turns each into a *domain* var.
      ``SCHOLAR_MCP_SERVER_NAME`` is already declared with template
      provenance in the template's `config-presentation.yml`, so a read in
      `from_env` would be discovered twice and fail generation with the
      duplicate-name error. `docs/design/config-migration.md` documents this
      case and prescribes exactly this workaround; the scan only walks
      `from_env`, so a module-level helper stays invisible to it.
    - As a ``default_factory`` the env read happens per construction, so
      ``ProjectConfig()`` still honours the environment while
      ``ProjectConfig(server_name=...)`` wins outright — which is the whole
      point of the field.
    """
    return env(_ENV_PREFIX, "SERVER_NAME", "scholar-mcp")


@dataclass(frozen=True)
class ProjectConfig:
    """Domain config for Scholar MCP.  Compose — don't inherit."""

    server: ServerConfig = field(default_factory=ServerConfig)

    # Template-owned, deliberately OUTSIDE the CONFIG-FIELDS sentinels: the
    # server's own name is part of the scaffold's contract with
    # `server.py`, which uses it for both `FastMCP(name=...)` and the shaped
    # instruction identity so the two cannot disagree.  Do not redeclare it
    # inside the block below.
    server_name: str = field(default_factory=_default_server_name)

    # CONFIG-FIELDS-START — add domain fields below; kept across copier update
    # Composed, not inherited — same rule as `server` above.  It lives inside
    # the domain block because the template does not wire jobs; scholar does
    # (see `tools.register_tools`).  Holding it here is also what
    # puts the SCHOLAR_MCP_JOBS_* vars in front of the config-surface
    # generator: `server_config_surface()` covers ServerConfig only.
    jobs: JobsConfig = field(default_factory=JobsConfig)
    # The transfer subsystem's knobs (link TTL default/max, post-success grace,
    # crashed-handler lease, per-upload cap) behind create_upload_link (#546)
    # and create_download_link (#356).
    # Composed as one field like `jobs`: the config-surface generator finds
    # the SCHOLAR_MCP_TRANSFER_* vars by AST-walking TransferConfig.from_env
    # and documents them from core's own field metadata.
    transfer: TransferConfig = field(
        default_factory=TransferConfig,
        metadata={"tags": ("transfer",)},
    )
    read_only: bool = field(
        default=True,
        metadata={
            "help": (
                "When true, write-tagged tools (PDF download and conversion "
                "cache writes) are hidden. Set false to enable them."
            ),
            "tags": ("mode", "readme"),
        },
    )
    s2_api_key: str | None = field(
        default=None,
        metadata={
            "help": (
                "Semantic Scholar API key. Optional but strongly recommended: "
                "a key has an introductory 1 req/s allowance; anonymous users "
                "share capacity and may be throttled. Request one at "
                "https://www.semanticscholar.org/product/api#api-key-form."
            ),
            "tags": ("s2", "readme"),
            # No wizard group: this is an entry-point variable, and ungrouped
            # fields render above the grouped sub-sections in the reference.
            "wizard": {"secret": True},
        },
    )
    docling_url: str | None = field(
        default=None,
        metadata={
            "help": (
                "Base URL of a running docling-serve instance for PDF "
                "conversion (e.g. http://localhost:5001). When unset, PDF "
                "conversion tools return an error."
            ),
            "tags": ("pdf", "readme"),
            "wizard": {"group": "PDF conversion"},
        },
    )
    docling_api_key: str | None = field(
        default=None,
        metadata={
            "help": (
                "API key for a docling-serve instance that requires one (its "
                "DOCLING_SERVE_API_KEY), sent as the X-Api-Key header on every "
                "request to it. Leave unset for an instance without a key."
            ),
            "tags": ("pdf",),
            "wizard": {"group": "PDF conversion", "secret": True},
        },
    )
    vlm_api_url: str | None = field(
        default=None,
        metadata={
            "help": (
                "OpenAI-compatible VLM endpoint for formula and figure "
                "enrichment during PDF conversion."
            ),
            "tags": ("pdf",),
            "wizard": {"group": "PDF conversion"},
        },
    )
    vlm_api_key: str | None = field(
        default=None,
        metadata={
            "help": "API key for the VLM endpoint.",
            "tags": ("pdf",),
            "wizard": {"group": "PDF conversion", "secret": True},
        },
    )
    vlm_model: str = field(
        default="gpt-4o",
        metadata={
            "help": "Model name to use with the VLM endpoint.",
            "tags": ("pdf",),
            "wizard": {"group": "PDF conversion"},
        },
    )
    vlm_params: str | None = field(
        default=None,
        metadata={
            "help": (
                "JSON object of extra request parameters for every VLM call, "
                "overriding the defaults, for a model that needs them (e.g. "
                '{"temperature": 1}).'
            ),
            "tags": ("pdf",),
            "wizard": {"group": "PDF conversion"},
        },
    )
    cache_dir: Path = field(
        default=Path("/data/scholar-mcp"),
        metadata={
            "help": (
                "Directory for the SQLite cache database (cache.db) and "
                "downloaded PDFs (pdfs/, md/)."
            ),
            "tags": ("cache", "readme"),
        },
    )
    contact_email: str | None = field(
        default=None,
        metadata={
            "help": (
                "Contact email for the OpenAlex polite pool (improves rate "
                "limits). Also enables Unpaywall lookups as a PDF fallback "
                "source, and lets Open Library requests run at about 1.7 per "
                "second instead of 0.9."
            ),
            "tags": ("enrichment", "readme"),
        },
    )
    openalex_api_key: str | None = field(
        default=None,
        metadata={
            "help": (
                "OpenAlex API key, sent as a Bearer token to OpenAlex only. "
                "Optional. Without a key, OpenAlex allows a smaller daily "
                "budget and fewer requests per second. Create one at "
                "https://openalex.org/settings/api-key."
            ),
            "tags": ("enrichment", "readme"),
            "wizard": {"secret": True},
        },
    )
    routes: str | None = field(
        default=None,
        metadata={
            "help": (
                "Which sources answer each capability you name, in order: "
                "`capability=provider,provider` entries separated by "
                "semicolons, such as `paper.lookup=s2,openalex`. A named route "
                "replaces the automatic one; the rest stay automatic. "
                "Automatically, OpenAlex answers a lookup first, or Semantic "
                "Scholar when it has a key and OpenAlex has none; a title "
                "match asks Semantic Scholar if it has a key, then CrossRef, "
                "then OpenAlex if it has a key; a search asks Semantic "
                "Scholar, then OpenAlex if it has a key. "
                "Capabilities: `paper.lookup`, `paper.lookup.batch`, "
                "`paper.search.known_item`, `paper.search.topical` and "
                "`paper.search.filtered`; "
                "providers: `s2`, `openalex` and "
                "`crossref`, which serves only `paper.search.known_item`. "
                "The server refuses to start "
                "on a name it does not know, or on a provider that does not "
                "serve the capability."
            ),
            "tags": ("enrichment",),
        },
    )
    epo_consumer_key: str | None = field(
        default=None,
        metadata={
            "help": (
                "EPO Open Patent Services consumer key. Optional; patent "
                "tools are hidden when unset. Register at "
                "https://developers.epo.org/user/register."
            ),
            "tags": ("patents",),
            "wizard": {"group": "Patents (EPO OPS)"},
        },
    )
    epo_consumer_secret: str | None = field(
        default=None,
        metadata={
            "help": (
                "EPO Open Patent Services consumer secret. Optional; patent "
                "tools are hidden when unset."
            ),
            "tags": ("patents",),
            "wizard": {"group": "Patents (EPO OPS)", "secret": True},
        },
    )
    google_books_api_key: str | None = field(
        default=None,
        metadata={
            "help": (
                "Google Books API key. Optional; book tools work "
                "unauthenticated at reduced rate limits."
            ),
            "tags": ("books",),
            "wizard": {"group": "Books", "secret": True},
        },
    )
    access_links: str | None = field(
        default=None,
        metadata={
            "help": (
                "Links to a paper through your library, offered when no PDF "
                "can be fetched and with each paper lookup: a JSON list of objects "
                "with a label and an http(s) URL template, in priority order. "
                "Placeholders: {doi}, {doi_url} (the encoded doi.org URL, for "
                "wrapping), {openurl} (OpenURL 1.0), {openurl_0_1} and "
                "{openurl_hybrid}. Unset means one doi.org link; an empty list "
                "turns links off. The server never opens these links. See the "
                "PDF conversion guide for examples."
            ),
            "tags": ("pdf",),
            "wizard": {"group": "Access links"},
        },
    )
    pdf_fetch_allow_private: bool = field(
        default=False,
        metadata={
            "help": (
                "When false (the default), a PDF download is refused if the "
                "host, or a redirect target, resolves to a loopback, private, "
                "link-local or other non-public address. This covers URLs the "
                "caller supplies and URLs taken from paper metadata. Set true "
                "to allow hosts on the server's own network, such as an "
                "intranet repository."
            ),
            "tags": ("pdf",),
            "wizard": {"group": "PDF conversion"},
        },
    )
    library_bib: Path | None = field(
        default=None,
        metadata={
            "help": (
                "Path of a BibTeX file describing documents you hold "
                "yourself, each named in its entry's file field. Read on "
                "first use and again whenever it changes. Unset turns the "
                "personal library off."
            ),
            "tags": ("library",),
            "wizard": {"group": "Personal library"},
        },
    )
    library_root: Path | None = field(
        default=None,
        metadata={
            "help": (
                "Folder that relative paths in the BibTeX file field resolve "
                "against. Unset means the folder holding the BibTeX file."
            ),
            "tags": ("library",),
            "wizard": {
                "group": "Personal library",
                "dockerVolume": "/data/library",
                "dockerVolumeReadOnly": True,
            },
        },
    )
    docling_timeout_s: float = field(
        default=600.0,
        metadata={
            "help": (
                "Seconds to wait for docling-serve to finish one PDF "
                "conversion, queueing included, before the tool reports a "
                "failure. Raise it for a slow or shared docling-serve, such "
                "as a CPU-only instance with one worker."
            ),
            "tags": ("pdf",),
            "wizard": {"group": "PDF conversion"},
        },
    )
    # Populated from SCHOLAR_GITHUB_TOKEN (not SCHOLAR_MCP_GITHUB_TOKEN) — the
    # conventional GitHub-tooling env name users expect. The non-prefixed read
    # is invisible to the domain env-var scan, so the var is declared in
    # config-presentation.domain.yml instead of via field metadata.
    github_token: str | None = None

    @property
    def epo_configured(self) -> bool:
        """True when both EPO OPS credentials are set."""
        return (
            self.epo_consumer_key is not None and self.epo_consumer_secret is not None
        )

    @staticmethod
    def _optional_path(value: str | None) -> Path | None:
        """Return *value* as a path, or ``None`` when it is unset or empty.

        Args:
            value: The raw env value.

        Returns:
            The path, or ``None`` for an unset or empty value.
        """
        return Path(value) if value else None

    @staticmethod
    def _seconds(value: str | None, default: float, name: str) -> float:
        """Parse a duration in seconds from an env value.

        Args:
            value: The raw env value; unset or empty means *default*.
            default: The duration when the variable is unset.
            name: The variable's suffix, named in the error.

        Returns:
            The duration in seconds.

        Raises:
            ConfigurationError: If *value* is not a number.
        """
        if not value:
            return default
        try:
            return float(value)
        except ValueError:
            raise ConfigurationError(
                f"{_ENV_PREFIX}_{name} must be a number of seconds, got {value!r}"
            ) from None

    # CONFIG-FIELDS-END

    def __post_init__(self) -> None:
        """Validate composed domain fields.  Raise ``ConfigurationError`` when invalid.

        ``ConfigurationError`` is what ``serve`` turns into its one-line
        ``ERROR: configuration error: ...`` exit; any other exception,
        ``ValueError`` included, escapes as a full traceback.  Name the
        variable and the problem in the message.

        This hook checks *values* — bounds, formats, cross-field rules.  A
        variable that must be *set* belongs on ``env(..., required=True)`` in
        CONFIG-FROM-ENV instead: that refuses at startup and marks the var
        required in the generated docs.  Never refuse an empty required field
        here — tests and programmatic callers construct ``ProjectConfig(...)``
        directly, without the environment.

        Runs on EVERY construction path — ``from_env`` and a direct
        ``ProjectConfig(field=...)`` alike.  That is what makes this the right
        home for a field invariant: ``env_float`` / ``env_int`` bounds check
        only the *env-sourced* value, never the default, so a direct
        construction slips past them.  They also cannot express an exclusive
        bound (their ``minimum`` / ``maximum`` are inclusive, so "must be > 0"
        lets ``0`` through) or a cross-field rule (A requires B,
        mutually-exclusive pairs).  All three belong here.

        The dataclass is ``frozen=True``: read fields freely, but plain
        assignment raises.  To *normalise* rather than merely check, use
        ``object.__setattr__(self, "name", value)``.
        """
        # CONFIG-VALIDATE-START — validate domain fields below; kept across copier update
        from ._access_links import parse_access_link_templates

        try:
            parse_access_link_templates(self.access_links)
        except ValueError as exc:
            raise ConfigurationError(
                f"SCHOLAR_MCP_ACCESS_LINKS is invalid: {exc}"
            ) from None
        from ._docling_client import parse_vlm_params

        try:
            parse_vlm_params(self.vlm_params)
        except ValueError as exc:
            raise ConfigurationError(
                f"SCHOLAR_MCP_VLM_PARAMS is invalid: {exc}"
            ) from None
        from ._paper_providers import paper_routes

        try:
            paper_routes(
                self.routes,
                s2_keyed=self.s2_api_key is not None,
                openalex_keyed=self.openalex_api_key is not None,
            )
        except ValueError as exc:
            raise ConfigurationError(f"SCHOLAR_MCP_ROUTES is invalid: {exc}") from None
        if not 0 < self.docling_timeout_s < float("inf"):
            raise ConfigurationError(
                "SCHOLAR_MCP_DOCLING_TIMEOUT_S must be a positive number of "
                f"seconds, got {self.docling_timeout_s}"
            )
        # CONFIG-VALIDATE-END

    @classmethod
    def from_env(cls) -> ProjectConfig:
        """Load :class:`ProjectConfig` from ``SCHOLAR_MCP_*`` env vars."""
        return cls(
            server=ServerConfig.from_env(_ENV_PREFIX),
            # CONFIG-FROM-ENV-START — populate domain fields below; kept across copier update
            jobs=JobsConfig.from_env(_ENV_PREFIX),
            transfer=TransferConfig.from_env(_ENV_PREFIX),
            read_only=parse_bool(env(_ENV_PREFIX, "READ_ONLY", "true")),
            s2_api_key=env(_ENV_PREFIX, "S2_API_KEY"),
            docling_url=env(_ENV_PREFIX, "DOCLING_URL"),
            docling_api_key=env(_ENV_PREFIX, "DOCLING_API_KEY"),
            docling_timeout_s=cls._seconds(
                env(_ENV_PREFIX, "DOCLING_TIMEOUT_S"), 600.0, "DOCLING_TIMEOUT_S"
            ),
            vlm_api_url=env(_ENV_PREFIX, "VLM_API_URL"),
            vlm_api_key=env(_ENV_PREFIX, "VLM_API_KEY"),
            vlm_model=env(_ENV_PREFIX, "VLM_MODEL", "gpt-4o") or "gpt-4o",
            vlm_params=env(_ENV_PREFIX, "VLM_PARAMS"),
            cache_dir=Path(
                env(_ENV_PREFIX, "CACHE_DIR", "/data/scholar-mcp")
                or "/data/scholar-mcp"
            ),
            contact_email=env(_ENV_PREFIX, "CONTACT_EMAIL"),
            openalex_api_key=env(_ENV_PREFIX, "OPENALEX_API_KEY"),
            routes=env(_ENV_PREFIX, "ROUTES"),
            epo_consumer_key=env(_ENV_PREFIX, "EPO_CONSUMER_KEY"),
            epo_consumer_secret=env(_ENV_PREFIX, "EPO_CONSUMER_SECRET"),
            google_books_api_key=env(_ENV_PREFIX, "GOOGLE_BOOKS_API_KEY"),
            access_links=env(_ENV_PREFIX, "ACCESS_LINKS"),
            pdf_fetch_allow_private=parse_bool(
                env(_ENV_PREFIX, "PDF_FETCH_ALLOW_PRIVATE", "false")
            ),
            library_bib=cls._optional_path(env(_ENV_PREFIX, "LIBRARY_BIB")),
            library_root=cls._optional_path(env(_ENV_PREFIX, "LIBRARY_ROOT")),
            # SCHOLAR_GITHUB_TOKEN — see the github_token field comment above.
            github_token=os.environ.get("SCHOLAR_GITHUB_TOKEN") or None,
            # CONFIG-FROM-ENV-END
        )
