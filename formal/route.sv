// Queue route: every move takes the head of RX0 and puts exactly this word into TX1, never into a full queue, never from an empty one;
// (direct route with the settings of version 3; packing, frames and replay are only simulated: test/unit_route)
// words neither appear nor disappear; the order holds (one symbolic word is followed); emptying clears both ends and is counted.
`default_nettype none
module route_f #(parameter FB = 32) (input wire clk, input wire go, input wire push, input wire pop, input wire [1:0] clr, input wire [3:0] din);
    reg rst_n = 0; always @(posedge clk) rst_n <= 1;
    wire [1:0] rxe, txf, rxp, txp, rxc, txc; wire [3:0] a, b; wire [3:0] la, lb; wire [31:0] moves; wire [7:0] dropped;
    wire af, be; wire [31:0] td; wire [1:0] lp;
    fifo #(.W(4), .DEPTH_LOG2(3)) u_rx (.clk(clk), .rst_n(rst_n), .clr(clr[0] | rxc[0]), .push(push), .din(din), .pop(rxp[0]), .dout(a), .empty(rxe[0]), .full(af), .level(la), .loop(1'b0), .loop_n(8'd0));
    fifo #(.W(4), .DEPTH_LOG2(3)) u_tx (.clk(clk), .rst_n(rst_n), .clr(clr[1] | txc[1]), .push(txp[1]), .din(td[19:16]), .pop(pop), .dout(b), .empty(be), .full(txf[1]), .level(lb), .loop(1'b0), .loop_n(8'd0));
    assign rxe[1] = 1; assign txf[0] = 0;
    fifo_route #(.FB(FB)) u (.clear(1'b0), .cfg_we(1'b0), .cfg_addr(16'd0), .cfg_data(16'd0), .live(1'b1), .armed(1'b1), .route_set(2'b01), .ev(64'd0),
                  .fr_open(1'b0), .fr_close(1'b0), .fr_drop(1'b0), .sm_ok(1'b1), .rxq_data({28'd0, a}), .tx_din(td), .loop(lp),
                  .clk(clk), .rst_n(rst_n), .zero(1'b0), .go(go), .route(2'b01), .rx_empty(rxe), .tx_full(txf), .rx_level({4'd0, la}), .tx_level({lb, 4'd0}),
                  .clr_in(clr), .rx_pop(rxp), .tx_push(txp), .rx_clr(rxc), .tx_clr(txc), .moves(moves), .dropped(dropped));
    // follow the n-th word that enters RX0
    (* anyconst *) reg [4:0] pick;
    reg [4:0] n_in = 0, n_out = 0; reg [3:0] val; reg caught = 0;
    wire in = rst_n && push && !af && clr == 0, out = rst_n && pop && !be && clr == 0;
    always @(posedge clk) begin
        if (!rst_n || clr != 0) begin n_in <= 0; n_out <= 0; caught <= 0; end
        else begin
            n_in <= n_in + in; n_out <= n_out + out;
            if (in && n_in == pick && !caught) begin val <= din; caught <= 1; end
        end
        if (rst_n) begin
            assert (rxp[0] == txp[1]);
            assert (!rxp[1] && !txp[0] && lp == 0);
            if (rxp[0]) assert (go && !rxe[0] && !txf[1] && clr == 0);
            if (clr != 0) assert (rxc[0] && txc[1]);
            if (n_in >= n_out && n_in < 5'd31) assert (n_in - n_out == la + lb);          // conserved
            if (out && caught && n_out == pick && n_in < 5'd31) assert (b == val);         // in order, unchanged
        end
    end
    reg [31:0] mq; reg v = 0; reg pq; always @(posedge clk) begin v <= rst_n; mq <= moves; pq <= rxp[0]; if (v && rst_n) assert (moves == mq + pq); end
    always @(posedge clk) begin cover (n_out == 5'd10); cover (dropped == 8'd16); end
endmodule
