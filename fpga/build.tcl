# build.tcl: SRAM trial (guards, counters, Ethernet) for the Basys 3 at 60 MHz. Separate from basys3_pio and basys3_eth, which stays as it is.
#   vivado -mode batch -source build.tcl -tclargs NAME     NAME = perf (default) or retime
# Results in out/NAME/. The bitstream out/pio_test.bit is written only when setup and hold timing are met.
set dir [file dirname [file normalize [info script]]]
set name [expr {[llength $argv] ? [lindex $argv 0] : "perf"}]
set out $dir/out/$name
file mkdir $out
set_param general.maxThreads 6
read_verilog -define FPGA_GUARD_RAM [glob $dir/../src/*.v]
read_verilog $dir/basys3_pio_top.v
read_verilog $dir/fpga_la.v
read_xdc     $dir/basys3_pio.xdc
set opt [list -directive PerformanceOptimized -flatten_hierarchy full]
if {$name eq "retime"} { lappend opt -retiming }
synth_design -top basys3_pio_top -part xc7a35tcpg236-1 {*}$opt
proc slack {what} { return [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 $what]] }
puts "STAGE synth WNS [slack -setup]"
opt_design -directive ExploreWithRemap
place_design -directive ExtraTimingOpt
puts "STAGE place WNS [slack -setup]"
phys_opt_design -directive AggressiveExplore
puts "STAGE phys_opt WNS [slack -setup]"
route_design -directive AggressiveExplore -tns_cleanup
puts "STAGE route WNS [slack -setup]"
if {[slack -setup] < 0} { phys_opt_design -directive AggressiveExplore; puts "STAGE post-route WNS [slack -setup]" }
report_utilization    -file $out/utilization.rpt
report_timing_summary -max_paths 20 -file $out/timing.rpt
write_checkpoint -force $out/routed.dcp
set wns [slack -setup]; set whs [slack -hold]
puts "RESULT $name WNS $wns WHS $whs"
if {$wns < 0 || $whs < 0} { error "Timing FAILED: no bitstream" }
write_bitstream -force $out/pio_test.bit
file copy -force $out/pio_test.bit $dir/out/pio_test.bit
puts "Bitstream: $dir/out/pio_test.bit"
