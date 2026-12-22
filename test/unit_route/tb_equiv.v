// Random equivalence: fifo with loop=0 and fifo_route with one direct raw route against the V3 copies
`timescale 1ns/1ps
`default_nettype none
module tb_equiv;
  reg clk=0, rst_n=0; always #5 clk=~clk;
  integer k, errs=0, moved=0;
  reg clr,push,pop; reg [15:0] din; wire [15:0] da,db; wire ea,eb,fa,fb; wire [3:0] la,lb; wire ld;
  fifo #(.W(16),.DEPTH_LOG2(3)) a(clk,rst_n,clr,push,din,pop,da,ea,fa,la,1'b0,8'd3,ld);
  fifo_v3 #(.W(16),.DEPTH_LOG2(3)) b(clk,rst_n,clr,push,din,pop,db,eb,fb,lb);
  reg zero,go; reg [1:0] route,rxe,txf,ci; reg [7:0] rl,tl; reg [31:0] rd;
  wire [1:0] p1,p2,q1,q2,r1,r2,t1,t2; wire [31:0] m1,m2,td; wire [7:0] d1,d2;
  fifo_route r(.clk(clk),.rst_n(rst_n),.clear(1'b0),.cfg_we(1'b0),.cfg_addr(16'd0),.cfg_data(16'd0),.cfg_hit(),.cfg_word(),.bad(),.bad_at(),
    .zero(zero),.live(1'b1),.armed(go),.go(go),.route(route),.ev(64'hFFFF_0000_FFFF_FFFE),.fr_open(1'b0),.fr_close(1'b0),.fr_drop(1'b0),.sm_ok(1'b1),
    .rx_empty(rxe),.tx_full(txf),.rx_level(rl),.tx_level(tl),.rxq_data(rd),.clr_in(ci),.rx_pop(p1),.tx_push(q1),.tx_din(td),.rx_clr(r1),.tx_clr(t1),
    .loop(),.loop_n(),.committed(),.discarded(),.fr_busy(),.collecting(),.wm_attn(),.fr_status(),.fr_info(),.moves(m1),.dropped(d1));
  fifo_route_v3 s(.clk(clk),.rst_n(rst_n),.zero(zero),.go(go),.route(route),.rx_empty(rxe),.tx_full(txf),.rx_level(rl),.tx_level(tl),.clr_in(ci),
    .rx_pop(p2),.tx_push(q2),.rx_clr(r2),.tx_clr(t2),.moves(m2),.dropped(d2));
  initial begin
    {clr,push,pop,din,zero,go,route,ci,rl,tl,rd}=0; rxe=3; txf=0;
    repeat(3) @(negedge clk); rst_n=1;
    for(k=0;k<200000;k=k+1) begin
      @(negedge clk);
      clr=($random%50==0); push=($random%2==0); pop=($random%2==0); din=$random; zero=($random%2000==0); go=($random%8!=0);
      if(k%1000==0) begin route=1+($random&1); if(k%5000==0) route=0; zero=1; end
      ci=($random%40==0)?$random:0; rl=0;
      rl[3:0]=$random&7; rl[7:4]=$random&7; rxe={rl[7:4]==0,rl[3:0]==0}; tl[3:0]=$random%9; tl[7:4]=$random%9; txf={tl[7:4]==8,tl[3:0]==8}; rd=$random;
      if (k%3!=0) begin push=0; end
      #1;
      if({ea,fa,la}!=={eb,fb,lb} || (!ea && da!==db) || ld) begin errs=errs+1; if(errs<9)$display("fifo differs at %0d",k); end
      if({r1,t1,m1,d1}!=={r2,t2,m2,d2}) begin errs=errs+1; if(errs<9)$display("route state differs at %0d %h %h",k,{r1,t1,m1,d1},{r2,t2,m2,d2}); end
      if({p1,q1}!=={p2,q2}) begin errs=errs+1; if(errs<9)$display("route differs at %0d",k); end
      if(q1[1] && td[31:16]!==rd[15:0] || q1[0] && td[15:0]!==rd[31:16]) errs=errs+1;
      if(|q1) moved=moved+1;
    end
    $display("equiv: %0d moves, %0d errors",moved,errs); $finish;
  end
endmodule
`default_nettype wire
