// The latch queue against src/fifo.v: every output equal in every clock, except dout while empty. Any pushes, pops, clears, resets.
`default_nettype none
module equiv (input wire gclk, input wire clk, input wire rst_n, input wire clr, input wire push, input wire pop, input wire [1:0] din);
    wire [1:0] a, b; wire ae, be, af, bf; wire [3:0] al, bl;
    ref_fifo #(.W(2), .DEPTH_LOG2(3)) u_ref (.clk(clk), .rst_n(rst_n), .clr(clr), .push(push), .din(din), .pop(pop), .dout(a), .empty(ae), .full(af), .level(al));
    fifo     #(.W(2), .DEPTH_LOG2(3)) u_new (.clk(clk), .rst_n(rst_n), .clr(clr), .push(push), .din(din), .pop(pop), .dout(b), .empty(be), .full(bf), .level(bl));
    reg past = 0, clk_q = 0, rst_seen = 0;
    reg push_q, pop_q, clr_q; reg [1:0] din_q; reg rst_q;
    always @(posedge gclk) begin
        past <= 1; clk_q <= clk; push_q <= push; pop_q <= pop; clr_q <= clr; din_q <= din; rst_q <= rst_n;
        assume (clk == !clk_q || !past);                      // the clock toggles in every formal step
        if (!past) assume (!rst_n && !clk);
        if (past && !(clk_q && !clk)) begin                   // inputs change only at the falling edge
            assume (push == push_q); assume (pop == pop_q); assume (clr == clr_q); assume (din == din_q); assume (rst_n == rst_q);
        end
        if (!rst_n) rst_seen <= 1;
        if (rst_seen && past && !clk_q && clk) begin end
        if (rst_seen && rst_n) begin
            assert (ae == be && af == bf && al == bl);
            assert (ae || a == b);
        end
    end
endmodule
