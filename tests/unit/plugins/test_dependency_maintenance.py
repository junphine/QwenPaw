# -*- coding: utf-8 -*-
# pylint: disable=protected-access
"""Windows long-path handling for shared-environment coordination I/O.

The hashed identity directory plus the ``.dependencies-readers`` namespace and
``<pid>-<uuid>.lease`` files routinely exceed the 260-character Win32 limit
when Windows long paths are disabled (the default). The coordination helpers
must switch to ``\\\\?\\`` extended-length paths at the I/O boundary so the
resulting ``CreateFileW`` error never surfaces as ``FileNotFoundError``.
"""

import importlib.util
import os

import pytest

from qwenpaw.plugins import dependency_maintenance as maintenance

_WINDOWS = os.name == "nt"

pytestmark = pytest.mark.skipif(
    not _WINDOWS,
    reason="Windows-only: MAX_PATH long-path handling",
)


def _fresh_module():
    """Reload the stdlib-only module so ``state_root`` can be reselected."""
    spec = importlib.util.spec_from_file_location(
        "fresh_dependency_maintenance",
        maintenance.__file__,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_io_path_only_extends_long_absolute_paths():
    fresh = _fresh_module()

    short = str(fresh._io_path("C:\\qwenpaw\\state"))
    assert short == "C:\\qwenpaw\\state"

    long_body = "a" * 300
    extended = str(fresh._io_path("C:\\" + long_body))
    assert extended == "\\\\?\\C:\\" + long_body

    unc = str(fresh._io_path("\\\\server\\share\\" + long_body))
    assert unc == "\\\\?\\UNC\\server\\share\\" + long_body

    already = str(fresh._io_path("\\\\?\\C:\\" + long_body))
    assert already == "\\\\?\\C:\\" + long_body


def test_lease_creation_over_max_path(tmp_path, monkeypatch):
    fresh = _fresh_module()

    # An explicit coordination root pushes the hashed lease path well past
    # MAX_PATH, while the readers directory may remain under the threshold.
    state_root = tmp_path / ("x" * 130)
    state_root.mkdir(parents=True, exist_ok=True)
    site = tmp_path / "site"
    site.mkdir()

    monkeypatch.setenv(fresh._STATE_ENV, str(state_root))

    lease = fresh._io_path(
        fresh._readers_dir(site) / (str(os.getpid()) + "-" + "0" * 32 + ".lease"),
    )
    assert len(os.fspath(lease)) > 259
    assert str(lease).startswith("\\\\?\\")

    fresh.lease_environment([site])
    try:
        assert any(
            row["pid"] == os.getpid() for row in fresh.live_readers([site])
        )
        assert list(fresh._io_path(fresh._readers_dir(site)).glob("*.lease"))
    finally:
        fresh._close_readers()

    assert fresh.live_readers([site]) == []
