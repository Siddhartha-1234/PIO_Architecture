SIM ?= icarus
TOPLEVEL_LANG = verilog
BOARD := $(abspath ..)
VERILOG_SOURCES := $(wildcard $(BOARD)/../src/*.v) $(BOARD)/fpga_la.v $(BOARD)/basys3_pio_top.v $(BOARD)/sim/xilinx_stubs.v $(BOARD)/sim/tb.v
BOARD_MHZ ?= 60
export BOARD_MHZ
COMPILE_ARGS += -DFPGA_GUARD_RAM
ifeq ($(BOARD_MHZ),40)
COMPILE_ARGS += -DBOARD40
endif
TOPLEVEL = board_tb
COCOTB_TEST_MODULES = test_board
export PYTHONPATH := $(BOARD)/tools:$(PYTHONPATH)
include $(shell cocotb-config --makefiles)/Makefile.sim
