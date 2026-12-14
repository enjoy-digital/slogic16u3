# SLogic16U3 Hardware

What is known (and missing) about the Sipeed SLogic16U3 for this project. Sources: the
[slogic16u3-trace](https://github.com/radiolok/slogic16u3-trace) project (USB3/trace pinout, DFU loader
protocol and flash layout), Sipeed's libsigrok driver ([sipeed/libsigrok](https://github.com/sipeed/libsigrok),
`slogic-dev` branch: stock register protocol), Gowin PnR dedicated pins checks (this project).

## FPGA

- Gowin **GW5AT-LV15MG132C1/I0** (GW5AT-15B, MBGA132): 15120 LUT4, 15279 registers, 630Kb BSRAM, one
  GTR12 SerDes quad (Q0, `GTR12_QUADB`/`GTR12_UPARA` primitives), PLLA, OSCA, IDES8/IDES16.
- Gowin IDE: **1.9.12.04** (device version B, as slogic16u3-trace), Q0 SerDes configuration generated with
  its GW5AT-15 `serdes_toml_to_csr_15k` (1.9.12 TOML schema, see USB3-PIPE `gw5/gen_toml_q0.py`): top/bias/TX
  driver registers identical to Gowin's USB 3.0 PHY IP configuration for this board. The 1.9.10 generic tool
  missed these registers (`rext_enable`, `pma_bias_enable`, `txdrv_poweron`) and wrote Q1 registers (absent
  on the GW5AT-15). 1.9.10 (`--device-version A`) still builds but rejects initialized BSRAMs (PA2128).
- GTR12 lane PLL: QPLL0 (default, as Gowin's USB 3.0 PHY IP on this board); QPLL1 (`--usb3-pll QPLL1`, as on
  the GW5AST-138B): no link on this board (hardware).

## Clocks

| Clock      | Source                                        | Notes                                                      |
|------------|-----------------------------------------------|------------------------------------------------------------|
| OSCA       | Internal oscillator (~207MHz / FREQ_DIV).     | ~51.7MHz measured with FREQ_DIV=4 (slogic16u3-trace).      |
| 125MHz XO  | External oscillator, enabled by D14 (=1).     | GTR12 Q0 REFCLK0 (dedicated A8/A7 pads) only.              |

No fabric clock input: accurate fabric clocks have to come from the GTR12 (TX fabric clock, from the
125MHz oscillator).

## USB3

- GTR12 Q0 lane 0: RX A2/A1, TX B3/C3 (dedicated), through a VL162 Type-C mux (orientation handled by
  the mux). 5Gbps only, no USB2 PHY (USB 2.0 hosts/cables: no enumeration).
- GTR12 settings on this board (hardware): QPLL0, CDR from Gowin's USB 3.0 PHY IP configuration (see
  USB3-PIPE `GW5AT15_Q0_QPLL0_OVERRIDES` in `usb3_pipe/gw5`). JTAG (Acorn baseboard FT2232, channel A):
  `openFPGALoader -c ft2232`, JTAGBone with `software/debug/openocd_slogic16u3.cfg`.
- C14: USB2 D+ pull-up control, kept at 0. H3/H2 and M2/M1: D+/D- comparators (TLVDS inputs), K3/K2,
  P2/P1: USB2 dx/termination balls (inputs, not driven).

## Inputs

| Channel | Ball | Channel | Ball | Channel | Ball | Channel | Ball |
|---------|------|---------|------|---------|------|---------|------|
| CH0     | J14  | CH4     | N13  | CH8     | N11  | CH12    | N9 (GCLK) |
| CH1     | J13  | CH5     | P13  | CH9     | P11  | CH13    | P9   |
| CH2     | N14  | CH6     | N12  | CH10    | N10  | CH14    | N8   |
| CH3     | P14  | CH7     | P12  | CH11    | P10  | CH15    | P8   |

