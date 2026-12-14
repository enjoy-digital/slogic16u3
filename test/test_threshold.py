#
# This file is part of SLogic16U3.
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

"""Threshold: pulse density output of the Threshold core, register value of a threshold voltage, reset value of
the Analyzer register (Migen sim)."""

import unittest

from migen import *

from gateware.threshold import *
from gateware.analyzer  import Analyzer

class TestThreshold(unittest.TestCase):
    def test_value(self):
        self.assertEqual(threshold_value(0),    0)
        self.assertEqual(threshold_value(1.65), 254)
        self.assertEqual(threshold_value(3.33), 512)
        self.assertEqual(threshold_value(10),   2**THRESHOLD_BITS - 1)
        self.assertEqual(threshold_value(-1),   0)

    def test_pdm(self):
        # High cycles per period (2**bits steps of div cycles): div*value, in pulses of div cycles spread
        # over the period (value <= half scale: as many pulses as the value).
        div = 4
        for value in [0, 1, 254, 512, 1023]:
            dut = Threshold(div=div)
            pdm = []
            def generator():
                yield dut.value.eq(value)
                for _ in range(16):
                    yield
                for _ in range(div*2**THRESHOLD_BITS):
                    pdm.append((yield dut.pdm))
                    yield
            run_simulation(dut, generator())
            with self.subTest(value=value):
                self.assertEqual(sum(pdm), div*value)
                rising = sum(1 for a, b in zip(pdm, pdm[1:] + pdm[:1]) if not a and b)
                self.assertEqual(rising, min(value, 2**THRESHOLD_BITS - value))

    def test_reset(self):
        # The Analyzer threshold is the default one before the host writes the register.
        dut = Analyzer(cd="sys", fifo_depth=64)
        dut.add_csr()
        def generator():
            yield
            self.assertEqual((yield dut.threshold), threshold_value(THRESHOLD_DEFAULT))
        run_simulation(dut, generator())

if __name__ == "__main__":
    unittest.main()
