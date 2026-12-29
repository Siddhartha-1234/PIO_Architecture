# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
#
# After the clock tree is built: take delay buffers out of the clock of the SRAMs.
#
# The clock tool puts a row of delay buffers (delaybuf_*) in front of every SRAM, so that its clock is as late as that of the plain
# registers. But the program address comes from registers behind clock gates, which get their clock earlier, and the SRAM needs its inputs
# stable for long after the clock (hold). With the row the address changed too early. Hold buffers in the address path are no cure:
# they sit in the logic of the next program address, the slowest of the chip. CTS_DELAY_BUFFER_DERATE_PCT does not change these buffers.
#
# Only a row of delaybuf_* with one load each is shortened, from its start. The last KEEP buffers stay: they drive the wire to the SRAMs.
# Nothing else in the clock tree is touched. The timing repair and all checks come after this step and see the new clock.
import click
import odb
from reader import click_odb

KEEP = 1


def signal_loads(net):
    return [t for t in net.getITerms() if t.isInputSignal()]


def delay_buffer(net):
    """The delaybuf_* that drives this net, or None."""
    t = net.getFirstOutput()
    inst = t.getInst() if t is not None else None
    return inst if inst is not None and inst.getName().startswith("delaybuf_") else None


@click.command()
@click_odb
def main(reader):
    done, rams = set(), 0
    for ram in reader.block.getInsts():
        if ram.getMaster().findMTerm("VDD!") is None:                     # only the SRAMs have this pin
            continue
        rams += 1
        row, net = [], ram.findITerm("A_CLK").getNet()                    # row: from the SRAM back towards the clock input
        while (b := delay_buffer(net)) is not None and (not row or len(signal_loads(net)) == 1):
            row.append(b)
            net = b.findITerm("A").getNet()
        if not row or row[0].getName() in done:                           # two SRAMs share one row
            continue
        done.add(row[0].getName())
        first_net, drop = net, row[KEEP:]
        if not drop:
            continue
        pin = row[KEEP - 1].findITerm("A")
        pin.disconnect()
        pin.connect(first_net)
        for b in drop:
            out = b.findITerm("X").getNet()
            print(f"[INFO] {ram.getName()}: delay buffer {b.getName()} taken out")
            odb.dbInst.destroy(b)
            odb.dbNet.destroy(out)
        print(f"[INFO] {ram.getName()}: {row[KEEP - 1].getName()} is now driven by {first_net.getName()}")
    if rams and not done:
        print("[WARNING] No delay buffers in front of an SRAM: nothing changed")


if __name__ == "__main__":
    main()
