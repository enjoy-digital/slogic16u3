#
# This file is part of SLogic16U3.
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

"""System: USB3 host model <-> USB3 Device Core (PHY stand-in, 64-bit Link Layer) <-> SLogic SoC (same
SoC as the hardware target: Analyzer, Flash, fixed CSR map), CSR accesses over EP0 (CommUSB) and
captures over the Bulk IN endpoint (Migen sim)."""

import unittest

from migen import *

from litex.gen import *

from litex.build.generic_platform import GenericPlatform, Pins

from test.usb3_models import host as usb3_host, device as usb3_device
from usb3_core.host_model import PHYStandIn, setup_packet

PyHost             = usb3_host.PyHost
pyhost_link_init   = usb3_host.pyhost_link_init
pyhost_control_in  = usb3_host.pyhost_control_in
pyhost_control_out = usb3_host.pyhost_control_out
pyhost_bulk_in     = usb3_host.pyhost_bulk_in
PairsPHY           = usb3_device.PairsPHY

from slogic_16u3 import SLogicBaseSoC
from gateware.analyzer import ANALYZER_MAGIC

from test.common import capture_reference, unpack

# Sim SoC ------------------------------------------------------------------------------------------

class SimSoC(SLogicBaseSoC):
    def __init__(self):
        platform = GenericPlatform("sim", [("dummy", 0, Pins(1))])
        SLogicBaseSoC.__init__(self, platform, clk_freq=125e6, ident="SLogic16U3 Sim")
        self.phy = phy = PHYStandIn()
        self.samples = Signal(8*16)
        self.add_slogic(PairsPHY(phy, self), self.samples, sample_cd="sys", fifo_depth=256)
        self.finalize()

# CSR Helpers --------------------------------------------------------------------------------------

