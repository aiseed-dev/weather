<!-- netcdf-c への報告の下書き（2026-12-16、Opus）。本人が GitHub の Unidata/netcdf-c に出す。
     題名は下の 1 行目。本文はその後ろ。repro.c は同じフォルダーにある（本文にも全文を入れてある）。 -->

**Title:** NC4_get_vars returns misplaced data and leaves part of the buffer uninitialized (NC_NOERR) when reading past a variable's written extent along a second unlimited dimension

### Summary

A variable has two unlimited dimensions. Another variable grows those dimensions. The first variable is then read with `nc_get_vara` over a region that extends past its own written extent.

`nc_get_vara` returns `NC_NOERR`, but the result is wrong:

- The values that are present come back packed contiguously, as if the requested block were only as wide as the written part. They are not placed at their positions in the requested shape.
- Only `Π(fill_value_size[d] or 1)` fill values are written after them.
- The rest of the caller's buffer is left untouched, so it holds uninitialized memory.

Reading the same region one row at a time returns the correct result. This is why `ncdump` looks right.

### Versions

- netcdf-c 4.10.1, HDF5 2.2.0 (conda-forge, Linux x86_64). Also seen with 4.9.2.
- The code path is unchanged on `main` as of 2026-12-16 (`libhdf5/hdf5var.c`, last changed in 65f42937).

### Reproduce

`repro.c` (build: `cc repro.c -lnetcdf -o repro`):

```c
/* nc_get_vara on a variable with two unlimited dimensions, reading past the
 * variable's own written extent (the dimensions were grown by another variable).
 * Expected: cells outside the written region come back as _FillValue.
 * Actual (4.9.2 .. 4.10.x): data is packed with the wrong stride and part of the
 * buffer is left untouched, with NC_NOERR. */
#include <netcdf.h>
#include <stdio.h>
#include <stdlib.h>
#define CHK(e) do { int s_ = (e); if (s_) { fprintf(stderr, "%s: %s\n", #e, nc_strerror(s_)); exit(1); } } while (0)
enum { NS = 5, ND = 10, ES = 3, ED = 8 };
int main(void) {
    int nc, ds, dd, va, vb, dims[2];
    short fill = -32768;
    size_t ch[2] = {4, 5};
    CHK(nc_create("repro.nc", NC_NETCDF4 | NC_CLOBBER, &nc));
    CHK(nc_def_dim(nc, "s", NC_UNLIMITED, &ds));
    CHK(nc_def_dim(nc, "d", NC_UNLIMITED, &dd));
    dims[0] = ds; dims[1] = dd;
    CHK(nc_def_var(nc, "a", NC_SHORT, 2, dims, &va));
    CHK(nc_def_var(nc, "b", NC_SHORT, 2, dims, &vb));
    CHK(nc_def_var_fill(nc, va, 0, &fill));
    CHK(nc_def_var_fill(nc, vb, 0, &fill));
    CHK(nc_def_var_chunking(nc, va, NC_CHUNKED, ch));
    CHK(nc_def_var_chunking(nc, vb, NC_CHUNKED, ch));
    CHK(nc_enddef(nc));
    /* b: write a 3 x 8 block */
    short blk[ES][ED];
    for (int i = 0; i < ES; i++) for (int j = 0; j < ED; j++) blk[i][j] = (short)(100 * i + j);
    size_t st[2] = {0, 0}, ct[2] = {ES, ED};
    CHK(nc_put_vara_short(nc, vb, st, ct, &blk[0][0]));
    /* a: one cell at the far corner grows both dimensions to 5 x 10 */
    size_t corner[2] = {NS - 1, ND - 1};
    short one = 1;
    CHK(nc_put_var1_short(nc, va, corner, &one));
    CHK(nc_close(nc));

    CHK(nc_open("repro.nc", NC_NOWRITE, &nc));
    CHK(nc_inq_varid(nc, "b", &vb));
    short got[NS][ND];
    for (int i = 0; i < NS; i++) for (int j = 0; j < ND; j++) got[i][j] = 0x7777; /* marker */
    size_t st2[2] = {0, 0}, ct2[2] = {NS, ND};
    int rc = nc_get_vara_short(nc, vb, st2, ct2, &got[0][0]);
    printf("nc_inq_libvers: %s\nnc_get_vara rc=%d\n", nc_inq_libvers(), rc);
    int bad = 0;
    for (int i = 0; i < NS; i++) {
        for (int j = 0; j < ND; j++) {
            short want = (i < ES && j < ED) ? (short)(100 * i + j) : fill;
            if (got[i][j] != want) bad++;
            printf("%7d%s", got[i][j], got[i][j] == want ? " " : "*");
        }
        printf("\n");
    }
    printf("%d of %d cells differ from the expected values (* = wrong; 30583 = untouched marker)\n", bad, NS * ND);
    CHK(nc_close(nc));
    return bad != 0;
}
```

