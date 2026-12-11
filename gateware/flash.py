#
# This file is part of SLogic16U3.
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

"""Flash: SPI Flash master for the configuration SPI Flash (remote update).

- Pins: npads tristate pads (MSPI), CLK/CS_N/MOSI/MISO roles mapped at runtime to any pad (the pads
  functions are probed by the host: JEDEC ID read with each mapping). All pads are inputs while the
  core is disabled (default), pads in `high` are driven high when enabled (ex: WP_N/HOLD_N).
- Transfers: full-duplex SPI mode 0 transfers of `length` bytes from a buffer (Wishbone, bytes in
  little-endian words): the bytes to send are written to the buffer (Wishbone writes), each received
  byte replaces the sent one (Wishbone reads, at the same offsets): the buffer is written before each
  transfer. CS_N asserted during the transfer, kept asserted after it with `hold` (multi-part commands).
  Buffer: one single port byte memory (1 BSRAM: wider than 18 bits, a Gowin memory takes 2), Wishbone
  words accessed byte per byte (5 cycles per access), held while a transfer is running.

A 512-byte buffer covers a Page Program (4-byte header + 256 bytes) or a read of up to 508 bytes in a
single transfer.
"""

from migen import *
from migen.genlib.cdc import MultiReg

from litex.gen import *

from litex.soc.interconnect.csr import *
from litex.soc.interconnect     import wishbone

# Constants ----------------------------------------------------------------------------------------

FLASH_ROLES = ["clk", "cs_n", "mosi", "miso"]

# Flash --------------------------------------------------------------------------------------------

