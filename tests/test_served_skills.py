"""Skills bundled under the package's ``skills/`` folder are served (template-owned).

``make_server`` hands the folder to pvl-core's ``register_skills``; this
module checks what a client then sees, for whatever skills the project
bundles.  With none, the parametrised tests are skipped (an empty parameter
set) and the list test asserts the server advertises no skills extension.

The size limits are what Claude Code scans in a served skill; see pvl-core's
``docs/reference/fastmcp-skills.md``.

The template's own CI copies one demo skill in and requires ``4 passed``
from this module, so a test added here changes that count.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client
from fastmcp.skills import Skill, SkillsClientExtension

import scholar_mcp
from scholar_mcp.server import make_server

if TYPE_CHECKING:
    from fastmcp import FastMCP

SKILLS_ROOT = Path(scholar_mcp.__file__).parent / "skills"
# register_skills skips hidden folders; Path.glob does not, so skip them here.
BUNDLED = sorted(
    p.parent.name
    for p in SKILLS_ROOT.glob("*/SKILL.md")
    if not p.parent.name.startswith(".")
)
# Claude Code's scan limits per served skill: pvl-core's
# docs/reference/fastmcp-skills.md, "Claude Code as the client".
MAX_FILE_BYTES = 100_000
MAX_SKILL_BYTES = 400_000
EXTENSION_ID = "io.modelcontextprotocol/skills"
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _docs_reference_env() -> dict[str, str]:
    """Return the ``[tool.docs-reference.env]`` table of ``pyproject.toml``."""
    try:
        data = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text("utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    table = data.get("tool", {}).get("docs-reference", {}).get("env", {})
    return {str(key): str(value) for key, value in table.items()}


def _preset_contract_env(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Set every variable the project's ``config_contract_env`` returns.

    The fixture in the project's ``tests/conftest.py`` supplies values for
    the variables its ``from_env`` reads with ``env(..., required=True)``.
    Resolved via ``getfixturevalue`` so a ``conftest.py`` that predates the
    fixture keeps passing with nothing preset.  Repeated verbatim in every
    template-owned test that builds from the environment rather than
    imported: a sibling import only resolves when ``tests/`` is not a package.
    """
    try:
        env = request.getfixturevalue("config_contract_env")
    except pytest.FixtureLookupError:
        return
    for key, value in dict(env).items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def widest_server(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> FastMCP:
    """Build the every-tool-visible server ``scripts/gen_reference.py`` uses.

    Sets each ``[tool.docs-reference.env]`` entry, then the project's
    ``config_contract_env``, and builds for the HTTP transport.  Sync,
    because ``finalize_instructions`` refuses to run in a running event loop.
    """
    for key, value in _docs_reference_env().items():
        monkeypatch.setenv(key, value)
    _preset_contract_env(request, monkeypatch)
    return make_server(transport="http")


def _client(server: FastMCP) -> Client[Any]:
    return Client(server, extensions=[SkillsClientExtension()])


async def test_skills_list_names_the_bundled_skills(widest_server: FastMCP) -> None:
    """The served skills are exactly the folders bundled in the package."""
    async with _client(widest_server) as client:
        capabilities = client.server_capabilities
        extensions = (capabilities.extensions if capabilities else None) or {}
        if not BUNDLED:
            assert EXTENSION_ID not in extensions
            return
        served = sorted(s.frontmatter.name for s in await client.list_skills())
    assert served == BUNDLED, (
        "the served skills differ from the bundled folders; a skill whose "
        "requires-tools names a tool the widest server hides is not served "
        "(expose that tool in [tool.docs-reference.env])"
    )


@pytest.mark.parametrize("folder", BUNDLED)
async def test_skill_reads_back_byte_for_byte(
    widest_server: FastMCP, folder: str
) -> None:
    """Every file a client reads equals the file on disk."""
    async with _client(widest_server) as client:
        skill = await client.read_skill(f"skill://{folder}/SKILL.md")
    on_disk = {
        path.relative_to(SKILLS_ROOT / folder).as_posix(): path.read_bytes()
        for path in (SKILLS_ROOT / folder).rglob("*")
        if path.is_file()
    }
    assert dict(skill.files) == on_disk


@pytest.mark.parametrize("folder", BUNDLED)
def test_skill_fits_claude_scan_limits(folder: str) -> None:
    """Claude Code refuses to load a skill past its per-file or per-skill scan.

    Conservative: it counts every file, although Claude does not count some
    types (images, fonts, lock files), so a skill that passes here fits.
    """
    sizes = {
        path: path.stat().st_size
        for path in (SKILLS_ROOT / folder).rglob("*")
        if path.is_file()
    }
    assert max(sizes.values()) <= MAX_FILE_BYTES, f"{folder}: a file is too large"
    assert sum(sizes.values()) <= MAX_SKILL_BYTES, f"{folder}: skill is too large"


@pytest.mark.parametrize("folder", BUNDLED)
async def test_required_tools_are_exposed_by_the_widest_server(
    widest_server: FastMCP, folder: str
) -> None:
    """A skill's ``requires-tools`` all name tools the widest server exposes."""
    metadata = Skill.from_directory(SKILLS_ROOT / folder).frontmatter.root.get(
        "metadata"
    )
    required = metadata.get("requires-tools", "") if isinstance(metadata, dict) else ""
    wanted = str(required).split()
    async with Client(widest_server) as client:
        registered = {tool.name for tool in await client.list_tools()}
    unknown = sorted(set(wanted) - registered)
    assert not unknown, (
        f"skill {folder!r} requires tools the widest-surface server does not "
        f"expose: {unknown}; if they are hidden by default, expose them in "
        "[tool.docs-reference.env]"
    )
