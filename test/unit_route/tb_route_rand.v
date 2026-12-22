// fifo_route: random validated frames against a model (all byte modes, freezes, backpressure, a frame arriving while one drains)
`timescale 1ns/1ps
`default_nettype none
module tb_route_rand;
  reg clk=0, rst_n=0; always #5 clk=~clk;
  integer errs=0, checks=0;
  reg cfg_we=0; reg [15:0] ca=0, cd=0; reg clear=0, zero=0, live=0, go=0; reg [1:0] route=0, ci=0;
  reg [63:0] ev=0; reg fo=0, fc=0, fd=0;
  reg [1:0] rpush=0; reg [15:0] rdin=0; reg [1:0] tpop=0; reg [1:0] hpush=0;
  wire [1:0] rxe,rxf,txe,txf,rpop,tpush,rclr,tclr,loop,ldone; wire [7:0] rl,tl; wire [31:0] rxd,txd,tdin; wire [15:0] ln;
  wire com,dis,busy,col,wm,bad,ch; wire [15:0] cw,ba,fst,fin; wire [31:0] moves; wire [7:0] dropped;
  fifo_route r(.clk(clk),.rst_n(rst_n),.clear(clear),.cfg_we(cfg_we),.cfg_addr(ca),.cfg_data(cd),.cfg_hit(ch),.cfg_word(cw),.bad(bad),.bad_at(ba),
    .zero(zero),.live(live),.armed(live),.go(go),.route(route),.route_set(route),.ev(ev),.fr_open(fo),.fr_close(fc),.fr_drop(fd),.sm_ok(1'b1),
    .rx_empty(rxe),.tx_full(txf),.rx_level(rl),.tx_level(tl),.rxq_data(rxd),.clr_in(ci),.rx_pop(rpop),.tx_push(tpush),.tx_din(tdin),
    .rx_clr(rclr),.tx_clr(tclr),.loop(loop),.loop_n(ln),.committed(com),.discarded(dis),.fr_busy(busy),.collecting(col),.wm_attn(wm),
    .fr_status(fst),.fr_info(fin),.moves(moves),.dropped(dropped));
  genvar s; generate for(s=0;s<2;s=s+1) begin:q
    fifo #(.W(16),.DEPTH_LOG2(3)) rx(clk,rst_n,rclr[s]|ci[s],rpush[s],rdin,rpop[s],rxd[16*s+:16],rxe[s],rxf[s],rl[4*s+:4],1'b0,8'd0,);
    fifo #(.W(16),.DEPTH_LOG2(3)) tx(clk,rst_n,tclr[s]|ci[s],tpush[s]|hpush[s],hpush[s]?rdin:tdin[16*s+:16],tpop[s],txd[16*s+:16],txe[s],txf[s],tl[4*s+:4],loop[s],ln[8*s+:8],ldone[s]);
  end endgenerate
  // sinks: random backpressure
  reg [15:0] got0[0:255], got1[0:4095]; integer n0=0,n1=0,nc=0,nd=0,nl=0; reg drain=1;
  always @(negedge clk) tpop <= drain ? {$random,1'b0}>>1 : 2'b00;
  always @(posedge clk) begin
    if(tpop[0]&&!txe[0]) begin got0[n0]<=txd[15:0]; n0<=n0+1; end
    if(tpop[1]&&!txe[1]) begin got1[n1]<=txd[31:16]; n1<=n1+1; end
    if(com) nc<=nc+1; if(dis) nd<=nd+1; if(|ldone) nl<=nl+1;
    if(|(tpush&txf)) begin errs=errs+1; $display("push into a full queue"); end
  end
  task chk(input [31:0] a, input [31:0] b, input [8*30-1:0] n); begin checks=checks+1; if(a!==b) begin errs=errs+1; $display("FAIL %0s: got %h want %h (t=%0t)",n,a,b,$time); end end endtask
  task w(input [15:0] a, input [15:0] d); begin @(negedge clk); cfg_we=1; ca=a; cd=d; @(negedge clk); cfg_we=0; chk(cw,d,"readback"); end endtask
  task idle(input integer n); repeat(n) @(negedge clk); endtask
  task fresh; begin live=0; go=0; @(negedge clk); clear=1; ci=3; ev=0; @(negedge clk); clear=0; ci=0; route=0; drain=1; n0=0;n1=0;nc=0;nd=0;nl=0; end endtask
  task arm; begin @(negedge clk); chk(bad,0,"bad"); live=1; zero=1; @(negedge clk); zero=0; go=1; @(negedge clk); end endtask
  task put(input m, input [15:0] d); begin @(negedge clk); while(rxf[m]) @(negedge clk); rpush=1<<m; rdin=d; @(negedge clk); rpush=0; end endtask
  task pulse(input integer e); begin @(negedge clk); ev[e]=1; @(negedge clk); ev[e]=0; end endtask
  reg [7:0] b[0:63]; integer i,j,k,len,tot,exp_bad,mode; reg [15:0] c, ew; reg [7:0] crc8; integer err_at;
  function [15:0] cr(input [15:0] x, input [7:0] d, input [15:0] p); integer z; begin cr=x; for(z=0;z<8;z=z+1) cr=(cr>>1)^((cr[0]^d[z])?p:16'd0); end endfunction
  function [15:0] cl(input [15:0] x, input [7:0] d, input [15:0] p); integer z; begin cl=x; for(z=7;z>=0;z=z-1) cl=(cl<<1)^((cl[15]^d[z])?p:16'd0); end endfunction
  task scratch(input integer n, input integer flip); // 1-Wire frame of n bytes, the last one CRC-8
    begin c=0; for(i=0;i<n;i=i+1) begin b[i]=(i==n-1)?c[7:0]:$random; c=cr(c,b[i],16'h008C); end
      if(flip>=0) b[flip/8]=b[flip/8]^(8'd1<<(flip%8)); end
  endtask
  task send(input integer n); begin pulse(3); for(i=0;i<n;i=i+1) put(0,{8'hEE,b[i]}); pulse(4); end endtask
  reg [7:0] x[0:70]; reg [15:0] want[0:4095]; integer nw, cutn, lim, m2, hi, on, good, wd; reg frz=0; reg wall=0;
  always @(negedge clk) if (live) begin go = frz ? ($random%4!=0) : 1'b1; if ($random%64==0) wall = $random; drain = !wall; end
  initial begin
    idle(3); rst_n=1; idle(2);
    for(k=0;k<120;k=k+1) begin
      fresh; route=1; m2=k%4; hi=(k>>2)&1; on=(k>>3)&1; cutn=$random&1; lim=($random&1)?32:20; frz=0; nw=0; good=0;
      w(16'h0C00,16'h0048|m2|(hi<<2)); w(16'h0C02,16'h0143); w(16'h0C03,(on*3)|(cutn<<2)); w(16'h0C04,lim&63); w(16'h0C06,16'h008C); w(16'h0C07,16'h0000); w(16'h0C08,16'h0000);
      arm; frz=k[4];
      for(j=0;j<12;j=j+1) begin
        len=2+({$random}%38); if(!m2[0]) len=len&~1; c=0;
        for(i=0;i<len;i=i+1) begin x[i]=(i==len-1)?c[7:0]:$random; c=cr(c,x[i],16'h008C); end
        exp_bad=(len>lim); if($random%4==0) begin x[{$random}%len]=8'h00; end
        c=0; for(i=0;i<len;i=i+1) c=cr(c,x[i],16'h008C); if(on && c!=0) exp_bad=1;
        while(nc+nd!=j) @(negedge clk);
        pulse(3); wd=0;
        for(i=0;i<len;i=i+(m2[0]?1:2)) begin
          if($random%3==0) idle({$random}%30);
          @(negedge clk); while(rxf[0]) @(negedge clk);
          rpush=1; rdin=m2[0]?{8'hEE,x[i]}:hi?{x[i],x[i+1]}:{x[i+1],x[i]};
          if(i+(m2[0]?1:2)>=len) ev[4]=1;                  // the end comes in the clock of the last word
          @(negedge clk); rpush=0; ev[4]=0;
        end
        if(!exp_bad) begin good=good+1; tot=len-cutn;
          for(i=0;i<tot;i=i+(m2[1]?1:2)) begin
            if(m2[1]) want[nw]={8'd0,x[i]}; else want[nw]=hi?{x[i],(i+1<tot)?x[i+1]:8'd0}:{(i+1<tot)?x[i+1]:8'd0,x[i]};
            nw=nw+1; end end
      end
      i=0; while((nc+nd!=12 || busy || !txe[1]) && i<20000) begin @(negedge clk); i=i+1; end idle(5);
      chk(nc,good,"frames"); chk(n1,nw,"words"); chk(dropped,0,"nothing lost"); chk(moves,nw,"moves");
      for(i=0;i<nw;i=i+1) chk(got1[i],want[i],"word");
    end
  $display("route random: %0d checks, %0d errors",checks,errs); $finish;
  end
endmodule
`default_nettype wire
