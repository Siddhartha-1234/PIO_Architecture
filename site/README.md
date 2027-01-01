# The page of Edgewise

Live: <https://siddhartha-1234.github.io/Edgewise/>. A static page: open `index.html`, no server and no build step. Nothing is loaded from other sites.

**The story.** Scrolling runs the clock of the chip. The name is built from the cells of the layout, each cell goes to its real place, and the camera follows one word of Ethernet from stop to stop.
The flashes, signals, registers and the running instruction are the recording. Made up for the page: the colours, the camera, the way a cell travels, and the white line, which only shows the order of the stops.
In the scene with the board, the browser compares the edges of both recordings itself. Each scroll position always gives the same picture.

**The player.** The finished layout, 44,252 cells at their real places (all 44,752 except 365 antenna cells and 135 cells that only give a constant). While a recording plays, each register that changes in that clock lights up. Next to it are the signals
at the pins, what they mean, and the program line that runs.

**Where the data comes from**

| Shown | Source |
|---|---|
| Places of the cells, and to which block they belong | the finished layout (`tools/layout_map.py`; the block of a gate at a border is an estimate, that of a register is not) |
| Which registers change | simulation of the netlist of that layout, without wire delays |
| Program line, X, Y and shift registers | the same run on the Verilog. `build.py` stops if the pins of both runs differ in a single clock |
| Red signals | recorded on the FPGA board at 60 MHz (`tools/board.json`) |
| Row "meaning" | calculated from the known data of the recording |

| File | Content |
|---|---|
| `index.html`, `style.css` | the page |
| `story.js` | the scenes above the player. `KEYS` says what each scroll position shows. WebGL 2, with a simpler drawing for browsers without it |
| `app.js` | the player |
| `content.js` | all words and numbers |
| `data/` | the map and one file for each recording. Made by the tools |
| `fonts/` | parts of Martian Mono and Source Sans 3 (renamed "Edgewise Reader"), SIL Open Font License |

**Make a new recording** (WSL, in the chip repository, with the test tools and a finished layout run):

```bash
bash site/tools/record.sh RUN i2c                      # simulates netlist and Verilog. WORK=folder keeps the results
python3 site/tools/build.py rec RUN WORK i2c           # writes data/i2c.js
python3 site/tools/build.py map RUN $PDK_ROOT/$PDK     # data/map.js, only after a new layout
```

A new protocol needs a function in `tools/record.py` (the other side of the wire), an entry in `tools/recordings.py` and its name in `content.js`.

Links: `#play=i2c&at=5400` opens a recording at a clock, `#part=guards` a part of the chip.
