"""
cocotb simulation test: AXI5 master <-> AXI5 RAM over the passthrough net bundle.

Requires a simulator and ``cocotbext-axi`` installed.  Run with the cocotb
test runner:

    cd cocotbext-axi5/tests
    SIM=verilator python3 test_axi5_ram.py
"""

import os
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

from cocotbext.axi5 import (
    Axi5Bus, Axi5Master, Axi5Ram,
    AxiAtomicOp, AxiResp, AxiTagOp, AxiTagMatch,
)
from cocotbext.axi5.axi5_master import Axi5TimeoutError


def cycle_pause():
    """A simple repeating bubble pattern: 1 idle cycle every 4."""
    while True:
        yield 0
        yield 0
        yield 0
        yield 1


async def reset(dut):
    dut.rst.value = 1
    for _ in range(10):
        await RisingEdge(dut.clk)
    dut.rst.value = 0
    await RisingEdge(dut.clk)


def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 2, units="ns").start())
    bus = Axi5Bus.from_prefix(dut, "axi")
    master = Axi5Master(bus, dut.clk, dut.rst, reset_active_level=True)
    ram = Axi5Ram(bus, dut.clk, dut.rst, reset_active_level=True, size=2 ** 16)
    return master, ram


@cocotb.test()
async def test_write_read(dut):
    master, ram = setup(dut)
    await reset(dut)

    payload = bytes(range(32))
    wr = await master.write(0x100, payload)
    assert wr.resp == AxiResp.OKAY

    rd = await master.read(0x100, len(payload))
    assert rd.resp == AxiResp.OKAY
    assert rd.data == payload, f"{rd.data.hex()} != {payload.hex()}"


@cocotb.test()
async def test_atomic_add(dut):
    master, ram = setup(dut)
    await reset(dut)

    await master.write(0x200, (100).to_bytes(8, "little"))
    resp = await master.atomic_load(AxiAtomicOp.ADD, 0x200, (5).to_bytes(8, "little"))
    # AtomicLoad returns the original value
    assert int.from_bytes(resp.data, "little") == 100
    rd = await master.read(0x200, 8)
    assert int.from_bytes(rd.data, "little") == 105


@cocotb.test()
async def test_atomic_swap(dut):
    master, ram = setup(dut)
    await reset(dut)

    await master.write(0x300, (0xAA).to_bytes(4, "little"))
    resp = await master.atomic_swap(0x300, (0xBB).to_bytes(4, "little"))
    assert int.from_bytes(resp.data, "little") == 0xAA
    rd = await master.read(0x300, 4)
    assert int.from_bytes(rd.data, "little") == 0xBB


@cocotb.test()
async def test_atomic_compare(dut):
    master, ram = setup(dut)
    await reset(dut)

    await master.write(0x400, (0x1234).to_bytes(4, "little"))
    # matching compare -> swap applied
    resp = await master.atomic_compare(
        0x400, (0x1234).to_bytes(4, "little"), (0xBEEF).to_bytes(4, "little"))
    assert int.from_bytes(resp.data, "little") == 0x1234
    rd = await master.read(0x400, 4)
    assert int.from_bytes(rd.data, "little") == 0xBEEF


@cocotb.test()
async def test_pipelined_out_of_order(dut):
    """Issue many writes/reads concurrently with distinct IDs and check that
    each completes with the correct data regardless of response ordering."""
    master, ram = setup(dut)
    await reset(dut)

    n = 8
    expected = {}

    # fire off all writes without awaiting (pipelined)
    write_events = []
    for i in range(n):
        addr = 0x1000 + i * 0x40
        payload = bytes([(i + j) & 0xff for j in range(16)])
        expected[addr] = payload
        write_events.append(master.init_write(addr, payload, awid=i % master.id_count))

    for ev in write_events:
        await ev.wait()
        assert ev.data.resp == AxiResp.OKAY

    # fire off all reads without awaiting; complete them out of issue order
    read_events = {}
    for i in range(n):
        addr = 0x1000 + i * 0x40
        read_events[addr] = master.init_read(addr, 16, arid=i % master.id_count)

    for addr in reversed(list(read_events)):
        ev = read_events[addr]
        await ev.wait()
        rr = ev.data
        assert rr.resp == AxiResp.OKAY
        assert rr.data == expected[addr], f"@0x{addr:x}: {rr.data.hex()} != {expected[addr].hex()}"

    await master.wait()


@cocotb.test()
async def test_bubbles_and_delays(dut):
    """Insert bubbles on the master's outgoing channels and backpressure on the
    response channels; data integrity must hold regardless of pacing."""
    master, ram = setup(dut)
    await reset(dut)

    # bubbles on AW/W/AR (VALID gaps) and delays on B/R (READY gaps)
    master.set_pause_generator(
        aw=cycle_pause(), w=cycle_pause(), ar=cycle_pause(),
        b=cycle_pause(), r=cycle_pause())
    # slave-side bubbles too: request backpressure on AW/W/AR (READY gaps) and
    # response bubbles on B/R (VALID gaps)
    ram.set_pause_generator(
        aw=cycle_pause(), w=cycle_pause(), ar=cycle_pause(),
        b=cycle_pause(), r=cycle_pause())

    payload = bytes((i * 7) & 0xff for i in range(64))
    await master.write(0x800, payload)
    rd = await master.read(0x800, 64)
    assert rd.data == payload

    master.clear_pause_generator()
    ram.clear_pause_generator()


