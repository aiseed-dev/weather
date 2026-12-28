# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""Which NetCDF library the desktop app and the publishers use.

nc4rs (netcdf-rust, no C) is used where it is installed. The publisher runs
on a server whose environment is maintained separately and may not have it
yet, so everything here falls back to netCDF4 instead of failing.

Files that leave this machine are still written with netCDF4: nc4rs 0.1.0
files read the same in xarray, but strangers would see two differences in
the C library (see ``PACKS_WITH_NC4RS``).
"""
from __future__ import annotations

import functools
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# nc4rs 0.1.0 stores text attributes one byte longer than netCDF4 (the
# trailing NUL is counted by nc_inq_attlen, visible to C and Fortran
# readers) and does not record variable creation order (netCDF4 and ncdump
# list the variables alphabetically). Turn on once a release fixes both.
PACKS_WITH_NC4RS = False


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


def write_pack(ds, path: Path, encoding: dict) -> None:
    """Write a file that is distributed to other people."""
    lib = nc4rs_module() if PACKS_WITH_NC4RS else None
    if not lib:
        ds.to_netcdf(path, format="NETCDF4", encoding=encoding)
        return
    # Without chunksizes nc4rs picks its own; netCDF4 through xarray stores
    # one chunk per field, and readers must not see the layout change.
    encoding = {name: {"chunksizes": ds[name].shape, **enc} for name, enc in encoding.items()}
    lib.to_netcdf(ds, path, encoding=encoding)
