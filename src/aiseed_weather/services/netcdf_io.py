# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""Which NetCDF library the desktop app and the publishers use.

nc4rs (netcdf-rust, no C) is used where it is installed. The publisher runs
on a server whose environment is maintained separately and may not have it
yet, so everything here falls back to netCDF4 instead of failing.

Forecast packs need nc4rs 0.1.1 or later. 0.1.0 stored text attributes one
byte longer than netCDF4 and did not record variable creation order, which
readers of the C library could see.
"""
from __future__ import annotations

import functools
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# Older releases write files that strangers can tell apart (see above).
PACK_MIN_VERSION = (0, 1, 1)


@functools.cache
def nc4rs_module():
    """The nc4rs module, or None when this environment does not have it."""
    try:
        import nc4rs
    except ImportError as e:
        logger.info("nc4rs is not available (%s); using netCDF4", e)
        return None
    return nc4rs


def xarray_engine() -> str | None:
    """``engine=`` for ``xr.open_dataset``; None keeps xarray's own choice."""
    return "nc4rs" if nc4rs_module() else None


def open_file(path: Path):
    """A netCDF4-style ``Dataset`` opened for reading."""
    lib = nc4rs_module()
    if lib:
        return lib.Dataset(str(path))
    import netCDF4

    return netCDF4.Dataset(path)


def write_cache(ds, path: Path) -> None:
    """Write a file that only this app reads."""
    lib = nc4rs_module()
    if lib:
        lib.to_netcdf(ds, path)
    else:
        ds.to_netcdf(path, format="NETCDF4")


def _can_write_packs(lib) -> bool:
    try:
        return tuple(int(x) for x in lib.__version__.split(".")[:3]) >= PACK_MIN_VERSION
    except ValueError:
        return False


def write_pack(ds, path: Path, encoding: dict) -> None:
    """Write a file that is distributed to other people."""
    lib = nc4rs_module()
    if not lib or not _can_write_packs(lib):
        ds.to_netcdf(path, format="NETCDF4", encoding=encoding)
        return
    # Without chunksizes nc4rs picks its own; netCDF4 through xarray stores
    # one chunk per field, and readers must not see the layout change.
    encoding = {name: {"chunksizes": ds[name].shape, **enc} for name, enc in encoding.items()}
    lib.to_netcdf(ds, path, encoding=encoding)
