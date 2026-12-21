// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// debug_ctrl: breakpoint, halt and single step for one state machine (V3 plan, item 9).
//
// It only ever stops the state machine at the start of an instruction ("fresh"): never in the middle of a wait, of
// an IN/OUT LINE or between the two words of an LDI. The stopped instruction has done nothing yet: no pin, queue,
// IRQ or CRC side effect. A step runs exactly one instruction, through its stalls and its delay.
//
//   op 0 halt    stop before the next instruction          op 2 continue   (a breakpoint at this address is ignored once)
//   op 1 step    one instruction, then stop again

`default_nettype none

module debug_ctrl (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       clr,          // debugging off (command 09 E3)
    input  wire       sm_rst,       // the state machine was reset
    input  wire       cmd,          // one-clock strobe
    input  wire [1:0] op,
    input  wire       bp_on,
    input  wire [5:0] bp,
    input  wire [5:0] pc,
    input  wire       fresh,        // the instruction at PC has not started
    input  wire       slot,         // an instruction would run in this clock
    output wire       stop,         // do not run it
    output wire       halted,       // stopped by the debugger
    output reg  [1:0] state,
    output reg  [1:0] why           // 1 = host, 2 = breakpoint, 3 = step done
);
    localparam RUN = 2'd0, HALT = 2'd1, STEP = 2'd2;
    reg  req;                       // halt asked for
    reg  skip;                      // ignore the breakpoint for one instruction
    reg  issued;                    // the stepped instruction has started

    wire at_bp = bp_on && (pc == bp) && !skip;
    wire want  = (state == HALT) || ((state == RUN) && (req || at_bp)) || ((state == STEP) && issued);
    assign stop   = fresh && want;
    assign halted = (state == HALT);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state  <= RUN;
            why    <= 2'd0;
            req    <= 1'b0;
            skip   <= 1'b0;
            issued <= 1'b0;
        end else if (clr) begin
            state  <= RUN;
            why    <= 2'd0;
            req    <= 1'b0;
            skip   <= 1'b0;
            issued <= 1'b0;
        end else begin
            if (slot && stop && (state != HALT)) begin
                state <= HALT;
                why   <= (state == STEP) ? 2'd3 : req ? 2'd1 : 2'd2;
                req   <= 1'b0;
            end else if (slot && fresh) begin       // it runs
                skip   <= 1'b0;
                issued <= 1'b1;
            end
            if (sm_rst && (state == STEP)) state <= HALT;
            if (cmd) begin
                case (op)
                    2'd0: if (state == RUN) req <= 1'b1;
                    2'd1: if (state == HALT) begin
                        state  <= STEP;
                        issued <= 1'b0;
                    end
                    2'd2: begin
                        state <= RUN;
                        req   <= 1'b0;
                        skip  <= (state == HALT);
                    end
                    default: ;                      // snapshot: handled by v3_config
                endcase
            end
        end
    end
endmodule
