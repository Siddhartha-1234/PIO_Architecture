`default_nettype none

module fifo #(
    parameter W = 8,
    parameter DEPTH_LOG2 = 4
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         clr,        // 1 = forget everything in the queue
    input  wire         push,
    input  wire [W-1:0] din,
    input  wire         pop,
    output wire [W-1:0] dout,
    output wire         empty,
    output wire         full,
    output wire [DEPTH_LOG2:0] level    // words in the queue
);

    localparam D = 1 << DEPTH_LOG2;

    reg [W-1:0]        mem [0:D-1];
    reg [DEPTH_LOG2:0] wp;
    reg [DEPTH_LOG2:0] rp;
    integer            i;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wp <= {(DEPTH_LOG2+1){1'b0}};
            rp <= {(DEPTH_LOG2+1){1'b0}};
            for (i = 0; i < D; i = i + 1) begin
                mem[i] <= {W{1'b0}};
            end
        end else if (clr) begin
            wp <= {(DEPTH_LOG2+1){1'b0}};
            rp <= {(DEPTH_LOG2+1){1'b0}};
        end else begin
            if (push && !full) begin
                mem[wp[DEPTH_LOG2-1:0]] <= din;
                wp <= wp + {{DEPTH_LOG2{1'b0}}, 1'b1};
            end
            if (pop && !empty) begin
                rp <= rp + {{DEPTH_LOG2{1'b0}}, 1'b1};
            end
        end
    end

    assign dout  = mem[rp[DEPTH_LOG2-1:0]];
    assign level = wp - rp;
    assign empty = (wp == rp);
    assign full  = (wp[DEPTH_LOG2-1:0] == rp[DEPTH_LOG2-1:0]) &&
                   (wp[DEPTH_LOG2]     != rp[DEPTH_LOG2]);

endmodule
