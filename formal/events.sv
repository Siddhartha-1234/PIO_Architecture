// event_bank: a pending flag is never lost by a clear in the same clock, an unrelated clear does not touch it, overrun only after a second edge.
// pin_owner: open drain never drives a 1, nothing is driven unless committed.
`default_nettype none
module events_f (input wire clk, input wire on, input wire clr, input wire [12:0] view, input wire [7:0] ack, input wire live, input wire [29:0] pin,
                 input wire [5:0] used, input wire [5:0] val, input wire [5:0] od);
    reg rst_n = 0; always @(posedge clk) rst_n <= 1;
    (* anyconst *) reg [55:0] cfg; reg [12:0] old = 0; wire [7:0] pulse, level, pend, over;
    event_bank u (.clk(clk), .rst_n(rst_n), .on(on), .clr(clr), .cfg(cfg), .view(view), .view_d(old), .ack(ack), .pulse(pulse), .level(level), .pend(pend), .over(over));
    wire [14:0] own, out; wire [7:0] oe;
    pin_owner #(.N(6)) p (.live(live), .pin(pin), .used(used), .val(val), .od(od), .own(own), .out(out), .oe(oe));
    reg v = 0, cq; reg [7:0] pq, eq, aq, oq; reg [7:0] keep; integer c;
    always @(*) for (c = 0; c < 8; c = c + 1) keep[c] = cfg[c*7 + 6];
    always @(posedge clk) begin
        old <= view; v <= rst_n; cq <= clr; pq <= pulse & keep; eq <= pend; aq <= ack; oq <= over;
        if (v && !cq) begin
            assert ((pend & pq) == pq);                       // a new edge always shows
            assert (pend == ((eq & ~aq) | pq));
            assert (over == ((oq & ~aq) | (pq & eq & ~aq)));
        end
        if (v && cq) assert (pend == 0 && over == 0);
        if (!on) assert (pulse == 0);
    end
    integer k; reg [7:0] pp;                                  // pins 0-7 with a push-pull owner
    always @(*) begin
        if (!live) assert (own == 0 && oe == 0);
        assert ((oe & ~own[7:0]) == 0);
        pp = 0;
        for (k = 0; k < 6; k = k + 1) if (live && used[k] && !od[k] && pin[k*5 +: 5] < 8) pp[pin[k*5 +: 3]] = 1;
        assert ((oe & ~pp & out[7:0]) == 0);                  // only open drain owners: a driven pin is low
    end
endmodule