Output with 4.10.1:

```
nc_inq_libvers: 4.10.1 of Jul 13 2026 22:34:28 $
nc_get_vara rc=0
      0       1       2       3       4       5       6       7     100*    101*
    102*    103*    104*    105*    106*    107*    200*    201*    202*    203*
    204*    205*    206*    207* -32768* -32768* -32768* -32768*  30583*  30583*
  30583*  30583*  30583*  30583*  30583*  30583*  30583*  30583*  30583*  30583*
  30583*  30583*  30583*  30583*  30583*  30583*  30583*  30583*  30583*  30583*
42 of 50 cells differ from the expected values (* = wrong; 30583 = untouched marker)
```

Expected:
- Rows 0–2, columns 0–7: `100*i + j`.
- Every other cell: `-32768`, the `_FillValue`.

### Where it goes wrong

`libhdf5/hdf5var.c`, `NC4_get_vars`. In the excerpts below, `start`, `count` and `stride` are the request, and `fdims[d]` is the dataset's written (HDF5) size along dimension `d`.

1. For each unlimited dimension, the code reduces `count[d]` to the part inside `fdims[d]`. It records the rest in `fill_value_size[d]`:
   `fill_value_size[d2] = count[d2] - ((fdims[d2] - start[d2] + stride[d2] - 1)/stride[d2]); count[d2] -= fill_value_size[d2];`
2. The HDF5 read then uses the reduced `count` for **both** the file and the memory dataspace. The in-extent block therefore lands contiguously at the start of the user buffer, with the reduced row length, instead of inside the full requested shape.
3. Afterwards the remaining cells are filled with
   `for (fill_len = 1, d2 = 0; d2 < var->ndims; d2++) fill_len *= (fill_value_size[d2] ? fill_value_size[d2] : 1);`
   starting right after `real_data_size`. This is the right number of cells only when a single leading dimension is short. With two dimensions involved, the number of out-of-extent cells is `Π(original count) − Π(reduced count)`, not `Π(fill_value_size or 1)`. Their positions are also interleaved with the real data, not trailing it.

The 1-D case, and the case where only the first (slowest) dimension is past the extent, happen to come out right. Cases where a later dimension is past the written extent (2-D blocks, and n×1 column reads) do not.

### Possible fix

Select the in-extent block in a memory dataspace of the full requested shape (`H5Sselect_hyperslab` on the memory space). Pre-fill the user buffer, or the out-of-extent part of it, with the fill value. Then read directly into place. This replaces the "append `fill_len` values after the data" step.

### Workaround we use

Before reading, we write each 2-D variable's far-corner cell back to itself:

```c
nc_get_var1 / nc_put_var1 at (dim0-1, dim1-1)
```

This extends the variable's HDF5 extent to the full dimension size. After that, every read is correct.

Related, but a different issue: #3484 (partial lengths on unlimited dimensions are valid; it was about fill semantics, not this buffer layout).