def csr_addr(soc, name):
    """CSR byte address (fixed map) from the SoC CSR regions."""
    bank, reg = name.split("_", 1)
    region = soc.csr.regions[bank]
    offset = 0
    for csr in region.obj:
        if csr.name in (name, reg):
            return soc.mem_map["csr"] + region.origin + offset
        offset += 4*((csr.size + 31)//32)
    raise KeyError(name)

def wb_read(host, addr, n=1):
    data = yield from pyhost_control_in(host,
        setup_packet(0xc3, 0x00, addr & 0xffff, (addr >> 16) & 0xffff, 4*n))
    return [int.from_bytes(bytes(data[i:i+4]), "little") for i in range(0, len(data), 4)]

def wb_write(host, addr, words):
    data = [b for w in words for b in w.to_bytes(4, "little")]
    return (yield from pyhost_control_out(host,
        setup_packet(0x43, 0x00, addr & 0xffff, (addr >> 16) & 0xffff, 4*len(words)), data))

def csr_read(soc, host, name, n=1):
    words = yield from wb_read(host, csr_addr(soc, name), n)
    value = 0
    for w in words: # LiteX CSRs: most significant word first.
        value = (value << 32) | w
    return value

def csr_write(soc, host, name, value, n=1):
    words = [(value >> (32*(n - 1 - i))) & 0xffffffff for i in range(n)]
    return (yield from wb_write(host, csr_addr(soc, name), words))

# Tests --------------------------------------------------------------------------------------------

class TestSystem(unittest.TestCase):
    def run_system(self, scenario):
        soc  = SimSoC()
        host = PyHost(soc.phy)
        def main():
            yield from pyhost_link_init(host)
            yield from scenario(soc, host)
        run_simulation(soc, [host.driver(), host.monitor(), main()])

    def test_info(self):
        def scenario(soc, host):
            self.assertEqual((yield from csr_read(soc, host, "analyzer_magic")), ANALYZER_MAGIC)
            config = yield from csr_read(soc, host, "analyzer_config")
            self.assertEqual(config & 0xff, 16)
            self.assertEqual((config >> 8) & 0xff, 8)
            self.assertEqual((yield from csr_read(soc, host, "analyzer_base_rate")), 800000000)
            # Read/write a CSR (divider).
            self.assertTrue((yield from csr_write(soc, host, "analyzer_divider", 25)))
            self.assertEqual((yield from csr_read(soc, host, "analyzer_divider")), 25)
        self.run_system(scenario)

    def test_enumeration(self):
        # Linux enumeration sequence (short wLength requests: truncated responses), then a CSR read.
        def get_descriptor(host, value, length, index=0):
            return (yield from pyhost_control_in(host, setup_packet(0x80, 0x06, value, index, length)))
        def scenario(soc, host):
            dev = yield from get_descriptor(host, 0x0100, 18)
            self.assertEqual(len(dev), 18)
            self.assertEqual(dev[1], 0x01)
            bos = yield from get_descriptor(host, 0x0f00, 5)
            self.assertEqual(len(bos), 5)
            self.assertEqual(bos[1], 0x0f)
            bos = yield from get_descriptor(host, 0x0f00, bos[2] | (bos[3] << 8))
            self.assertEqual(bos[1], 0x0f)
            cfg = yield from get_descriptor(host, 0x0200, 9)
            self.assertEqual(len(cfg), 9)
            cfg = yield from get_descriptor(host, 0x0200, cfg[2] | (cfg[3] << 8))
            self.assertEqual(cfg[1], 0x02)
            for index, length in [(0, 255), (0, 4), (2, 255), (2, 2), (1, 255), (3, 255)]:
                string = yield from get_descriptor(host, 0x0300 | index, length, 0x0409 if index else 0)
                self.assertEqual(string[1], 0x03)
                self.assertEqual(len(string), min(length, string[0]) if length > 2 else length)
            self.assertEqual((yield from csr_read(soc, host, "analyzer_magic")), ANALYZER_MAGIC)
        self.run_system(scenario)

    def test_pattern_capture(self):
        # 16 channels, divider 4 (200MS/s), counter pattern, 1000 samples (2000 bytes: 2 packets).
        limit, divider, mode = 1000, 4, 2
        def scenario(soc, host):
            yield from csr_write(soc, host, "analyzer_divider", divider)
            yield from csr_write(soc, host, "analyzer_limit", limit, n=2)
            yield from csr_write(soc, host, "analyzer_control", (mode << 4) | (1 << 8) | 1)
            packets, _ = yield from pyhost_bulk_in(host, ept=1, count=2)
            data = [b for p in packets for b in p]
            words = [int.from_bytes(bytes(data[i:i+8]), "little") for i in range(0, len(data), 8)]
            ref = capture_reference(list(range(65536)), divider, mode, limit)
            self.assertEqual(unpack(words, mode, limit), ref)
            status = yield from csr_read(soc, host, "analyzer_status")
            self.assertEqual(status & 0b1110, 0b0010) # done, no overflow/error.
            self.assertEqual((yield from csr_read(soc, host, "analyzer_count", n=2)), limit)
        self.run_system(scenario)

    def test_packet_boundary_capture(self):
        # 509 samples of 16 channels: 1018 bytes, 1024 with the padding of the last word: a stream ending
        # on a packet boundary is followed by a zero-length packet (end of the host transfer).
        limit, divider, mode = 509, 4, 2
        def scenario(soc, host):
            yield from csr_write(soc, host, "analyzer_divider", divider)
            yield from csr_write(soc, host, "analyzer_limit", limit, n=2)
            yield from csr_write(soc, host, "analyzer_control", (mode << 4) | (1 << 8) | 1)
            packets, _ = yield from pyhost_bulk_in(host, ept=1, count=2)
            self.assertEqual([len(p) for p in packets], [1024, 0])
            data = [b for p in packets for b in p]
            words = [int.from_bytes(bytes(data[i:i+8]), "little") for i in range(0, len(data), 8)]
            ref = capture_reference(list(range(65536)), divider, mode, limit)
            self.assertEqual(unpack(words, mode, limit), ref)
        self.run_system(scenario)

    def test_trigger_capture(self):
        # 16 channels, divider 4, counter pattern (sample i = 4*i): level trigger on 0x0190 (sample
        # 100), 10 words of pre-trigger (from sample 60), 200 samples from the trigger cycle (to 300).
        divider, mode, value = 4, 2, 0x0190
        def scenario(soc, host):
            yield from csr_write(soc, host, "analyzer_divider", divider)
            yield from csr_write(soc, host, "analyzer_limit", 200, n=2)
            yield from csr_write(soc, host, "analyzer_trigger_level", ((value << 16) | (~value & 0xffff)))
            yield from csr_write(soc, host, "analyzer_pretrigger", 10)
            yield from csr_write(soc, host, "analyzer_trigger", 1)
            yield from csr_write(soc, host, "analyzer_control", (mode << 4) | (1 << 8) | 1)
            packets, _ = yield from pyhost_bulk_in(host, ept=1, count=1)
            data  = [b for p in packets for b in p]
            words = [int.from_bytes(bytes(data[i:i+8]), "little") for i in range(0, len(data), 8)]
            self.assertEqual(unpack(words, mode, 240), [(4*i) & 0xffff for i in range(60, 300)])
            status = yield from csr_read(soc, host, "analyzer_status")
            self.assertEqual(status & 0b11110, 0b10010) # done, triggered, no overflow/error.
            self.assertEqual((yield from csr_read(soc, host, "analyzer_trigger_count", n=2)), 100)
            self.assertEqual((yield from csr_read(soc, host, "analyzer_count", n=2)), 300)
        self.run_system(scenario)
