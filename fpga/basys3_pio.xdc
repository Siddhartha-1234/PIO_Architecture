## basys3_pio.xdc
## Pin locations from Digilent's Basys-3-Master.xdc (Basys 3, XC7A35T-1CPG236C).
## Pmod pin numbers: pins 1-4 and 7-10 are signals, 5 and 11 are GND, 6 and 12 are 3.3 V.

## 100 MHz clock (the MMCM derives the 60 MHz clock from it automatically)
set_property -dict { PACKAGE_PIN W5  IOSTANDARD LVCMOS33 } [get_ports clk]
create_clock -name sys_clk -period 10.00 -waveform {0 5} [get_ports clk]

## Reset button (centre)
set_property -dict { PACKAGE_PIN U18 IOSTANDARD LVCMOS33 } [get_ports btnC]

## Pmod JA: SPI from the ESP32 (pins 1-4)
set_property -dict { PACKAGE_PIN J1  IOSTANDARD LVCMOS33 PULLUP true } [get_ports JA_CS_N]
set_property -dict { PACKAGE_PIN L2  IOSTANDARD LVCMOS33 } [get_ports JA_SCK]
set_property -dict { PACKAGE_PIN J2  IOSTANDARD LVCMOS33 } [get_ports JA_MOSI]
set_property -dict { PACKAGE_PIN G2  IOSTANDARD LVCMOS33 } [get_ports JA_MISO]

## Pmod JB: protocol pins 0-7 (in or out). Weak pull-ups for I2C-style open drain.
set_property -dict { PACKAGE_PIN A14 IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JB[0]}]
set_property -dict { PACKAGE_PIN A16 IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JB[1]}]
# JB pin 3 is USB D+ (card 25): a low-speed bus rests with D+ low, so a pull-DOWN. The camera drives this pin anyway.
set_property -dict { PACKAGE_PIN B15 IOSTANDARD LVCMOS33 PULLDOWN true } [get_ports {JB[2]}]
set_property -dict { PACKAGE_PIN B16 IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JB[3]}]
set_property -dict { PACKAGE_PIN A15 IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JB[4]}]
set_property -dict { PACKAGE_PIN A17 IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JB[5]}]
set_property -dict { PACKAGE_PIN C15 IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JB[6]}]
set_property -dict { PACKAGE_PIN C16 IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JB[7]}]

## Pmod JC: protocol pins 8-14 (out)
set_property -dict { PACKAGE_PIN K17 IOSTANDARD LVCMOS33 } [get_ports {JC[0]}]
set_property -dict { PACKAGE_PIN M18 IOSTANDARD LVCMOS33 } [get_ports {JC[1]}]
set_property -dict { PACKAGE_PIN N17 IOSTANDARD LVCMOS33 } [get_ports {JC[2]}]
set_property -dict { PACKAGE_PIN P18 IOSTANDARD LVCMOS33 } [get_ports {JC[3]}]
set_property -dict { PACKAGE_PIN L17 IOSTANDARD LVCMOS33 } [get_ports {JC[4]}]
set_property -dict { PACKAGE_PIN M19 IOSTANDARD LVCMOS33 } [get_ports {JC[5]}]
set_property -dict { PACKAGE_PIN P17 IOSTANDARD LVCMOS33 } [get_ports {JC[6]}]

## Pmod JXADC: protocol pins 15-19 (in). Pull-ups so an unconnected UART RX reads idle (1).
set_property -dict { PACKAGE_PIN J3  IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JXADC[0]}]
set_property -dict { PACKAGE_PIN L3  IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JXADC[1]}]
set_property -dict { PACKAGE_PIN M2  IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JXADC[2]}]
set_property -dict { PACKAGE_PIN N2  IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JXADC[3]}]
set_property -dict { PACKAGE_PIN K3  IOSTANDARD LVCMOS33 PULLUP true } [get_ports {JXADC[4]}]

## Built-in USB-UART (to the laptop, for the logic analyzer)
set_property -dict { PACKAGE_PIN B18 IOSTANDARD LVCMOS33 } [get_ports RsRx]
set_property -dict { PACKAGE_PIN A18 IOSTANDARD LVCMOS33 } [get_ports RsTx]

## LEDs
set_property -dict { PACKAGE_PIN U16 IOSTANDARD LVCMOS33 } [get_ports {led[0]}]
set_property -dict { PACKAGE_PIN E19 IOSTANDARD LVCMOS33 } [get_ports {led[1]}]
set_property -dict { PACKAGE_PIN U19 IOSTANDARD LVCMOS33 } [get_ports {led[2]}]
set_property -dict { PACKAGE_PIN V19 IOSTANDARD LVCMOS33 } [get_ports {led[3]}]
set_property -dict { PACKAGE_PIN W18 IOSTANDARD LVCMOS33 } [get_ports {led[4]}]
set_property -dict { PACKAGE_PIN U15 IOSTANDARD LVCMOS33 } [get_ports {led[5]}]
set_property -dict { PACKAGE_PIN U14 IOSTANDARD LVCMOS33 } [get_ports {led[6]}]
set_property -dict { PACKAGE_PIN V14 IOSTANDARD LVCMOS33 } [get_ports {led[7]}]
set_property -dict { PACKAGE_PIN V13 IOSTANDARD LVCMOS33 } [get_ports {led[8]}]
set_property -dict { PACKAGE_PIN V3  IOSTANDARD LVCMOS33 } [get_ports {led[9]}]
set_property -dict { PACKAGE_PIN W3  IOSTANDARD LVCMOS33 } [get_ports {led[10]}]
set_property -dict { PACKAGE_PIN U3  IOSTANDARD LVCMOS33 } [get_ports {led[11]}]
set_property -dict { PACKAGE_PIN P3  IOSTANDARD LVCMOS33 } [get_ports {led[12]}]
set_property -dict { PACKAGE_PIN N3  IOSTANDARD LVCMOS33 } [get_ports {led[13]}]
set_property -dict { PACKAGE_PIN P1  IOSTANDARD LVCMOS33 } [get_ports {led[14]}]
set_property -dict { PACKAGE_PIN L1  IOSTANDARD LVCMOS33 } [get_ports {led[15]}]

## All external pins are asynchronous to clk_sys: the design synchronises its inputs
## (2 flops) and the outputs are slow. So no input/output timing checks.
set_false_path -from [get_ports {btnC JA_CS_N JA_SCK JA_MOSI JB[*] JXADC[*] RsRx}]
set_false_path -to   [get_ports {JA_MISO JB[*] JC[*] led[*] RsTx}]

## Configuration (from the Digilent master file)
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]
