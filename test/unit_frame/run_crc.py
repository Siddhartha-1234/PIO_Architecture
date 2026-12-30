# SPDX-License-Identifier: Apache-2.0
"""Exercise every width with an independent polynomial long-division reference."""
import random
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory


def remainder(width, poly, seed, bits, data):
    dividend = (seed << bits) ^ (data << width)
    divisor = (1 << width) | poly
    while dividend.bit_length() > width:
        dividend ^= divisor << (dividend.bit_length() - width - 1)
    return dividend << (32 - width)


def vectors():
    rng = random.Random(32)
    for width in range(1, 33):
        for n in (1, 7, 32, 57):
            poly = rng.getrandbits(width) | 1
            seed, data = rng.getrandbits(width), rng.getrandbits(n)
            good = remainder(width, poly, seed, n, data)
            for wrong in (0, 1):
                expected = good ^ (wrong << (32 - width))
                yield (f"check({width},{n},32'h{poly << (32-width):08x},"
                       f"32'h{seed << (32-width):08x},64'h{data:016x},"
                       f"32'h{expected:08x},32'h{good:08x},1'b{wrong});")


TB = """
module tb;
    reg pause=0, restart=0, cancel=0, clk=0, rst_n=0, cfg_we=0, zero=0, send=0, b=0;
    reg [15:0] addr=0, data=0;
    wire [15:0] rd;
    wire err, done, bad;
    always #5 clk = ~clk;
    frame_crc dut(.clk(clk), .rst_n(rst_n), .clear(1'b0), .cfg_we(cfg_we),
        .cfg_addr(addr), .cfg_data(data), .cfg_word(rd), .armed(1'b1),
        .abort(cancel), .pause(pause), .zero(zero), .view(13'b0), .view_old(13'b0),
        .feed({1'b0,send}), .serial_bit({1'b0,b}), .start({1'b0,restart}),
        .done_event(done), .error_event(err), .bad(bad));

    task write(input integer off, input [15:0] v);
        begin
            addr=16'h1000+off; data=v; cfg_we=1; @(negedge clk); cfg_we=0;
        end
    endtask

    task check(input integer width, n, input [31:0] poly, seed, input [63:0] word,
               input [31:0] expected, good, input wrong);
        integer i;
        begin
            write(2,0); write(5,n);
            write(6,poly); write(7,poly>>16);
            write(8,seed); write(9,seed>>16);
            write(10,expected); write(11,expected>>16);
            write(2,1); zero=1; @(negedge clk); zero=0;
            send=1;
            for(i=n-1; i>=0; i=i-1) begin
                b=word[i]; @(negedge clk);
                if(bad !== 0 || done !== 0 || err !== 0)
                    $fatal(1,"event width %d bit %d",width,i);
            end
            send=0;
            if (n == 7) begin
                pause=1; b=~b; repeat(3) @(negedge clk);
                if(done !== 0 || err !== 0) $fatal(1,"event during pause");
                pause=0;
            end
            @(negedge clk);
            if(done !== 1 || err !== wrong) $fatal(1,"missing delayed event width %d",width);
            addr=16'h100c; #1;
            if(rd !== good[15:0]) $fatal(1,"low width %d",width);
            addr=16'h100d; #1;
            if(rd !== good[31:16]) $fatal(1,"high width %d",width);
            @(negedge clk);
            if(done !== 0 || err !== 0) $fatal(1,"pulse width %d",width);
        end
    endtask
    initial begin
        @(negedge clk); rst_n=1;
        // Drop a pending final bit on abort. After START a following bit
        // must be included even if it arrives without a gap.
        write(5,1); write(7,16'h8000); write(11,16'h8000); write(2,1);
        zero=1; @(negedge clk); zero=0;
        send=1; b=1; @(negedge clk); send=0;
        cancel=1; @(negedge clk); cancel=0; @(negedge clk);
        if(done !== 0 || dut.count !== 0) $fatal(1,"stale bit after abort");
        restart=1; @(negedge clk); restart=0;
        send=1; @(negedge clk); send=0; @(negedge clk);
        if(done !== 1 || err !== 0 || dut.count !== 1) $fatal(1,"restart lost bit");
        // VECTORS
        $display("PASS: 32 widths x 4 lengths x 2 outcomes = 256 CRC checks");
        $finish;
    end
endmodule
"""

if __name__ == '__main__':
    rtl = Path(__file__).resolve().parents[2] / 'src/frame_crc.v'
    with TemporaryDirectory() as tmp:
        bench = Path(tmp) / 'tb.v'
        bench.write_text(TB.replace('// VECTORS', '\n'.join(vectors())))
        run(['iverilog', '-g2012', '-o', 'sim', rtl, bench], cwd=tmp, check=True)
        run(['vvp', 'sim'], cwd=tmp, check=True)
