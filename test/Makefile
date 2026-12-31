# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../src
# The same list as in info.yaml, read from there so that they cannot differ
PROJECT_SOURCES := $(shell sed -n 's/^ *- "\(.*\.v\)"/\1/p' $(SRC_DIR)/../info.yaml)

ifneq ($(GATES),yes)

# RTL simulation:
SIM_BUILD				= sim_build/rtl
ifeq ($(SRAM),yes)
COMPILE_ARGS += -DUSE_MACRO -DFUNCTIONAL
V32_MODELS = $(PDK_ROOT)/ihp-sg13cmos5l/libs.ref/sg13cmos5l_sram/verilog
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(filter-out sram_64x16_bb.v,$(PROJECT_SOURCES)))
VERILOG_SOURCES += $(V32_MODELS)/RM_IHPSG13_1P_64x16_c2.v $(V32_MODELS)/RM_IHPSG13_1P_core_behavioral.v
else
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))
endif

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DFUNCTIONAL
COMPILE_ARGS    += -DSIM
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v
# IHP SRAM model for the two program memories (RM_IHPSG13_1P_64x16_c2); FUNCTIONAL above selects its behavioural part
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_sram/verilog/RM_IHPSG13_1P_64x16_c2.v
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_sram/verilog/RM_IHPSG13_1P_core_behavioral.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)
# DEFS=-DV31_FULL: every block in its full size (does not fit on the tiles)
COMPILE_ARGS 		+= $(DEFS)

# Include the testbench sources:
VERILOG_SOURCES += $(PWD)/tb.v
TOPLEVEL = tb

comma := ,
# List test modules to run, separated by commas and without the .py suffix:
# The first four are the tests of version 2.1, unchanged except for the version number.
COCOTB_TEST_MODULES ?= test,test_line,test_v21,test_random,test_v3,test_v3_fabric,test_random_v3,test_parity,test_images,test_examples,test_heldout,test_v31,test_shared,test_can_node,test_jtag,test_ps2,test_swd,test_sram,test_v32,test_packets,test_datasheet,test_usb,test_units,test_ethernet,test_latency,test_devices
ifeq ($(GATES),yes)
# The example programs run on the RTL only: they add nothing about the netlist, and minutes of UART and I2C take hours there.
override COCOTB_TEST_MODULES := $(subst $(comma)test_devices,,$(subst $(comma)test_latency,,$(subst $(comma)test_ethernet,,$(subst $(comma)test_units,,$(subst $(comma)test_usb,,$(subst $(comma)test_datasheet,,$(subst $(comma)test_packets,,$(subst $(comma)test_examples,,$(COCOTB_TEST_MODULES)))))))))
endif
export V3_ROOT ?= $(PWD)/..

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
