# SPDX-License-Identifier: Apache-2.0
"""Optional full-chip SPI/10BASE-T stress test. See docs/duplex.md for assumptions."""
import os
import cocotb
from cocotb.triggers import FallingEdge, RisingEdge
from cocotb.utils import get_sim_time
from test import CLK_PS
from test_eth import bench, decode, frame, payload, fcs, words, TXP, TXN
from v3host import COMMIT, ARM, OK, Recorder


def cycle():
    return int(get_sim_time(unit='ps')) // CLK_PS


async def source(h, data, phase, edge):
    # Align the external stimulus to the first activity on the output pair.
    for _ in range(1500):
        await FallingEdge(h.dut.clk)
        if int(h.dut.uo_out.value) & 3:
            break
    else:
        raise AssertionError("no TX start")
    edge.append(cycle())
    if phase:
        await h.cycles(phase)
    bits = [1, 0] * 31 + [1, 1] + [b >> k & 1 for b in data for k in range(8)]
    for bit in bits:
        for level in (1-bit, bit):
            await RisingEdge(h.dut.clk)
            h.set_ui(3, level)
            for _ in range(2):
                await RisingEdge(h.dut.clk)
    await RisingEdge(h.dut.clk)
    h.set_ui(3, 1)
    await h.cycles(18)
    h.set_ui(3, 0)


async def push(h, buf):
    assert await h.q_head(0x1C, 0) == 0xff
    taken = 0
    for word in buf:
        free = 0
        for shift in (12, 8, 4, 0):
            h.set_ui(2, word >> shift & 1)
            h.dut.uio_in.value = (word >> shift & 14) << 4
            free = free * 2 + (await h.q_clock() & 1)
            assert h.quad_oe == 0
        assert free <= 8
        if free == 0:
            break  # the rest of this CS window would be ignored
        taken += 1
    await h.q_end()
    return taken


async def pull(h, limit, deadline=None):
    assert await h.q_head(0x1D, 0) == 0xff
    result, counts = [], 0
    while len(result) < limit:
        avail = await h.q_clock()
        assert h.quad_oe == 7 and avail <= 8
        counts += 1
        if avail == 0:
            # The next nibble is another count. With a full word of time
            # left, poll again under the same CS instead of leaving early.
            if deadline is not None and cycle() + 5*8 <= deadline:
                continue
            break
        for _ in range(min(avail, limit - len(result))):
            w = 0
            for _ in range(4):
                w = w * 16 + await h.q_clock()
            result.append(w)
    await h.q_end()
    return result, counts


@cocotb.test()
async def test_duplex(dut):
    """One maximum-size frame each way, real SPI headers, queue credits, payload and status."""
    burst = int(os.getenv('BURST', '10'))
    gap = int(os.getenv('GAP_SCK', '2'))
    phase = int(os.getenv('PHASE', '0'))
    preload = int(os.getenv('PRELOAD', '4'))
    offset = int(os.getenv('OFFSET', '525'))
    assert gap >= 2 and 1 <= preload <= 7 and 0 <= phase < 960 and burst >= 1
    poll = int(os.getenv("POLL_EMPTY", "1"))
    tx, rx = payload(1514, 17), payload(1514, 22)
    wire = rx + fcs(rx)
    expected = words(wire) + [0x8000 | len(wire)]
    h = await bench(dut, 3)
    assert h and h.HALF == 4
    h.set_ui(3, 0)
    assert await h.ctl(COMMIT) == OK
    data = [len(tx)] + words(tx)
    sent = await push(h, data[:1+preload])
    assert sent == preload+1
    capture, edge = Recorder(dut), []
    peer = cocotb.start_soon(source(h, wire, phase, edge))
    await h.xfer([0x14, ARM])
    if not edge:
        await h.cycles(12)
    assert edge, "arm did not start the preloaded frame"
    received, counts, blocked, late = [], [], 0, 0
    extra = (gap-2)*8  # q_end already supplies 16 core clocks
    for pair in range(120):
        start = edge[0] + offset + pair * burst * 96
        if cycle() < start:
            await h.cycles(start-cycle())
        late = max(late, cycle()-start)
        if sent < len(data):
            buf = data[sent:sent+burst]
            taken = await push(h, buf)
            blocked += int(taken < len(buf))
            sent += taken
            if extra:
                await h.cycles(extra)
        deadline = start + burst * 96 - gap * 8
        rxwords, n = await pull(h, burst, deadline if poll and sent < len(data) else None)
        received.extend(rxwords)
        counts.append(n)
        if extra:
            await h.cycles(extra)
        if peer.done() and sent == len(data) and not rxwords:
            break
    await peer
    await h.cycles(1152)
    capture.on = False
    status = await h.get(0x8115)
    frames = decode(capture.pin(TXP), capture.pin(TXN))
    tx_ok = len(frames) == 1 and frame(frames[0][1]) == (tx, True)
    rx_ok = received == expected
    dut._log.info("DUPLEX poll=%d burst=%d gap=%d phase=%d offset=%d prefill=%d tx_ok=%d rx_ok=%d status=%04x sent=%d rx=%d blocked=%d late=%d counts=%s",
                  poll, burst, gap, phase, offset, preload, tx_ok, rx_ok, status, sent, len(received),
                  blocked, late, {k:counts.count(k) for k in set(counts)})
    assert tx_ok and rx_ok and sent == len(data) and status & 0x7fff == 1
