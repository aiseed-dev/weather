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