- ~1/2 input dividers, no comparator or DAC on the board: the FPGA input buffers are the comparators.
- **Threshold** (gateware 0.4, found by the `slogic16u3_la`/`slogic16u3_probe` designs of
  [ciniml/fpga_samples](https://github.com/ciniml/fpga_samples)): the inputs are SSTL33_I buffers on the external VREF of
  bank 1 (ball **M8**), which is ball **J12** through an RC filter. J12 is driven with a pulse density, the
  threshold is VCCIO x density at the pins:
  - ~6.66V x density at the connector (stock firmware: 10-bit, `dac = V/3.33/2*1024`, 0-6V; ciniml measured
    6.7V x duty + 0.06V on CH0 with 3.35V and 4.9V references).
  - One VREF per bank: one threshold for the 16 channels.
  - Filter time constant ~0.3ms (measured: VREF settled ~1.5ms after a change from 3V to 0V).
  - Ripple: under one step (6.5mV) with pulses up to 256ns, ~4 steps with 1us pulses (measured), ~50mV
    expected with a 10-bit PWM at 61kHz: `gateware/threshold.py` uses a sigma-delta modulator with 64ns pulses.
  - Floating inputs read 0 to 0.03V (`slogic16u3_util threshold scan`). An internal pull-up (PULL_MODE=UP) takes
    a floating input above the highest threshold.
  - Before 0.4: LVCMOS15UD33 inputs (~0.75V fixed threshold at the pins, ~1.6V at the connector).
  - To do: scale and offset checked against a reference voltage per channel, inputs at 800MS/s with a signal.
- The channels can be driven as outputs (~1.2V at the connector through the dividers, slogic16u3-trace).
  - IO types are fixed in the bitstream (LVCMOS15UD33, the input type before 0.4, is input-only: Gowin `iotable`).
  - Output channels are therefore a build option (`--outputs CHn,...`): LVCMOS33 tristate IOs.
  - Drive is weak and low swing through the dividers: OK for scope triggers, 1.2/1.8V CMOS and SLogic16U3 inputs, not for 3.3V CMOS loads (V_IH 2V).
  - While tristate, the pin still captures, with the LVCMOS33 threshold (~2V at the pin, ~4.3V at the connector).
  - Level and drive at the connector: to be measured.

## Other IOs

| Signal      | Ball | Notes                                                    |
|-------------|------|----------------------------------------------------------|
| LED (red)   | G14  | Active high.                                             |
| UART TX/RX  | F14/E14 | On the 8-pin JST SH JTAG connector: AUX0/AUX1 tristate IOs (LVCMOS33, gateware 0.3). |
| JTAG        | G2/G3/J2/J3 | Dedicated JTAG pins (FT2232H on the connector).   |
| MODE button | RECONFIG_N (assumed) | Reconfiguration from the multiboot address. |

Gowin PnR dedicated pins (constraining IOs without the `use_*_as_gpio` options):

| Function          | Balls                                  |
|-------------------|----------------------------------------|
| MSPI / CPU-MSPI   | L13 (MSPI), K13, K14, L14, M14, M13    |
| READY / DONE      | M12 / L3                               |
| I2C               | M1                                     |
| SSPI / CPU-SSPI   | H3, H2 / K3, K2, P2, P1                |
| JTAG              | G2, G3, J2, J3                         |

## SPI Flash

- 16MB: application at 0x000000 (loaded at power-up), Sipeed DFU loader (golden image) at 0x800000. The
  GW5AT falls back to the golden image when the application fails its check.
- MSPI pins: K13, K14, L14, L13, M14, M13 (functions to be identified: probed at runtime by the Flash core
  pin mapping, see `slogic16u3_util flash probe`).

## DFU Loader (stock)

- USB `359f:30f1` (MODE button: LED blinks red), USB-to-SPI bridge on Bulk OUT/IN (interface 0), packets
  `[u32 command][u32 length][data]` on ten u32 SPI master registers (ATCSPI200-like): see
  `software/user/libslogic16u3/slogic_dfu.c` (from slogic16u3-trace `tools/slogic_dfu.py` / Sipeed web flasher).

## Stock Firmware (reference)

- USB `359f:3031`, Bulk IN EP 0x82, vendor requests 0x00 (read) / 0x01 (write) on 32-bit registers
  (CTRL 0x04: STOP/RUN/RST, AUX 0x0c: channel mask, samplerate (clock base + divider), threshold DAC,
  test pattern).
- Rates: 5-800MHz (800MHz/N), 4ch@800MHz, 8ch@400MHz, 16ch@200MHz.
- Wire format: sample-major, LSB = CH0, 8/nch samples per byte below 8 channels.