@cocotb.test()
async def test_response_timeout(dut):
    """With a timeout configured, a lost/blocked response raises
    Axi5TimeoutError instead of hanging forever."""
    master, ram = setup(dut)
    await reset(dut)
    master.timeout = 200
    master.timeout_unit = "ns"

    # Hold the RAM's read-data channel ready low forever so R never returns.
    master.r.pause = True

    raised = False
    try:
        await master.read(0x100, 4)
    except Axi5TimeoutError:
        raised = True
    assert raised, "expected Axi5TimeoutError when no response is received"

    master.r.pause = False
    master.timeout = None


@cocotb.test()
async def test_decode_error(dut):
    """With an address-decode region configured, accesses inside the region
    succeed (OKAY) while accesses outside it return DECERR."""
    cocotb.start_soon(Clock(dut.clk, 2, units="ns").start())
    bus = Axi5Bus.from_prefix(dut, "axi")
    master = Axi5Master(bus, dut.clk, dut.rst, reset_active_level=True)
    # Single mapped window [0x0, 0x1000); out-of-region accesses must fail.
    ram = Axi5Ram(bus, dut.clk, dut.rst, reset_active_level=True,
                  size=0x1000, base=0x0, decode_error=True)
    await reset(dut)

    # in-region write/read -> OKAY
    wr = await master.write(0x40, b"\xde\xad\xbe\xef")
    assert wr.resp == AxiResp.OKAY
    rd = await master.read(0x40, 4)
    assert rd.resp == AxiResp.OKAY and rd.data == b"\xde\xad\xbe\xef"

    # out-of-region write -> DECERR (and no memory effect)
    wr = await master.write(0x4000, b"\x01\x02\x03\x04")
    assert wr.resp == AxiResp.DECERR, f"expected DECERR, got {wr.resp.name}"

    # out-of-region read -> DECERR on every beat
    rd = await master.read(0x4000, 8)
    assert rd.resp == AxiResp.DECERR, f"expected DECERR, got {rd.resp.name}"

    # a burst that starts in-region but crosses the top edge -> DECERR
    rd = await master.read(0xFFC, 16)
    assert rd.resp == AxiResp.DECERR, f"expected DECERR, got {rd.resp.name}"


@cocotb.test()
async def test_poison_roundtrip(dut):
    """Write data with the poison sideband set on a chunk and read it back;
    the RPOISON returned on the read must mirror what was written."""
    master, ram = setup(dut)
    await reset(dut)
    if not hasattr(master.w.bus, "wpoison"):
        return  # bus has no poison signals on this geometry; nothing to verify

    # poison the 8-byte chunk at 0xA00 (poison=1 -> chunk 0 of the beat)
    await master.write(0xA00, (0xCAFEBABE_DEADBEEF).to_bytes(8, "little"), poison=1)
    rd = await master.read(0xA00, 8)
    assert rd.resp == AxiResp.OKAY
    assert rd.poison == 1, f"expected rpoison=1, got {rd.poison}"

    # a separately written, unpoisoned chunk reads back clean
    await master.write(0xA80, (0).to_bytes(8, "little"), poison=0)
    rd = await master.read(0xA80, 8)
    assert rd.poison == 0, f"expected rpoison=0, got {rd.poison}"


@cocotb.test()
async def test_mte_tags(dut):
    """Store an MTE allocation tag (AWTAGOP=UPDATE) then check it with
    AWTAGOP=MATCH; BTAGMATCH must report OK for the right tag and FAIL
    otherwise."""
    master, ram = setup(dut)
    await reset(dut)
    if not (hasattr(master.w.bus, "wtag") and hasattr(master.b.bus, "btagmatch")):
        return  # bus has no MTE tag signals on this geometry; nothing to verify

    # one 16-byte granule at 0xB00 gets allocation tag 0x5
    await master.write(0xB00, bytes(16), tagop=int(AxiTagOp.UPDATE), tag=0x5)

    # MATCH with the stored tag -> OK
    wr = await master.write(0xB00, bytes(16), tagop=int(AxiTagOp.MATCH), tag=0x5)
    assert wr.tagmatch == int(AxiTagMatch.OK), f"expected OK, got {wr.tagmatch}"

    # MATCH with a different tag -> FAIL
    wr = await master.write(0xB00, bytes(16), tagop=int(AxiTagOp.MATCH), tag=0x3)
    assert wr.tagmatch == int(AxiTagMatch.FAIL), f"expected FAIL, got {wr.tagmatch}"

def test_axi5_ram_runner():
    from cocotb.runner import get_runner

    sim = os.getenv("SIM", "verilator")
    proj = Path(__file__).resolve().parent
    runner = get_runner(sim)
    runner.build(
        sources=[proj / "axi5_passthrough.sv"],
        hdl_toplevel="axi5_passthrough",
        always=True,
    )
    runner.test(hdl_toplevel="axi5_passthrough", test_module="test_axi5_ram")


if __name__ == "__main__":
    test_axi5_ram_runner()
