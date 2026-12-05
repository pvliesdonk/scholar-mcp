"""Download links for PDFs this server holds (#356).

A path a PDF tool returns names a file on the server's disk, which a client
on another machine cannot open. ``create_download_link`` mints a one-time
HTTP link for such a PDF through the transfer route the upload links use:
pvl-core mounts one ``/transfer/{token}`` route with one sink, so
:class:`PdfTransferSink` serves both directions. Only PDFs under the cache's
``pdfs`` folder or the personal library's root are served, checked when the
link is minted and again when it is fetched. See
``docs/design/personal-library.md``.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import math
import os
from pathlib import Path
from stat import S_ISREG
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError
from fastmcp_pvl_core import (
    TransferForbiddenError,
    TransferReadResult,
    TransferResourceGoneError,
    add_transfer_workflow,
    build_transfer_links,
    tool_boundary,
)

from ._library import _PDF_HEADER_WINDOW, PersonalLibrary, is_pdf_head
from ._library_copies import document_problem
from ._tools_upload import UPLOAD_TOOL, PdfUploadSink, register_upload_tool

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fastmcp import FastMCP
    from fastmcp_pvl_core import TransferLinks

    from .config import ProjectConfig

DOWNLOAD_TOOL = "create_download_link"
# The reference page the tool is listed on (scripts/gen_reference.py).
_GROUP = "group:full-text"

# O_NONBLOCK keeps a FIFO swapped in after minting from blocking the open; the
# fstat below then refuses it. O_NOFOLLOW refuses a final symlink swapped in
# after the containment check resolved the path.
_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)

logger = logging.getLogger(__name__)


def served_roots(config: ProjectConfig) -> tuple[Path, ...]:
    """Return the folders whose PDFs download links may serve, resolved.

    The cache's ``pdfs`` folder always; the personal library's root only when
    a ``.bib`` is configured, derived by :class:`PersonalLibrary` itself so the
    two cannot disagree about where the library lives.

    Args:
        config: The server's configuration.

    Returns:
        The absolute, symlink-free folders.
    """
    roots = [(config.cache_dir / "pdfs").resolve()]
    if config.library_bib is not None:
        roots.append(PersonalLibrary(config.library_bib, config.library_root).root)
    return tuple(roots)


def _contained(path: str, roots: tuple[Path, ...]) -> Path | None:
    """Resolve *path* and return it when it lies inside one of *roots*.

    Symlinks and ``..`` are resolved first, so neither can lead out of a
    root; a relative path resolves against the working directory, as the
    tools that return one built it.

    Args:
        path: The path to check.
        roots: Resolved folders, from :func:`served_roots`.

    Returns:
        The resolved path, or ``None`` when it is outside every root or is
        not a usable path at all.
    """
    try:
        resolved = Path(path).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if any(resolved.is_relative_to(root) for root in roots):
        return resolved
    return None


def _servable(path: str, roots: tuple[Path, ...]) -> Path:
    """Return the PDF *path* names, or refuse it as the tool's caller sees it.

    Args:
        path: The path the caller passed.
        roots: Resolved folders, from :func:`served_roots`.

    Returns:
        The resolved path of a readable PDF inside a root.

    Raises:
        ToolError: At INFO for a path outside the roots, a missing file or
            one that is not a PDF; at the default ERROR level for a PDF the
            server cannot read, which only the operator can fix.
    """
    target = _contained(path, roots)
    if target is None:
        raise ToolError(
            f"'{path}' is not in this server's PDF cache or personal library, "
            f"and {DOWNLOAD_TOOL} serves only those. Pass a PDF path exactly "
            "as one of these returned it: path from fetch_paper_pdf; pdf_path "
            "from fetch_and_convert, fetch_pdf_by_url or create_upload_link; "
            "file_path from search_library.",
            log_level=logging.INFO,
        )
    problem = document_problem(target)
    if problem == "missing":
        raise ToolError(
            f"No file at '{path}' any more. Call the tool that returned this "
            f"path again for a current one, then call {DOWNLOAD_TOOL} with it.",
            log_level=logging.INFO,
        )
    if problem == "not_pdf":
        raise ToolError(
            f"'{path}' is not a PDF, and {DOWNLOAD_TOOL} serves PDFs only. "
            "Tell the user this document cannot be downloaded through it.",
            log_level=logging.INFO,
        )
    if problem == "unreadable":
        logger.warning("pdf_download_refused reason=unreadable path=%s", target)
        raise ToolError(
            "This server cannot read that PDF. The request was fine; tell the "
            "user, since only the server's operator can fix this."
        )
    return target


def _read_regular(target: Path) -> bytes:
    """Read a regular file whole, from one open, refusing anything else.

    Args:
        target: A resolved path.

    Returns:
        The file's bytes.

    Raises:
        FileNotFoundError: The file is absent, a path component is not a
            folder, or it is not a regular file.
        OSError: The file cannot be opened or read otherwise.
    """
    try:
        fd = os.open(target, _OPEN_FLAGS)
    except NotADirectoryError as exc:
        raise FileNotFoundError(str(target)) from exc
    # Checked on the descriptor before wrapping it: opening a folder as a
    # file object raises before any check inside the wrapper could run.
    if not S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise FileNotFoundError(str(target))
    with os.fdopen(fd, "rb") as fh:
        return fh.read()


def _unreadable(target: Path, exc: OSError) -> TransferForbiddenError:
    """Log why an existing served file could not be read, and say it as a 403.

    ``ELOOP`` means a symbolic link was swapped in after the containment
    check resolved the path, which ``O_NOFOLLOW`` refuses; anything else
    (a permission error, an I/O error) is a file only the operator can fix.

    Args:
        target: The resolved path that failed.
        exc: The error opening or reading it raised.

    Returns:
        The refusal to raise.
    """
    if exc.errno == errno.ELOOP:
        logger.info("pdf_download_refused reason=symlink path=%s", target)
        return TransferForbiddenError("the file is now a symbolic link")
    logger.warning(
        "pdf_download_refused reason=unreadable path=%s error=%s",
        target,
        type(exc).__name__,
    )
    return TransferForbiddenError("the server cannot read the file")


def _read_served(handle: str, roots: tuple[Path, ...]) -> bytes:
    """Read the PDF a download link names, checking it again first.

    The file may have moved, changed or been swapped for a symlink since the
    link was minted, so containment is resolved anew and the bytes served
    are the ones checked for the PDF marker.

    Args:
        handle: The resolved path the link was minted for.
        roots: Resolved folders, from :func:`served_roots`.

    Returns:
        The PDF's bytes.

    Raises:
        TransferForbiddenError: The path now resolves outside every root,
            is now a symbolic link, or cannot be opened or read.
        TransferResourceGoneError: The file is gone or is no longer a PDF.
    """
    target = _contained(handle, roots)
    if target is None:
        logger.info("pdf_download_refused reason=outside_roots path=%s", handle)
        raise TransferForbiddenError("the file is no longer in a served folder")
    try:
        body = _read_regular(target)
    except FileNotFoundError:
        logger.info("pdf_download_refused reason=missing path=%s", target)
        raise TransferResourceGoneError("the file is gone") from None
    except OSError as exc:
        raise _unreadable(target, exc) from None
    if not is_pdf_head(body[:_PDF_HEADER_WINDOW]):
        logger.info("pdf_download_refused reason=not_pdf path=%s", target)
        raise TransferResourceGoneError("the file is no longer a PDF")
    logger.info("pdf_download_served path=%s bytes=%d", target, len(body))
    return body


class PdfTransferSink:
    """The transfer route's sink: uploads to the cache, downloads of held PDFs.

    pvl-core mounts one route with one sink, and its token store matches a
    link's kind on claim, so :meth:`write` only ever sees an upload handle
    (a file stem) and :meth:`read` only a download handle (a resolved path).

    Args:
        uploads: The sink that stores uploaded PDFs.
        roots: The folders downloads may come from, from :func:`served_roots`.
    """

    def __init__(self, uploads: PdfUploadSink, roots: tuple[Path, ...]) -> None:
        self._uploads = uploads
        self._roots = roots

    async def write(self, handle: str, body: bytes) -> Mapping[str, Any]:
        """Store an uploaded PDF; see :meth:`PdfUploadSink.write`.

        Args:
            handle: The file stem the upload link was minted for.
            body: The uploaded bytes.

        Returns:
            ``{"pdf_path": ..., "bytes": ...}`` for the stored file.
        """
        return await self._uploads.write(handle, body)

    async def read(self, handle: str) -> TransferReadResult:
        """Serve the PDF a download link was minted for.

        Args:
            handle: The resolved path the link was minted for.

        Returns:
            The bytes, served as ``application/pdf`` under the file's name.

        Raises:
            TransferForbiddenError: 403 when the path now resolves outside
                the served folders, is now a symbolic link, or cannot be
                opened or read.
            TransferResourceGoneError: 410 when the file is gone or is no
                longer a PDF. pvl-core releases the link on either.
        """
        body = await asyncio.to_thread(_read_served, handle, self._roots)
        return TransferReadResult(body, "application/pdf", Path(handle).name)


def _check_ttl(ttl_s: float | None) -> None:
    """Refuse a link lifetime that is not a number above 0.

    NaN is named apart because it compares false with everything, so
    ``ttl_s <= 0`` alone would let it through.

    Args:
        ttl_s: The lifetime the caller passed; ``None`` means the default.

    Raises:
        ToolError: At INFO for NaN, 0 or a negative lifetime.
    """
    if ttl_s is None:
        return
    if math.isnan(ttl_s) or ttl_s <= 0:
        raise ToolError(
            f"ttl_s must be greater than 0, got {ttl_s}; omit it to use "
            "the server's default link lifetime.",
            log_level=logging.INFO,
        )


def register_download_tool(
    mcp: FastMCP, links: TransferLinks, roots: tuple[Path, ...]
) -> None:
    """Register ``create_download_link`` on *mcp*, minting through *links*.

    Called from :func:`wire_transfer_links` with the upload tool, so it
    exists on an HTTP transport with a public base URL only. Minting checks one
    file, so the tool cannot run long and is registered directly.

    Args:
        mcp: The server to register on.
        links: The minter :func:`fastmcp_pvl_core.build_transfer_links`
            returned for this server.
        roots: The folders it may serve from, from :func:`served_roots`; the
            same tuple the sink re-checks against.
    """

    async def create_download_link(
        path: str, ttl_s: float | None = None
    ) -> dict[str, Any]:
        """Create a one-time link for downloading a PDF this server holds.

        Use it when the user, or a program on another machine, needs the
        file itself rather than its text. The file travels by one HTTP GET
        to the returned URL, outside the conversation; never read it into
        the conversation. It serves PDFs in this server's PDF cache and
        personal library.

        Args:
            path: Path of a PDF on this server, exactly as returned: path
                from fetch_paper_pdf; pdf_path from fetch_and_convert,
                fetch_pdf_by_url or create_upload_link; file_path from
                search_library.
            ttl_s: Link lifetime in seconds. Omit it for the server default.
                Values above the server's maximum are capped.

        Returns:
            ``url``, ``expires_in_s`` and ``filename``, the name the file is
            served under.
        """
        _check_ttl(ttl_s)
        target = await asyncio.to_thread(_servable, path, roots)
        link = await links.mint_download(str(target), ttl_s)
        logger.info("pdf_download_link_minted path=%s", target)
        return {**link, "filename": target.name}

    mcp.tool(
        name=DOWNLOAD_TOOL,
        # Hidden in read-only mode with the upload tool it shares a route
        # with: a read-only deployment exposes no transfer links (#356).
        tags={_GROUP, "write"},
        annotations={
            "title": "Create PDF Download Link",
            # It changes no file; the link token is its only state.
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    )(tool_boundary(create_download_link))


def wire_transfer_links(mcp: FastMCP, config: ProjectConfig, transport: str) -> None:
    """Register the PDF upload and download link tools when they can work.

    The links need the HTTP transport, which serves the ``/transfer/{token}``
    route, and a public base URL to build them from. A missing base URL does
    not stop the server: it starts without the two tools and logs
    ``pdf_transfer_disabled``, because ``.env.example`` ships the base URL
    commented out and a refusal to start would break existing HTTP
    deployments on upgrade. Both directions share one route, one sink and one
    token store, as pvl-core mounts one route per server.

    Args:
        mcp: The server to register on.
        config: The server's configuration.
        transport: The transport the server runs on.
    """
    if transport == "stdio":
        return
    if not config.server.base_url:
        logger.info("pdf_transfer_disabled reason=%s", "base_url_unset")
        return
    # One tuple for the download tool and the sink, so the check at minting
    # and the re-check at download cannot disagree.
    roots = served_roots(config)
    links = build_transfer_links(
        mcp,
        config.server,
        config.transfer,
        sink=PdfTransferSink(PdfUploadSink(config.cache_dir / "pdfs"), roots),
    )
    register_upload_tool(mcp, links)
    register_download_tool(mcp, links, roots)
    # One snippet for both: the two tools are shown and hidden together, and
    # pvl-core's joint wording is shorter than two single-tool ones.
    add_transfer_workflow(mcp, upload_tool=UPLOAD_TOOL, download_tool=DOWNLOAD_TOOL)
