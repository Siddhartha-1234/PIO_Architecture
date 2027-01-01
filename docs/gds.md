# Making the layout (GDS)

**On GitHub:** `gds` starts by itself when a push to `main` changes a file that the layout depends on: `src/`, `macro/`, `info.yaml`, the plugin files or `gds.yaml`. Other pushes do not start it. By hand: Actions,
`gds`, Run workflow, branch `main`, or `gh workflow run gds.yaml --ref main`.

It runs four jobs with the Tiny Tapeout action `ttihp27a`: `gds` (LibreLane 3.1.0, 8x4 tiles, IHP sg13cmos5l, 16.667 ns), then `precheck`, `gl_test` (gate-level tests) and `viewer`.
Every setting is in `src/config.json`, `info.yaml` and the two plugin files `librelane_plugin_sram_pdn.py` and `odb_sram_*.py`. No option has to be given by hand.

| Run of 30 Dec 2026, commit `dd82e08` | Time |
|---|---|
| `gds` | 4 h 23 min |
| `precheck` | 9 min |
| `gl_test` | 4 h 18 min |

GitHub stops a job after 6 hours. A second run of the same files was stopped that way, during the antenna repair, on a slower machine. If that happens, start it again. Tiny Tapeout also allows a local
run and an upload with its custom GDS action.

**Viewer:** the job `viewer` puts the layout on <https://siddhartha-1234.github.io/PIO_Architecture/>. To show a finished run again without a new layout: Actions, `viewer`, Run workflow, with the number of that run.

**After a run,** a green tick is not enough. Look at the timing at all corners, slow signals and loads over the limit, and the skipped tests in the log. What we found, and what is still weak, is in the
[layout report](shared_layout.md).
