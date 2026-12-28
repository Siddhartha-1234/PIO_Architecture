# SPDX-License-Identifier: Apache-2.0
"""Optional SPI pin-level full-duplex trains on the 60 MHz V3.2 build."""
import os
import cocotb
from cocotb.triggers import RisingEdge, FallingEdge, ClockCycles
from test_eth import bench, decode, frame, payload, fcs, words, TXP, TXN
from test_eth_duplex import cycle, push, pull
from v3host import COMMIT, ARM, OK, Recorder

# TX has one turnaround clock in T_IDLE. The external source uses minimum IFG.
WIRE = (8 + 1514 + 4) * 48
TX_STRIDE = WIRE + 96 * 6 + 1


async def stream(h, packets, phase, edge):
    for _ in range(1500):
        await FallingEdge(h.dut.clk)
        if int(h.dut.uo_out.value) & 3:
            break
    else:
        raise AssertionError("TX never started")
    edge.append(cycle())
    if phase:
        await h.cycles(phase)
    await RisingEdge(h.dut.clk)
    for packet in packets:
        bits = [1, 0] * 31 + [1, 1] + [v >> k & 1 for v in packet for k in range(8)]
        for b in bits:
            h.set_ui(3, 1-b)
            await ClockCycles(h.dut.clk, 3)
            h.set_ui(3, b)
            await ClockCycles(h.dut.clk, 3)
        h.set_ui(3, 1)
        await ClockCycles(h.dut.clk, 18)
        h.set_ui(3, 0)
        await ClockCycles(h.dut.clk, 558)


@cocotb.test()
async def test_frame_train(dut):
    count = int(os.getenv("FRAMES", "4"))
    phase = int(os.getenv("PHASE", "288"))
    assert 2 <= count <= 15 and 0 <= phase < 960
    tx = [payload(1514, 130+i) for i in range(count)]
    rx = [payload(1514, 70+i) for i in range(count)]
    wire = [d + fcs(d) for d in rx]
    expected = [w for packet in wire for w in words(packet) + [0x8000 | len(packet)]]
    data = [[len(d)] + words(d) for d in tx]
    h = await bench(dut, 3)
    h.set_ui(3, 0)
    assert await h.ctl(COMMIT) == OK
    assert await push(h, data[0][:5]) == 5
    rec, edge = Recorder(dut), []
    peer = cocotb.start_soon(stream(h, wire, phase, edge))
    await h.xfer([0x14, ARM])
    if not edge:
        await h.cycles(12)
    assert edge
    got = []

    async def until(target):
        assert cycle() <= target, f"missed service window by {cycle()-target} clocks"
        if cycle() < target:
            await h.cycles(target-cycle())

    for i in range(count):
        origin = edge[0] + TX_STRIDE*i
        for j in range(76):
            start = origin + 525 + 960*j
            await until(start)
            chunk = data[i][5+j*10:15+j*10]
            if j == 75 and i+1 < count:
                # The last three payload words and the next frame's header
                # plus four words share a single write transaction.
                chunk += data[i+1][:5]
            n = await push(h, chunk)
            assert n == len(chunk), f"frame {i} burst {j}, accepted {n}/{len(chunk)}"
            await until(start + 464)
            received, _ = await pull(h, 10, start+944)
            got.extend(received)
        # Collect late FCS/status words during the gap and following preamble.
        for when, end in [(73540, 73940), (73960, 74330)]:
            await until(origin + when)
            cap = min(6, (i+1)*760-len(got))
            if cap:
                received, _ = await pull(h, cap, origin+end-16)
                got.extend(received)
        dut._log.info("frame %d total RX words %d/%d", i+1, len(got), (i+1)*760)
    await peer
    await h.cycles(160)
    for _ in range(2):
        got.extend(await h.q_read(0))
    rec.on = False
    stat = await h.get(0x8115)
    actual = decode(rec.pin(TXP), rec.pin(TXN))
    tx_ok = [frame(bits) for _, bits, _ in actual] == [(d, True) for d in tx]
    gaps = [b[0]-a[0]-WIRE for a, b in zip(actual, actual[1:])]
    dut._log.info("TRAIN phase=%d frames=%d tx_ok=%d rx_ok=%d status=%04x rx_words=%d gaps=%s",
                  phase, count, tx_ok, got == expected, stat, len(got), gaps)
    assert tx_ok and got == expected and stat & 0x7fff == count
    assert gaps == [TX_STRIDE-WIRE]*(count-1)
