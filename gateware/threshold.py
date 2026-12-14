#
# This file is part of SLogic16U3.
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

"""Threshold: inputs threshold voltage (pulse density output filtered on the board to the VREF of the
input buffers).

The board has no comparator or DAC: CH0-CH15 go to the FPGA through ~1/2 dividers, the input buffers
(SSTL33_I) compare them to the external VREF of their bank (M8), which is the `pdm` pin (J12) through an
RC filter (~0.3ms time constant measured: settled ~2ms after a change). The threshold is then
VCCIO*density at the pins, ~2*VCCIO*density (~6.66V*density) at the connector, for all the channels (one
VREF per bank). See doc/HARDWARE.md.

`value`/2**bits is the density (THRESHOLD_BITS = 10: ~6.5mV steps at the connector, as the stock
firmware), from a first order sigma-delta modulator: pulses of `div` sys clock cycles (64ns at 62.5MHz),
spread over the period, for a VREF ripple under 1mV. A PWM of the same resolution (61kHz) would leave
~50mV of ripple at mid-scale with this filter.
"""

from migen import *

from litex.gen import *

# Constants ----------------------------------------------------------------------------------------

THRESHOLD_BITS    = 10
THRESHOLD_FULL    = 6.66 # V at the connector for a density of 1 (2*VCCIO, stock firmware scale).
THRESHOLD_DEFAULT = 1.65 # V (3.3V CMOS).

def threshold_value(volts):
    """Threshold register value for a threshold voltage at the connector."""
    return max(0, min(2**THRESHOLD_BITS - 1, round(volts/THRESHOLD_FULL*2**THRESHOLD_BITS)))

# Threshold ----------------------------------------------------------------------------------------

class Threshold(LiteXModule):
    def __init__(self, bits=THRESHOLD_BITS, div=4):
        self.value = Signal(bits) # i: Density (value/2**bits, quasi-static).
        self.pdm   = Signal()     # o: Pulse density output (registered).

        # # #

        # Sigma-Delta Modulator (first order: carry of an accumulator, one step every div cycles).
        count = Signal(max=max(div, 2))
        acc   = Signal(bits + 1)
        self.sync += [
            count.eq(count + 1),
            If(count == div - 1,
                count.eq(0),
                acc.eq(acc[:bits] + self.value),
            ),
            self.pdm.eq(acc[bits]),
        ]
