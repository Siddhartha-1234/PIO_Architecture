// Unit test: flex_timer (fraction, restart, equal to V3 without them), deadline, trigger_mux, pin_owner
`default_nettype none
module tb_timer;
    reg clk = 0, rst_n = 0;
    always #5 clk = !clk;
    integer errors = 0, seed = 7, i, j, n;

    // ---- timer: old and new with the same inputs
    reg armed = 0, abort = 0, ending = 0, freeze = 0, trig = 0, trig_lvl = 0, ready = 1, wait_word = 0, draining = 0, cap_read = 0, restart = 0;
    reg [2:0] mode = 0; reg [15:0] half = 1, tog = 2, frac = 0; reg [7:0] lead = 0, hold = 0;
    wire [31:0] now, now2, now_o;
    wire [48:0] a, b;
    `define TP(o) .clk(clk), .rst_n(rst_n), .armed(armed), .abort(abort), .ending(ending), .freeze(freeze), .mode(mode), .half(half), \
        .toggles(tog), .lead(lead), .hold(hold), .trig(trig), .trig_lvl(trig_lvl), .ready(ready), .wait_word(wait_word), \
        .draining(draining), .now(now), .cap_read(cap_read), .busy(o[0]), .start(o[1]), .e_lead(o[2]), .e_trail(o[3]), .e_last(o[4]), \
        .done(o[5]), .sclk(o[6]), .sel(o[7]), .missed(o[15:8]), .stamp(o[47:16]), .cap_new(o[48])
    wire cl_a, cl_b;
    flex_timer    u_new (`TP(a), .cap_lost(cl_a), .frac(frac), .restart(restart));
    flex_timer_v3 u_old (`TP(b), .cap_lost(cl_b));

    // ---- deadline
    reg d_on = 0, d_busy = 0, d_start = 0; reg [31:0] d_first = 3, d_per = 5;
    wire [41:0] da, db, dc;
    `define DP(o) .clk(clk), .rst_n(rst_n), .armed(armed), .freeze(freeze), .on(d_on), .first(d_first), .period(d_per), .busy(d_busy), \
        .started(d_start), .fire(o[0]), .late(o[1]), .missed(o[9:2]), .t_due(o[25:10]), .t_start(o[41:26])
    deadline #(.MASTER(1)) d_m (`DP(da), .now_i(32'd0), .now(now));
    deadline #(.MASTER(0)) d_s (`DP(db), .now_i(now), .now(now2));
    deadline_v3            d_o (`DP(dc), .now(now_o));

    // ---- trigger_mux
    reg [4:0] ts = 0; reg [15:0] eh = 0; reg [7:0] pu = 0; reg [3:0] st = 0; reg dl = 0, od_ = 0;
    wire tr, lv, tr_o, lv_o;
    trigger_mux    m_n (.sel(ts), .deadline(dl), .other_done(od_), .state(st), .pulse(pu), .ev_hi(eh), .trig(tr), .level(lv));
    trigger_mux_v3 m_o (.sel(ts[3:0]), .deadline(dl), .other_done(od_), .state(st), .pulse(pu), .trig(tr_o), .level(lv_o));

    // ---- pin_owner: V3 outputs in the lowest six places
    reg live = 0; reg [84:0] pin = {85{1'b1}}; reg [16:0] used = 0, val = 0, od = 0;
    wire [14:0] ow, ou, ow_o, ou_o; wire [7:0] oe, oe_o;
    pin_owner    p_n (.live(live), .pin(pin), .used(used), .val(val), .od(od), .own(ow), .out(ou), .oe(oe));
    pin_owner_v3 p_o (.live(live), .pin(pin[29:0]), .used(used[5:0]), .val(val[5:0]), .od(od[5:0]), .own(ow_o), .out(ou_o), .oe(oe_o));

    reg cmp = 1;
    always @(negedge clk) if (rst_n) begin
        if (cmp && ({a, cl_a} !== {b, cl_b})) begin errors = errors + 1; if (errors < 5) $display("timer differs %0t mode %0d %b %b", $time, mode, a, b); end
        if ((da !== dc) || (db !== dc) || (now !== now_o) || (now2 !== now)) begin errors = errors + 1; if (errors < 5) $display("deadline differs %0t", $time); end
    end
    task check(input ok, input [40*8-1:0] what); if (!ok) begin errors = errors + 1; $display("FAIL %0s", what); end endtask

    integer busy_n; reg [31:0] t0, t1; reg q; integer prev, len, lmin, lmax;
    // time of n phases of the clock pin of a PWM or burst
    task phases(input integer cnt, output integer t);
        begin
            #1 t = 0; n = 0; lmin = 99999; lmax = 0; len = 0;
            while (!a[1]) @(negedge clk);                       // start: the first clock comes next
            if (mode == 1) while (!(a[2])) @(negedge clk);      // burst: from the first edge on
            q = (mode == 3) ? 1'b1 : 1'b1;
            @(negedge clk);
            while (n < cnt) begin
                t = t + 1; len = len + 1;
                @(negedge clk);
                if (a[6] != q) begin
                    n = n + 1; q = a[6];
                    if (len < lmin) lmin = len;
                    if (len > lmax) lmax = len;
                    len = 0;
                end
            end
        end
    endtask
    task stop; begin trig = 0; abort = 1; @(negedge clk); abort = 0; repeat (2) @(negedge clk); end endtask
    integer t; real want;
    initial begin #60000000 $display("FAILED: hangs"); $finish; end

    initial begin
        repeat (3) @(negedge clk); rst_n = 1; #1;
        // 1. frac = 0, no restart: every output like V3, in every clock
        for (i = 0; i < 500; i = i + 1) begin
            armed = 0; ending = 0; abort = 0; freeze = 0;
            mode = $random(seed); if (mode > 4) mode = mode - 4;
            half = 1 + ($unsigned($random(seed)) % 7); tog = 1 + ($unsigned($random(seed)) % 9);
            if (mode == 1) tog = tog * 2;
            lead = $unsigned($random(seed)) % 4; hold = $unsigned($random(seed)) % 4; trig_lvl = $random(seed);
            d_on = $random(seed); d_first = $unsigned($random(seed)) % 20; d_per = 1 + $unsigned($random(seed)) % 20;
            @(posedge clk); #1; armed = 1;
            repeat (120) begin
                trig = ($random(seed) & 7) == 0; ready = ($random(seed) & 3) != 0; wait_word = ($random(seed) & 3) == 0;
                draining = ($random(seed) & 7) == 0; freeze = ($random(seed) & 15) == 0; cap_read = ($random(seed) & 15) == 0;
                abort = ($random(seed) & 127) == 0; if (($random(seed) & 63) == 0) ending = 1;
                d_busy = $random(seed); d_start = ($random(seed) & 7) == 0;
                @(posedge clk); #1;
            end
        end
        $display("frac 0 against V3: 60000 clocks, errors %0d", errors);

        // 2. fraction
        cmp = 0; armed = 0; ending = 0; freeze = 0; ready = 1; wait_word = 0; draining = 0; abort = 0; trig = 0; trig_lvl = 1; cap_read = 0; d_on = 0;
        repeat (3) @(negedge clk); armed = 1; @(negedge clk);
        mode = 3; half = 6; tog = 6; frac = 16'd33451;                      // 6.5104
        trig = 1; phases(10000, t); want = 10000.0 * (6.0 + 33451.0 / 65536.0);
        $display("PWM 6.5104: 10000 half periods in %0d clocks, ideal %f, each %0d to %0d", t, want, lmin, lmax);
        check((t - want <= 1.0) && (want - t <= 1.0) && (lmin == 6) && (lmax == 7), "fraction PWM");
        stop;
        for (i = 0; i < 16; i = i + 1) begin
            mode = i[0] ? 1 : 3; lead = i[2:1]; hold = 2; half = 1 + ($unsigned($random(seed)) % 9); tog = (mode == 1) ? 2000 : half; frac = $random(seed);
            trig = 1; phases(1999, t); want = 1999.0 * (half + frac / 65536.0);
            check((t - want <= 1.0) && (want - t <= 1.0) && (lmax <= half + 1), "fraction random"); stop;
        end
        // a single delay keeps its length
        mode = 2; half = 9; frac = 16'hFFFF; trig_lvl = 0; trig = 1; @(negedge clk); trig = 0;
        t = 0; while (a[0]) begin t = t + 1; @(negedge clk); end check(t == 9, "single with fraction");

        // 3. restart
        for (i = 0; i < 9; i = i + 1) begin                                 // in clock i of a delay of 9
            trig = 1; @(negedge clk); trig = 0; t = 0;
            while (a[0]) begin
                restart = (t == i); t = t + 1; @(negedge clk);
            end
            restart = 0; check(t == i + 1 + 9, "restart of a delay");
        end
        restart = 1; repeat (5) @(negedge clk); check(!a[0], "restart starts nothing"); restart = 0;
        trig = 1; @(negedge clk); trig = 0; ending = 1; restart = 1; t = 0; while (a[0] && t < 50) begin t = t + 1; @(negedge clk); end
        check(t == 9, "restart after disarm is ignored"); restart = 0; ending = 0;
        mode = 3; half = 4; tog = 5; frac = 0; trig_lvl = 1;                // PWM: in the idle phase, then a whole active phase
        trig = 1; repeat (7) @(negedge clk); check(!a[6], "PWM idle"); restart = 1; @(negedge clk); restart = 0;
        t = 0; while (a[6]) begin t = t + 1; @(negedge clk); end check(t == 4, "PWM active after restart");
        t = 0; while (!a[6]) begin t = t + 1; @(negedge clk); end check(t == 5, "PWM idle after restart"); stop;
        frac = 0; mode = 1; half = 3; tog = 8; lead = 2; hold = 2; trig_lvl = 0; armed = 0; repeat (2) @(posedge clk); #1; armed = 1;
        restart = 1; trig = 1; @(posedge clk); #1; trig = 0; cmp = 1; repeat (60) @(posedge clk); restart = 0;     // against V3
        cmp = 0;

        // 4. trigger_mux and pin_owner
        for (i = 0; i < 2000; i = i + 1) begin
            {ts, dl, od_, st, pu} = $random(seed); eh = $random(seed); #1;
            if (!ts[4]) check((tr === tr_o) && (lv === lv_o), "trigger 0-15");
            else check((tr === eh[ts[3:0]]) && (lv === (ts[3:0]==4 || ts[3:0]==5 || ts[3:0]==9 || ts[3:0]==11 || ts[3:0]==13 || ts[3:0]==14)), "trigger 16-31");
            pin = {85{1'b1}}; live = ($random(seed) & 7) != 0; used = $random(seed); val = $random(seed); od = $random(seed);
            t = $unsigned($random(seed)) % 32;
            for (j = 0; j < 6; j = j + 1) pin[j*5 +: 5] = (t + j*5);            // six different pins
            used[16:6] = 0; #1;
            check({ow, ou, oe} === {ow_o, ou_o, oe_o}, "pin_owner low");
            pin = {pin[29:0], {55{1'b1}}}; {used, val, od} = {used[5:0], 11'd0, val[5:0], 11'd0, od[5:0], 11'd0}; #1;
            check({ow, ou, oe} === {p_ref(0), p_ref(1), p_oe(0)}, "pin_owner high");
        end
        if (errors == 0) $display("PASS timer, deadline, trigger, pins"); else $display("FAILED %0d", errors);
        $finish;
    end
    function [14:0] p_ref(input w); integer k; begin p_ref = 0;
        for (k = 0; k < 17; k = k + 1) if (live && used[k] && pin[k*5 +: 5] < 15 && (!w || (val[k] && !od[k]))) p_ref[pin[k*5 +: 4]] = 1; end endfunction
    function [7:0] p_oe(input w); integer k; begin p_oe = 0;
        for (k = 0; k < 17; k = k + 1) if (live && used[k] && pin[k*5 +: 5] < 8 && !(val[k] && od[k])) p_oe[pin[k*5 +: 3]] = !w; end endfunction
endmodule