class Flash(LiteXModule):
    def __init__(self, pads=None, npads=6, buffer_size=512, default_pins=None, default_enable=False):
        npads = npads if pads is None else len(pads)
        assert npads <= 8
        assert buffer_size in [256, 512, 1024]
        self.bus = bus = wishbone.Interface(data_width=32, address_width=32, addressing="word")
        self.buffer_size = buffer_size

        # Control.
        self.enable  = Signal(reset=default_enable)  # i: Pads driven (else all inputs).
        self.pins    = [Signal(3, name=f"pin_{r}") for r in FLASH_ROLES] # i: Pad index of each role.
        self.high    = Signal(npads)                 # i: Pads driven high when enabled.
        self.divider = Signal(8, reset=2)            # i: SPI clock = sys/(2*(divider + 1)), divider >= 2.
        self.length  = Signal(max=buffer_size + 1)   # i: Transfer length (bytes).
        self.hold    = Signal()                      # i: Keep CS_N asserted after the transfer.
        self.start   = Signal()                      # i: Start a transfer (pulse).
        self.release = Signal()                      # i: Release CS_N (pulse, after a hold).

        # Status.
        self.busy = Signal() # o

        # Pads (without pads: tristate signals for simulation).
        self.pads_o  = Signal(npads)
        self.pads_oe = Signal(npads)
        self.pads_i  = Signal(npads)

        if default_pins is not None:
            for sig, pad in zip(self.pins, default_pins):
                sig.reset = pad

        # # #

        # Buffer -----------------------------------------------------------------------------------
        mem  = Memory(8, buffer_size)
        port = mem.get_port(write_capable=True)
        self.specials += mem, port

        # Wishbone: word accesses byte per byte while no transfer is running (synchronous read: byte
        # i read on cycle i + 1, ack on cycle 5).
        index  = Signal(max=buffer_size + 1) # Byte index of the transfer.
        store  = Signal()
        shift  = Signal(8)
        access = Signal()
        cnt    = Signal(3)
        self.comb += [
            access.eq(bus.cyc & bus.stb & ~bus.ack & ~self.busy),
            If(self.busy,
                port.adr.eq(index),
                port.dat_w.eq(shift),
                port.we.eq(store),
            ).Else(
                port.adr.eq(Cat(cnt[:2], bus.adr[:log2_int(buffer_size//4)])),
                port.dat_w.eq(Array([bus.dat_w[8*i:8*(i + 1)] for i in range(4)])[cnt[:2]]),
                port.we.eq(access & bus.we & ~cnt[2] & Array([bus.sel[i] for i in range(4)])[cnt[:2]]),
            ),
        ]
        self.sync += [
            bus.ack.eq(0),
            If(access,
                Case(cnt, {i + 1: bus.dat_r[8*i:8*(i + 1)].eq(port.dat_r) for i in range(4)}),
                If(cnt == 4,
                    bus.ack.eq(1),
                    cnt.eq(0),
                ).Else(
                    cnt.eq(cnt + 1)
                )
            ).Else(
                cnt.eq(0)
            ),
        ]

        # Pads -------------------------------------------------------------------------------------
        clk  = Signal()
        cs_n = Signal(reset=1)
        mosi = Signal()
        miso = Signal()
        pins_i = Signal(npads)
        clk_sel, cs_sel, mosi_sel, miso_sel = self.pins
        for p in range(npads):
            is_clk  = (clk_sel  == p)
            is_cs   = (cs_sel   == p)
            is_mosi = (mosi_sel == p)
            self.comb += [
                self.pads_oe[p].eq(self.enable & (is_clk | is_cs | is_mosi | self.high[p])),
                If(is_clk,
                    self.pads_o[p].eq(clk)
                ).Elif(is_cs,
                    self.pads_o[p].eq(cs_n)
                ).Elif(is_mosi,
                    self.pads_o[p].eq(mosi)
                ).Else(
                    self.pads_o[p].eq(1)
                ),
            ]
            if pads is not None:
                t = TSTriple()
                self.specials += t.get_tristate(pads[p])
                self.comb += [
                    t.oe.eq(self.pads_oe[p]),
                    t.o.eq(self.pads_o[p]),
                    self.pads_i[p].eq(t.i),
                ]
        self.specials += MultiReg(self.pads_i, pins_i)
        self.comb += miso.eq(Array(pins_i)[miso_sel])

        # SPI Engine -------------------------------------------------------------------------------
        # Half period >= 3 cycles: MISO (resynchronized, 2 cycles latency) sampled at the end of the
        # CLK high phase.
        tick    = Signal()
        tickc   = Signal(8)
        divider = Signal(8)
        self.comb += divider.eq(Mux(self.divider < 2, 2, self.divider))
        self.sync += [
            tick.eq(0),
            If(tickc == 0,
                tickc.eq(divider),
                tick.eq(1),
            ).Else(
                tickc.eq(tickc - 1)
            )
        ]
        bit  = Signal(3)
        held = Signal()

        self.fsm = fsm = FSM(reset_state="IDLE")
        fsm.act("IDLE",
            If(self.release, NextValue(held, 0)),
            If(self.start & (self.length != 0),
                NextValue(index, 0),
                NextState("LOAD")
            )
        )
        self.comb += cs_n.eq(~(held | ~fsm.ongoing("IDLE")))
        # Load the byte (synchronous read: one cycle).
        fsm.act("LOAD",
            self.busy.eq(1),
            NextState("LOAD-WAIT")
        )
        fsm.act("LOAD-WAIT",
            self.busy.eq(1),
            NextValue(shift, port.dat_r),
            NextValue(bit, 7),
            If(tick, NextState("LOW"))
        )
        # Mode 0: MOSI set with CLK low, MISO sampled on the CLK rising edge.
        fsm.act("LOW",
            self.busy.eq(1),
            mosi.eq(shift[7]),
            If(tick, NextState("HIGH"))
        )
        fsm.act("HIGH",
            self.busy.eq(1),
            clk.eq(1),
            mosi.eq(shift[7]),
            If(tick,
                NextValue(shift, Cat(miso, shift[:7])),
                If(bit == 0,
                    NextState("STORE")
                ).Else(
                    NextValue(bit, bit - 1),
                    NextState("LOW")
                )
            )
        )
        fsm.act("STORE",
            self.busy.eq(1),
            store.eq(1),
            NextValue(index, index + 1),
            If(index + 1 == self.length,
                NextValue(held, self.hold),
                NextState("END")
            ).Else(
                NextState("LOAD")
            )
        )
        # CS_N high time (or kept asserted with hold).
        fsm.act("END",
            self.busy.eq(1),
            If(tick, NextState("IDLE"))
        )

    def add_csr(self):
        self._control = CSRStorage(fields=[
            CSRField("enable",  size=1, offset=0, reset=self.enable.reset.value, description="Drive the Flash pads (else all inputs)."),
            CSRField("clk",     size=3, offset=4,  reset=self.pins[0].reset.value, description="CLK pad."),
            CSRField("cs_n",    size=3, offset=8,  reset=self.pins[1].reset.value, description="CS_N pad."),
            CSRField("mosi",    size=3, offset=12, reset=self.pins[2].reset.value, description="MOSI pad."),
            CSRField("miso",    size=3, offset=16, reset=self.pins[3].reset.value, description="MISO pad."),
            CSRField("high",    size=8, offset=20, description="Pads driven high (ex: WP_N/HOLD_N)."),
        ])
        self._divider = CSRStorage(8, reset=2, description="SPI clock = sys/(2*(divider + 1)), divider >= 2.")
        self._xfer    = CSRStorage(fields=[
            CSRField("length",  size=16, offset=0, description="Transfer length (bytes)."),
            CSRField("hold",    size=1,  offset=16, description="Keep CS_N asserted after the transfer."),
        ])
        self._ctrl = CSRStorage(fields=[
            CSRField("start",   size=1, offset=0, pulse=True, description="Start the transfer."),
            CSRField("release", size=1, offset=1, pulse=True, description="Release CS_N."),
        ])
        self._status = CSRStatus(fields=[
            CSRField("busy", size=1, offset=0),
        ])
        f = self._control.fields
        self.comb += [
            self.enable.eq(f.enable),
            self.pins[0].eq(f.clk),
            self.pins[1].eq(f.cs_n),
            self.pins[2].eq(f.mosi),
            self.pins[3].eq(f.miso),
            self.high.eq(f.high),
            self.divider.eq(self._divider.storage),
            self.length.eq(self._xfer.fields.length),
            self.hold.eq(self._xfer.fields.hold),
            self.start.eq(self._ctrl.fields.start),
            self.release.eq(self._ctrl.fields.release),
            self._status.fields.busy.eq(self.busy),
        ]
