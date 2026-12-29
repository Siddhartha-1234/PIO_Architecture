# program.tcl: send the bitstream to the Basys 3 over USB.
# The board must be plugged in and switched on.
# In the Vivado Tcl console (after build.tcl):
#   source program.tcl

set dir [file dirname [file normalize [info script]]]
set bit $dir/out/pio_test.bit

open_hw_manager
connect_hw_server
open_hw_target

set dev [lindex [get_hw_devices xc7a35t*] 0]
current_hw_device $dev
set_property PROGRAM.FILE $bit $dev
program_hw_devices $dev

close_hw_target
disconnect_hw_server
close_hw_manager
puts "Programmed $bit"
