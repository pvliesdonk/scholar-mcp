"""Test ``Jobs`` that remember the settings they were built with.

A test app registers its S2 tools with a :class:`JobsConfig` of its own, and
that config, not the one inside ``Jobs``, sets when a slow call is promoted
to a job. An app that hard-codes the config promotes at that deadline
whichever ``jobs`` fixture the test passed, so a test asking for
``slow_jobs`` could still receive a job handle on a slow runner (#982).
Building the app with :func:`config_of` keeps the two in step.
"""

from __future__ import annotations

import weakref

from fastmcp_pvl_core import Jobs, JobsConfig, ServerConfig, build_jobs

_CONFIGS: weakref.WeakKeyDictionary[Jobs, JobsConfig] = weakref.WeakKeyDictionary()


def memory_jobs(config: JobsConfig) -> Jobs:
    """Build a memory-backed :class:`Jobs` and remember its settings.

    Args:
        config: The job settings.

    Returns:
        A ``Jobs`` whose settings :func:`config_of` returns.
    """
    jobs = build_jobs(ServerConfig(kv_store_url="memory://"), config)
    _CONFIGS[jobs] = config
    return jobs


def config_of(jobs: Jobs) -> JobsConfig:
    """Return the settings *jobs* was built with by :func:`memory_jobs`.

    Args:
        jobs: A ``Jobs`` from :func:`memory_jobs`, such as the ``jobs`` or
            ``slow_jobs`` fixture.

    Returns:
        The settings it was built with.

    Raises:
        KeyError: When *jobs* was not built by :func:`memory_jobs`.
    """
    return _CONFIGS[jobs]
