// fifo_route with real queues: packing, unpacking, two routes, validated frames, clear, replay, watermarks
`timescale 1ns/1ps
`default_nettype none
module tb_route;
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
  reg [15:0] got0[0:255], got1[0:255]; integer n0=0,n1=0,nc=0,nd=0,nl=0; reg drain=1;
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
  initial begin
    idle(3); rst_n=1; idle(2);
    // both direct routes at once
    fresh; route=3; arm; for(k=0;k<20;k=k+1) begin put(0,k); put(1,16'h100+k); end idle(60);
    chk(n1,20,"route 0 words"); chk(n0,20,"route 1 words"); for(k=0;k<20;k=k+1) begin chk(got1[k],k,"r0"); chk(got0[k],16'h100+k,"r1"); end chk(moves,40,"moves");
    // pack 11 22 33, frame end, next frame 44 55
    for(j=0;j<2;j=j+1) begin
      fresh; route=1; w(16'h0C00,16'h0041|(j<<2)); arm; put(0,16'h11); put(0,16'h22); put(0,16'h33); pulse(4); put(0,16'h44); put(0,16'h55); idle(40);
      chk(n1,3,"packed words"); chk(got1[0],j?16'h1122:16'h2211,"pack0"); chk(got1[1],j?16'h3300:16'h0033,"pack1"); chk(got1[2],j?16'h4455:16'h5544,"pack2");
    end
    // frame end while the destination stands still and words are waiting: frames are not mixed
    fresh; route=1; w(16'h0C00,16'h0041); drain=0; arm; for(k=0;k<16;k=k+1) put(0,k); put(0,16'h77); put(0,16'h78); put(0,16'h79); pulse(4); put(0,16'hA0); put(0,16'hA1); idle(10); drain=1; idle(60);
    chk(n1,11,"stalled pack"); chk(got1[8],16'h7877,"sp8"); chk(got1[9],16'h0079,"sp9"); chk(got1[10],16'hA1A0,"sp10");
    // clear with a fragment
    fresh; route=1; w(16'h0C00,16'h0041); arm; put(0,16'h99); idle(3); @(negedge clk) ci=1; @(negedge clk) ci=0; put(0,16'h01); put(0,16'h02); idle(20);
    chk(n1,1,"clear"); chk(got1[0],16'h0201,"no stale fragment"); chk(dropped,1,"fragment counted");
    // unpack
    fresh; route=2; w(16'h0C01,16'h0006); arm; put(1,16'hAABB); put(1,16'hCCDD); idle(30); chk(n0,4,"unpacked");
    chk({got0[0],got0[1]},32'h00AA00BB,"u0"); chk({got0[2],got0[3]},32'h00CC00DD,"u1");
    // nine-byte scratchpad, packed, trailer cut; other route direct at the same time
    fresh; route=3; w(16'h0C00,16'h0049); w(16'h0C02,16'h0143); w(16'h0C03,16'h0007); w(16'h0C04,16'h0009); w(16'h0C06,16'h008C); w(16'h0C07,0); w(16'h0C08,0); arm;
    scratch(9,-1); put(1,16'hBEEF); send(9); idle(120);
    chk(n1,4,"scratchpad words"); for(k=0;k<4;k=k+1) chk(got1[k],{b[2*k+1],b[2*k]},"scratchpad"); chk(nc,1,"committed"); chk(n0,1,"direct beside"); chk(got0[0],16'hBEEF,"beef");
    for(j=0;j<72;j=j+1) begin scratch(9,j); send(9); idle(100); end
    chk(n1,4,"damaged frames send nothing"); chk(nd,72,"discards"); chk(fst,{8'd72,8'd9},"count and bytes"); chk(fin[4:2],4,"reason crc");
    scratch(9,-1); send(9); idle(120); chk(n1,8,"next frame is clean"); for(k=0;k<4;k=k+1) chk(got1[4+k],{b[2*k+1],b[2*k]},"after");
    put(0,16'h5A); idle(9); chk(dropped,1,"stray word"); chk(n1,8,"stray goes nowhere");
    send(5); idle(80); scratch(12,-1); send(12); idle(150); chk(n1,8,"too long"); chk(fin[4:2],1,"reason length"); chk(fst[5:0],12,"bytes of it");
    // coding error, sequencer drop, start without end
    pulse(3); put(0,1); put(0,2); pulse(5); pulse(4); idle(50); chk(fin[4:2],2,"reason coding");
    pulse(3); put(0,1); @(negedge clk) fd=1; @(negedge clk) fd=0; idle(30); chk(fin[4:2],6,"reason drop"); 
    k=nd; pulse(3); put(0,1); put(0,2); scratch(9,-1); send(9); idle(200); chk(nd,k+1,"no end"); chk(fin[4:2],5,"reason no end"); chk(n1,12,"frame after it"); chk(got1[8],{b[1],b[0]},"its words");
    // clear in the middle of a frame
    pulse(3); put(0,7); put(0,8); idle(30); k=dropped; @(negedge clk) ci=2; @(negedge clk) ci=0; chk(busy,0,"clear empties the buffer"); chk(dropped,k+1,"buffered word counted");
    scratch(9,-1); send(9); idle(150); chk(n1,16,"after clear");
    // two frames back to back while the first one drains against a wall
    fresh; route=1; w(16'h0C00,16'h004B); w(16'h0C02,16'h0143); w(16'h0C06,16'h008C); w(16'h0C07,0); w(16'h0C08,0); w(16'h0C03,16'h0003); drain=0; arm; scratch(12,-1); send(12); idle(150); chk(busy,1,"held");
    scratch(5,-1); send(5); idle(50); chk(tl[7:4],8,"full"); drain=1; idle(200); chk(n1,17,"both frames"); for(k=0;k<5;k=k+1) chk(got1[12+k],b[k],"second frame"); chk(nc,2,"two commits");
    // 33 bytes rejected, 32 accepted; also when the trailer would be cut
    for(j=0;j<2;j=j+1) begin
      fresh; route=1; w(16'h0C00,16'h0049); w(16'h0C02,16'h0143); w(16'h0C03,j<<2); arm; for(i=0;i<33;i=i+1) b[i]=i+1; send(33); idle(60);
      chk(n1,0,"33 bytes"); chk(nd,1,"33 discarded"); chk(fst[5:0],33,"33 counted"); send(32); idle(120); chk(n1,16,"32 bytes"); chk(got1[15],j?16'h001F:16'h201F,"last word"); chk(got1[0],16'h0201,"first");
    end
    // raw words, high byte first, first word opens, close after 7 bytes, CRC-16 0x1021 in the trailer; random
    fresh; route=2; w(16'h0C01,16'h000C); w(16'h0C02,16'h1000); w(16'h0C03,16'h0009); w(16'h0C04,16'h0700); w(16'h0C06,16'h1021); w(16'h0C07,16'hFFFF); w(16'h0C08,0); arm; tot=0;
    for(j=0;j<60;j=j+1) begin c=16'hFFFF; for(i=0;i<5;i=i+1) begin b[i]=$random; c=cl(c,b[i],16'h1021); end b[5]=c[15:8]; b[6]=c[7:0]; b[7]=8'h00;
      if(j%3==1) b[j%7]=b[j%7]^8'h10;
      for(i=0;i<4;i=i+1) put(1,{b[2*i],b[2*i+1]}); idle(90);
      if(j%3!=1) begin chk(got0[tot],{b[0],b[1]},"c0"); chk(got0[tot+1],{b[2],b[3]},"c1"); chk(got0[tot+2],{b[4],8'd0},"c2"); chk(fin[6]|fin[7],1,"partial mark"); tot=tot+3; end
      chk(n0,tot,"crc16 frames"); end
    // coding error with the very first word (first word opens, no CRC); a clock later as well
    for(j=0;j<2;j=j+1) begin fresh; route=1; w(16'h0C00,16'h0049); w(16'h0C02,16'h1140); arm;
      @(negedge clk); rpush=1; rdin=16'h12; if(j==0) ev[5]=1; @(negedge clk); rpush=0; ev[5]=(j==1); @(negedge clk); ev[5]=0; put(0,16'h34); pulse(4); idle(20);
      chk(nd,1,"early error"); chk(nc,0,"early error commit"); chk(fin[4:2],2,"early error reason"); end
    // sequencer close belongs to the validated route only
    fresh; route=3; w(16'h0C00,16'h0049); w(16'h0C01,16'h0001); w(16'h0C02,16'h0003); arm; put(1,16'h61); pulse(3); put(0,16'h1); put(0,16'h2); @(negedge clk) fc=1; @(negedge clk) fc=0; put(1,16'h62); idle(40);
    chk(n1,1,"seq close"); chk(got1[0],16'h0201,"seq frame"); chk(n0,1,"other route"); chk(got0[0],16'h6261,"other route not cut");
    // three short frames in a hurry behind a slow CRC: never mixed
    fresh; route=1; w(16'h0C00,16'h004B); w(16'h0C02,16'h1000); w(16'h0C03,16'h0003); w(16'h0C06,0); w(16'h0C07,0); w(16'h0C08,0); arm;
    put(0,1); put(0,2); put(0,3); pulse(4); put(0,16'h11); pulse(4); put(0,16'h21); pulse(4); idle(150); put(0,16'h31); pulse(4); idle(60);
    chk(n1,3,"nothing of the merged frames"); chk(nd,1,"one overrun"); chk(fin[4:2],7,"reason overrun"); put(0,16'h41); pulse(4); idle(60);  // the lost ends cost everything up to the next end
    chk(got1[0],1,"m0"); chk(got1[2],3,"m2"); chk(n1,4,"works again"); chk(got1[3],16'h41,"clean frame");
    // timeout
    fresh; route=1; w(16'h0C00,16'h0048); w(16'h0C02,16'h0003); w(16'h0C05,16'h0004); arm; pulse(3); put(0,1); idle(200); chk(nd,0,"not yet"); idle(80); chk(nd,1,"timeout"); chk(fin[4:2],3,"reason timeout");
    // impossible settings
    fresh; route=3; w(16'h0C00,8); w(16'h0C01,8); chk(bad,1,"two buffers"); chk(ba,16'h0C01,"at"); w(16'h0C01,0); w(16'h0C04,33); chk(ba,16'h0C04,"limit"); w(16'h0C04,0); chk(bad,0,"ok again");
    // watermarks
    fresh; w(16'h0C09,16'h0003); live=1; put(0,1); put(0,2); idle(2); chk(wm,0,"wm low"); put(0,3); idle(2); chk(wm,1,"wm high"); fresh; w(16'h0C09,16'h0200); live=1; idle(2); chk(wm,1,"tx low"); fresh;
    // replay: 3 words, 2 times again
    drain=0; w(16'h0C0A,16'h0002); w(16'h0C0B,1); rdin=16'h31; hpush=1; idle(1); rdin=16'h32; idle(1); rdin=16'h33; idle(1); hpush=0; arm; rdin=16'h44; hpush=1; idle(2); hpush=0; drain=1; idle(60);
    chk(n0,9,"replay words"); for(k=0;k<9;k=k+1) chk(got0[k],16'h31+(k%3),"replay"); chk(nl,1,"replay done"); chk(tl[3:0],0,"empty after it");
    fresh; drain=0; w(16'h0C0A,0); w(16'h0C0B,1); rdin=16'h55; hpush=1; idle(1); hpush=0; arm; drain=1; idle(100); chk(n0>30,1,"for ever"); live=0; idle(20); k=n0; idle(20); chk(n0,k,"stops"); chk(nl,0,"no done");
    $display("route: %0d checks, %0d errors",checks,errs); $finish;
  end
endmodule
`default_nettype wire
