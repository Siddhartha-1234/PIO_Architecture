// line_stream with real line units: one sends queue words + CRC, a second one receives them (NRZI, stuffing, resync)
`timescale 1ns/1ps
`default_nettype none
module tb_line;
  reg clk=0, rst_n=0; always #5 clk=~clk; integer errs=0,checks=0,k,j,n,nb;
  reg [1:0] cwe=0; reg [15:0] ca=0,cd=0; reg clear=0,live=0,armed=0,ktx=0,krx=0,ltwe=0; reg [3:0] ls_sel=0; reg [15:0] ld=0;
  reg push=0; reg [15:0] din=0; reg rpop=0; reg flip=0;
  wire qe,qf,rf,re; wire [15:0] qd,rd,rdin; wire [3:0] rl; wire qp,rp;
  wire [1:0] on[0:1],grx[0:1],gtx[0:1],ldq[0:1],lb[0:1],tk[0:1],cs[0:1]; wire [1:0] fe,er,by;
  wire lev[0:1],lrb[0:1],lend[0:1],lerr[0:1],lok[0:1],lroom[0:1]; wire [15:0] lcrc[0:1];
  reg line=1; wire [31:0] pm[0:1],pv[0:1];
  always @(posedge clk) if(pm[0][0]) line<=pv[0][0];
  // sender = unit of SM0, receiver = unit of SM1
  line_stream t(.clk(clk),.rst_n(rst_n),.clear(clear),.cfg_we(cwe[0]),.cfg_addr(ca),.cfg_data(cd),.cfg_hit(),.cfg_word(),.bad(),.bad_at(),.live(live),.armed(armed),.abort(1'b0),.freeze(1'b0),.kick(ktx),
    .q_sel(),.q_empty(qe),.q_data(qd),.q_pop(qp),.r_sel(),.r_full(1'b0),.r_push(),.r_din(),.own_tx(),.own_rx(),.ls_on(on[0]),.ls_go_rx(grx[0]),.ls_go_tx(gtx[0]),.ls_load(ldq[0]),.ls_bit(lb[0]),.ls_take(tk[0]),.ls_crc_start(cs[0]),
    .ls_ev({1'b0,lev[0]}),.ls_rx_bit({1'b0,lrb[0]}),.ls_end({1'b0,lend[0]}),.ls_err({1'b0,lerr[0]}),.ls_crc_ok({1'b0,lok[0]}),.ls_crc({16'd0,lcrc[0]}),.ls_room({1'b0,lroom[0]}),.frame_end(fe[0]),.err(er[0]),.busy(by[0]));
  line_stream r(.clk(clk),.rst_n(rst_n),.clear(clear),.cfg_we(cwe[1]),.cfg_addr(ca),.cfg_data(cd),.cfg_hit(),.cfg_word(),.bad(),.bad_at(),.live(live),.armed(armed),.abort(1'b0),.freeze(1'b0),.kick(krx),
    .q_sel(),.q_empty(1'b1),.q_data(16'd0),.q_pop(),.r_sel(),.r_full(rf),.r_push(rp),.r_din(rdin),.own_tx(),.own_rx(),.ls_on(on[1]),.ls_go_rx(grx[1]),.ls_go_tx(gtx[1]),.ls_load(ldq[1]),.ls_bit(lb[1]),.ls_take(tk[1]),.ls_crc_start(cs[1]),
    .ls_ev({lev[1],1'b0}),.ls_rx_bit({lrb[1],1'b0}),.ls_end({lend[1],1'b0}),.ls_err({lerr[1],1'b0}),.ls_crc_ok({lok[1],1'b0}),.ls_crc({lcrc[1],16'd0}),.ls_room({lroom[1],1'b0}),.frame_end(fe[1]),.err(er[1]),.busy(by[1]));
  fifo #(.W(16),.DEPTH_LOG2(3)) q(clk,rst_n,1'b0,push,din,qp,qd,qe,qf,,1'b0,8'd0,);
  fifo #(.W(16),.DEPTH_LOG2(5)) z(clk,rst_n,1'b0,rp,rdin,rpop,rd,re,rf,,1'b0,8'd0,);
  genvar g; generate for(g=0;g<2;g=g+1) begin:u
    pio_line l(.clk(clk),.rst_n(rst_n),.pins_in({31'd0,line^flip}),.pin_mask(pm[g]),.pin_val(pv[g]),`LEGACY
      .ls_on(on[g][g]),.ls_go_rx(grx[g][g]),.ls_go_tx(gtx[g][g]),.ls_load(ldq[g][g]),.ls_bit(lb[g][g]),.ls_take(tk[g][g]),.ls_crc_start(cs[g][g]),.ls_ev(lev[g]),.ls_err(lerr[g]),.ls_room(lroom[g]),
      .rx_bit(lrb[g]),.line_end(lend[g]),.crc(lcrc[g]),.crc_ok(lok[g]),.cfg_we(ltwe),.cfg_sel(ls_sel),.cfg_data(ld));
  end endgenerate
  integer nfe0=0,nfe1=0,ne0=0,ne1=0; always @(posedge clk) begin if(fe[0]) nfe0<=nfe0+1; if(fe[1]) nfe1<=nfe1+1; if(er[0]) ne0<=ne0+1; if(er[1]) ne1<=ne1+1; end
  integer gap=0, mingap=9999, nbit=0, endgap=9999; reg meas=0;   // clocks between two bits on the line, and from the last bit to frame_end
  always @(posedge clk) begin
    if(pm[0][0]) begin if(meas && nbit>0 && gap+1<mingap) mingap<=gap+1; gap<=0; nbit<=nbit+1; end else gap<=gap+1;
    if(meas && fe[0] && gap+1<endgap) endgap<=gap+1; end
  task chk(input [31:0] a, input [31:0] b, input [8*30-1:0] s); begin checks=checks+1; if(a!==b) begin errs=errs+1; $display("FAIL %0s: got %h want %h (t=%0t j=%0d)",s,a,b,$time,j); end end endtask
  task ws(input [1:0] m, input [15:0] a, input [15:0] d); begin @(negedge clk); cwe=m; ca=a; cd=d; @(negedge clk); cwe=0; end endtask
  task wl(input [3:0] a, input [15:0] d); begin @(negedge clk); ltwe=1; ls_sel=a; ld=d; @(negedge clk); ltwe=0; end endtask
  reg [15:0] d[0:7]; reg [4:0] w; reg ms; reg [15:0] mk; reg [31:0] bits; reg old;
  initial begin
    repeat(3) @(negedge clk); rst_n=1; wl(9,16); wl(10,8); wl(12,16'h8005); wl(13,16'hFFFF); wl(14,16'h0000);
    for(j=0;j<40;j=j+1) begin
      armed=0; live=0; ms=j[0]; w=j[1]?8:16; n=1+(j%6); mk=(w==8)?16'h00FF:16'hFFFF;
      wl(11, j[2] ? 16'h01A0 : 16'h00A0);               // NRZI, resync, with or without stuffing
      ws(1,16'h0F00,16'h1F61|(ms<<4)); ws(1,16'h0F01,j[3]?0:n*w); ws(3,16'h0F02,w[3:0]);
      ws(2,16'h0F00,16'h1067|(ms<<4)|(1<<3)); ws(2,16'h0F01,n*w+16);
      for(k=0;k<n;k=k+1) begin d[k]=$random&mk; if(k==0) begin if(ms) d[0][w-1]=0; else d[0][0]=0; end if(k==1) d[1]=mk; @(negedge clk); push=1; din=d[k]; @(negedge clk); push=0; end
      live=1; armed=1; @(negedge clk); nfe0=0;nfe1=0;ne0=0;ne1=0; repeat(40) @(negedge clk); old=line; ktx=1; @(negedge clk); ktx=0;
      while(line==old) @(negedge clk); krx=1; @(negedge clk); krx=0;
      if(j>=30) begin repeat(16*(j-25)) @(negedge clk); flip=1; repeat(16) @(negedge clk); flip=0; end
      repeat(16*(n*w+16)*7/6+300) @(negedge clk);
      chk(nfe0,1,"send end"); chk(ne0,0,"send error"); if(j<30) begin chk(nfe1,1,"receive end"); chk(ne1,0,"receive error"); end else chk(ne1>0 || nfe1==0,1,"damage seen");
      for(k=0;k<n && j<30;k=k+1) begin chk(rd,d[k],"word"); @(negedge clk); rpop=1; @(negedge clk); rpop=0; end
      while(!re) begin rpop=1; @(negedge clk); end rpop=0;
    end
    // two frames that follow each other without a kick, the second is queued early; the last bit keeps its length
    for(j=0;j<2;j=j+1) begin
      armed=0; live=0; wl(11, 16'h01A0); ws(1,16'h0F00,j?16'h0F21:16'h0F61); ws(1,16'h0F01,16); ws(3,16'h0F02,0);
      for(k=0;k<3;k=k+1) begin @(negedge clk); push=1; din=16'hFFFF; end @(negedge clk); push=0; nbit=0; nfe0=0; ne0=0; mingap=9999; endgap=9999; meas=1; live=1; armed=1;
      repeat(16*3*45) @(negedge clk); chk(nfe0,3,"three frames"); chk(ne0,0,"no error"); chk(mingap>=16,1,"bit length kept"); chk(endgap>=16,1,"frame_end after the last bit");
      if(j) chk(nbit,3*18,"stuff bits"); meas=0;
    end
    $display("line: %0d checks, %0d errors",checks,errs); $finish;
  end
endmodule
`default_nettype wire
