# SLogic16U3 Plan

Goal: an open alternative bitstream for the **Sipeed SLogic16U3** logic analyzer (Gowin GW5AT-15 with
the USB3 PHY in the FPGA transceivers), built with LiteX and [USB3-PIPE](https://github.com/enjoy-digital/usb3_pipe),
with low level C access and sigrok/PulseView and ngscopeclient on top.

## Process

Each step: **Implement -> Simulate (pytest/Migen, Verilator) -> Build (Gowin) -> Test on hardware
(scripted) -> Document -> Commit**. The Sipeed DFU loader (golden image at 0x800000) is never written:
the MODE button always gets back to it, the stock application can be restored at any time.

## Architecture

```
 CH0-CH15 --> Sampler (IDES8, 800MS/s base) --> Capture (test pattern, channel mode 4/8/16,
                                                  decimation /N, packer, sample limit)
                                                    |  sample clock domain (100MHz)
                                                 AsyncFIFO -> FIFO (BSRAM)
                                                    |  sys clock domain (62.5MHz, 64-bit)
 USB3 (GTR12 Q0, USB3-PIPE PHY + Device Core) <-- Bulk IN EP1: raw samples (sample-major, LSB=CH0)
                                              <-> EP0: CommUSB Wishbone bridge (CSRs: litex_server --usb)
 SPI Flash (MSPI) <-- Flash core (SPI engine, runtime pin mapping, page buffer): remote update
```

Host stack (layered, C first):

```
 libslogic16u3 (C: USB3 transport on libusb-1.0: EP0 CSR accesses, Bulk IN transfers ring; simulated device)
   -> slogic16u3_util (info/check/bench/clock/regs/flash/dfu), slogic16u3_record (raw/u8/VCD/CSV)
   -> libsigrok driver (litex-slogic): sigrok-cli, PulseView
   -> slogic16u3_scopehal_bridge (TwinLan) + scopehal driver "slogic": ngscopeclient
 Python: litex_server --usb (CommUSB), test models.
```

## Phases

| #  | Phase                    | Content                                                                                               | Status            |
|----|--------------------------|-------------------------------------------------------------------------------------------------------|-------------------|
| 0  | Board support            | LiteX-Boards platform/target completed (inputs, LED, osc enable, multiboot to DFU), pinout findings.  | Done (build)      |
| 1  | GW5AT-15 USB3 SerDes     | LiteICLink GTR12_QUADB/UPARA, USB3-PIPE Q0/125MHz configuration (Gowin serdes_toml_to_csr).           | Done (build)      |
| 2  | Gateware cores           | Sampler (IDES8), Capture (pattern/decimation/modes/packer/limit/overflow), Analyzer, Flash; tests.    | Done (sim)        |
| 3  | SoC                      | CRG, USB3 (PHY + Core + EP0 Wishbone + Bulk IN), fixed CSR map, Gowin build (fit/timings).            | Fit, timings WIP  |
| 4  | System simulation        | USB3 host model <-> Device Core <-> SoC: CSR accesses and pattern captures over Bulk IN.              | Done (sim)        |
| 5  | C host stack             | libslogic16u3 (USB3/sim transports), slogic16u3_util/slogic16u3_record, DFU loader client, C tests.               | Done (sim)        |
| 6  | sigrok / PulseView       | litex-slogic libsigrok driver, build script (libsigrok/libsigrokdecode/sigrok-cli/PulseView), tests.  | Done (sim)        |
| 7  | ngscopeclient            | slogic16u3_scopehal_bridge (TwinLan) + scopehal driver "slogic" (syntax checked), bridge tests.           | Done (sim)        |
| 8  | Remote update            | Flash pads probe, update with verify (app region only), DFU loader client, recovery docs.             | Done (sim)        |
| 9  | Hardware bring-up        | USB3 link, pattern capture, inputs, sample clock accuracy, rates, throughput, update on hardware.     | In progress       |
| 10 | Docs                     | README, GATEWARE/SOFTWARE/UPDATE/HARDWARE, promo video and stills.                                   | Done              |
| 11 | Hardware trigger (#1)    | Edge/level/pattern trigger, pre-trigger window in the capture FIFO, libslogic16u3/tools/sigrok/bridge. | Done (hardware)   |
| 12 | Outputs                  | Tristate AUX IOs + output channels (build option): trigger out, sync, periodic, GPIO, loopback test.   | Hardware (levels open) |

## Timing Closure (GW5AT-15B, Gowin 1.9.12.04)

| Clock         | Target   | Full design (place_option 2) | place_option 1/3/4  | 1.9.10 (GW5AT-15A, place_option 2) |
|---------------|----------|------------------------------|---------------------|------------------------------------|
| sys           | 62.5MHz  | 71.9MHz                      | 67.1/93.9/69.4MHz   | 65.4MHz                            |
| tx (PIPE)     | 125MHz   | 139.3MHz                     | 129.1/133.0/137.0MHz| 133.6MHz                           |
| rx            | 125MHz   | 188.1MHz                     | 178.1/200.6/165.4MHz| 175.7MHz                           |
| sample        | 100MHz   | 106.3MHz                     | 101.6/105.0/100.2MHz| 100.8MHz                           |

Full design: 13.3K/15.1K logic (88%), 95% CLS, 26/35 BSRAM, 2/2 PLLs. Gowin 1.9.12: timings met with 4 of the 5
place algorithms (0: unrouted), place_option 2 with the best margins (default); 1.9.10 only met them with
place_option 2. Gowin PnR has no seed: `scripts/build_best.py` builds the place algorithms in parallel and keeps
the one with the best margins (as slogic16u3-trace). Gateware 0.3: route_option 2 by default, all the place
algorithms meet the timings (doc/GATEWARE.md, Resources/Timings).

## Hardware Bring-up Steps

1. **Done**: USB3 enumeration (5000M, `SLogic16U3 LiteX`, descriptors/strings), EP0 CSR accesses (1000/1000
   write/read), `slogic16u3_util info` (U0). Findings:
   - QPLL1: no link (host sees no device); QPLL0 (Gowin's USB 3.0 PHY IP choice): default.
   - CDR/QPLL0 settings from Gowin's USB 3.0 PHY IP configuration (USB3-PIPE `GW5AT15_Q0_QPLL0_OVERRIDES`, `usb3_pipe/gw5`): with the
     serdes_toml_to_csr CDR value, RX 8b/10b errors prevent the training (Polling.Idle timeouts).
   - USB3-PIPE DPP RX adapter FIFO (asynchronous RAM read) mis-implemented by Gowin in block RAMs (EP0 Setups
     read back as zeros): FIFO buffered in USB3-PIPE, such memories mapped to distributed RAM by LiteX (Gowin
     toolchain).
   - Bring-up debug: `--with-jtagbone --with-usb3-debug` (LTSSM history, GTR12 status/UPAR, link statistics,
     Data Packets rings) over the JTAG port, `software/debug/usb3_debug.py`.
2. **Done** (full bitstream over JTAG): `slogic16u3_util check` 198/198 (counter pattern and pattern generator, all
   modes, 1kHz to 400MB/s, every sample checked; generator UART/SPI decoded by sigrok-cli on the device), `slogic16u3_util bench` 400MB/s sustained (30s) at 4ch@800MHz, 8ch@400MHz and 16ch@200MHz. Findings:
   - 32-bit capture CDC to sys (250MB/s at 62.5MHz): 64-bit words converted in the sample clock domain.
   - Bulk IN at ~370MB/s with a Max Burst of 8 (`--with-jtagbone --with-usb3-counters`: device waiting for a host
     request ~50% of the time, ACK TPs NumP counted down from Max Burst by the AMD xHCI): Max Burst 16, capture
     FIFO 2048x64 (16KB) against the host gaps.
3. Inputs: IDES8 bit order (Q0 first, from the Gowin model), CH0-CH15 mapping, LVCMOS15UD33 threshold, 800MS/s
   on 4 channels.
4. `slogic16u3_util clock`: sample clock accuracy (GTR12 TX clock source).
5. `slogic16u3_util flash probe`: MSPI pads functions, then defaults in the Flash core/LiteX-Boards.
6. Updates: **Done over DFU** (doc/INSTALL.md): `dfu dump` (16MB read twice, 104s), `dfu update --backup`
   (backup checked, 8MB erased, programmed, verified in 36s), our gateware boots from Flash (`check` 198/198,
   400MB/s), MODE gets back to the DFU loader from it, `dfu restore` (stock application back). The loader's
   fabric USB 2.0 is marginal on some hosts (AMD xHCI here: `error -71`): through a USB 2.0 hub, with transfer
   retries in the DFU client. **Open**: `slogic16u3_util flash update` (remote, from our gateware: MSPI pads probe),
   then a first release (`scripts/release.py`).
7. sigrok-cli/PulseView, ngscopeclient on the hardware. **Done** for sigrok-cli (scan, pattern generator UART
   decoded, hardware trigger and soft trigger fallback).
8. **Done**: hardware trigger (gateware 0.3 over JTAG): `slogic16u3_util check` 237/237 (trigger positions and
   every sample), 10s triggered captures at 400MB/s with a full pre-trigger window (4/8/16 channels, no
   overflow). Finding: the trigger status of the previous capture could be accepted by the next one (generation
   bit toggled one cycle before `triggered` cleared, sampled by the status CDC: first words dropped, 2/40
   captures): generation registered with the status.
9. Outputs: **Done** without probes: AUX0 GPIO drive/tristate (pad readback), `--outputs CH14,CH15` build:
   `loopback CH15 CH15`/`CH14 CH14` (output read back through its own pad and IDES8: latency 5 cycles), trigger
   out (CH14 periodic as the trigger source, CH15 pulse captured: trigger sample + 12 cycles + delay, exact
   width, 40/40). **Open**: AUX0 wired to CH0 (`loopback AUX0 CH0`), levels/drive at the connector (scope), two
   units sync. AUX1 reads random levels when left open (no pull).

10. Findings of 2026-12-11 (randomized short captures, `slogic16u3_util check` in a loop):
   - **Fixed**: a capture ending on a packet boundary (data padded to 64-bit words: multiple of 1024 bytes) had
     no short packet: host transfer pending, nothing returned. Host: pending transfer collected when the capture
     is done; gateware: zero-length packet (validated on hardware with the library
     of before the host fix: 1016/1019/1023/2041/3065/262139/262144/524288 samples of 8 channels).
   - **Fixed** (host): data of an aborted capture returned by the first capture of the next session.
   - **Worked around** (host), cause open: EP0 control transfers time out (about 1 in 1100 short captures at
     low rates) until the pending Bulk IN transfers are cancelled: `check` then failed all its next captures
     (1 run in ~10). Seen with USB3-PIPE of 2026-12-04 and master of 2026-12-09 (AMD Matisse xHCI). Traced
     on the device over JTAGBone (Header Packets history, Link Layer state):
     - It starts at the end of a stream: short DP, ACK TP (NumP=0), ACK TP (NumP=16: next host transfer
       queued), NRDY. The host then only sends ITPs: no SETUP for the control transfers, even 5ms later.
     - Same Header Packets as a capture that ends well; no Recovery, LBAD or retry, Header Packets all
       acknowledged, link in U0.
     - None in 16000 captures with a single host transfer queued (no second request, no NRDY).
     - libslogic16u3: the transfers still queued are cancelled when the stream ends (16000 captures OK).
     - Below the Header Packets (trace of the framing words of both directions at the PIPE, 16ns
       resolution): same order and timings as a capture that ends well (ACK TP received, LGOOD_n and LCRD_x
       sent 0.35us later, NRDY 50ns after them, its LGOOD_n and LCRD_x received 0.85us later). Holding the
       next packet until the LGOOD_n of every Header Packet received is queued (an ITP right before the ACK
       TP) does not change it. Nothing found on the device side: seen as a host controller behavior, not
       tested on another host.

## Flash Layout / Update

| Region            | Content                                                     | Written by                         |
|-------------------|-------------------------------------------------------------|------------------------------------|
| 0x000000-0x7fffff | Application bitstream (this project or the stock one).     | `slogic16u3_util update`, DFU loader   |
| 0x800000-0xffffff | Sipeed DFU loader (golden image).                           | Never.                             |

- The bitstream is built with multiboot to 0x800000: the MODE button (RECONFIG_N) reloads the DFU loader.
- A corrupted application fails its check at power-up and the GW5AT falls back to the golden image (DFU).
- Update from our gateware: `slogic16u3_util update app.bin` (erase/program/verify over EP0, replug to boot).
- Update from the DFU loader (stock or bricked unit): `slogic16u3_util dfu write app.bin` (Sipeed bridge protocol).

## Open Questions (Hardware)

- SPI Flash MSPI pins functions (K13/K14/L14/L13/M14/M13): probed at runtime (`slogic16u3_util flash probe`).
- Threshold (gateware 0.4: SSTL33_I inputs on the VREF of M8, pulse density on J12, doc/HARDWARE.md): scale and
  offset to check against a reference voltage, inputs at 800MS/s to check with a signal.
- Fabric reconfiguration from the gateware (reboot after update without replug): SAMB + ? (to investigate).
- Sample clock source: GTR12 TX clock (125MHz oscillator, accurate) vs OSCA (internal, inaccurate).
- IDES8 at 800Mb/s on the LVCMOS15UD33 inputs (stock: 800MS/s on 4 channels).
- 320/400MB/s captures: capture FIFO depth (BSRAMs left: ~9 x 18Kb), Bulk IN/Link Layer efficiency on the
  GW5AT-15 (bench: overflow at the start).
- Generate the CDR/QPLL0 settings from the TOML (serdes_toml_to_csr keys) instead of overrides.

## Ideas (beyond stock)

- Hardware trigger follow-ups: multi-stage (sequence) triggers, trigger counter/holdoff, external trigger
  input/output, deeper pre-trigger (RLE compressed pre-trigger window: no RAM on the board).
- RLE compression (much longer captures on slow signals over the same USB bandwidth).
- External clock (state analysis) on CH12 (global clock input), clock qualifier.
- Output mode on spare channels (the inputs can be driven through the dividers; the internal pattern
  generator is a capture source only).
- Frequency counter / timestamps per channel, glitch detection.
- Trace receiver mode (TPIU/PIB, as slogic16u3-trace), protocol offload (UART/SPI decoders in gateware).
- USB serial number from the GW5AT DNA (OTP), multiple units.
