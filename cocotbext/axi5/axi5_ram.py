"""
AXI5 memory-backed slave (RAM) model.

Implements a responder with a flat backing memory that understands the AXI5
extensions handled by this VIP:

* atomic transactions (AtomicStore/Load/Swap/Compare) via the shared ALU,
* data poison (WPOISON/RPOISON) tracked per 8-byte chunk,
* MTE allocation tags (AWTAGOP/ARTAGOP, WTAG/RTAG, BTAGMATCH/RTAGMATCH).

The R channel is served by a single driver coroutine fed from a queue so that
ordinary reads and atomic read-responses never drive the channel concurrently.
"""

import logging

import cocotb
from cocotb.queue import Queue

from cocotbext.axi.constants import AxiBurstType, AxiResp
from cocotbext.axi.reset import Reset

from .version import __version__
from ._debug import debug_enabled
from .channels import (
    AxiAW5Sink, AxiW5Sink, AxiB5Source, AxiAR5Sink, AxiR5Source,
)
from .constants import AxiTagOp, AxiTagMatch, MTE_TAG_BITS, is_atomic, AWATOP_ATOMIC_COMPARE
from .atomic import resolve_atomic
from .tag import TagStore
from .poison import PoisonMap

_TAG_MASK = (1 << MTE_TAG_BITS) - 1


class Axi5Ram(Reset):
    def __init__(self, bus, clock, reset=None, reset_active_level=True, size=2 ** 16,
                 base=0, decode_error=False, debug=None):
        self.bus = bus
        self.clock = clock
        self.reset = reset

        self.log = logging.getLogger(f"cocotb.{bus.write.aw._entity._name}")
        self.log.info("AXI5 RAM model")
        self.log.info("cocotbext-axi5 version %s", __version__)

        self.aw = AxiAW5Sink(bus.write.aw, clock, reset, reset_active_level)
        self.w = AxiW5Sink(bus.write.w, clock, reset, reset_active_level)
        self.b = AxiB5Source(bus.write.b, clock, reset, reset_active_level)
        self.ar = AxiAR5Sink(bus.read.ar, clock, reset, reset_active_level)
        self.r = AxiR5Source(bus.read.r, clock, reset, reset_active_level)

        self.size = size
        self.mem = bytearray(size)
        self.tags = TagStore()
        self.poison = PoisonMap()

        # Optional single-region address decode.  When ``decode_error`` is set,
        # the slave only responds to addresses in ``[base, base+size)``; any
        # access (or burst) outside that window completes with DECERR and has no
        # memory effect.  When unset (default) the address simply wraps modulo
        # ``size`` and every access returns OKAY (backward-compatible).
        self.base = base
        self._decode_error = decode_error

        self.width = len(self.w.bus.wdata)
        self.byte_lanes = self.width // 8
        self.strb_mask = (1 << self.byte_lanes) - 1
        self.max_burst_size = (self.byte_lanes - 1).bit_length()

        self._wstrb_present = hasattr(self.w.bus, "wstrb")
        self._wpoison_present = hasattr(self.w.bus, "wpoison")
        self._rpoison_present = hasattr(self.r.bus, "rpoison")
        self._wtag_present = hasattr(self.w.bus, "wtag")
        self._rtag_present = hasattr(self.r.bus, "rtag")

        # Gated per-transaction tracing (env COCOTBEXT_AXI5_DEBUG or debug=).
        self.debug = debug_enabled() if debug is None else bool(debug)
        if self.debug:
            self.log.setLevel(logging.DEBUG)
            self.log.debug("debug tracing enabled (region=[0x%x,0x%x) "
                           "decode_error=%s width=%d byte_lanes=%d)",
                           self.base, self.base + self.size, self._decode_error,
                           self.width, self.byte_lanes)

        self._r_queue = Queue()
        self._cr_write = None
        self._cr_read = None
        self._cr_rdrv = None
        self._init_reset(reset, reset_active_level)

    # -- backing-store access ----------------------------------------------

    def read_mem(self, address, length):
        return bytes(self.mem[address:address + length])

    def write_mem(self, address, data):
        self.mem[address:address + len(data)] = data

    def _in_region(self, address, length):
        """True if ``[address, address+length)`` lies within the mapped region."""
        return self.base <= address and address + length <= self.base + self.size

    # -- reset --------------------------------------------------------------

    def _handle_reset(self, state):
        if state:
            for cr in (self._cr_write, self._cr_read, self._cr_rdrv):
                if cr is not None:
                    cr.kill()
            self._cr_write = self._cr_read = self._cr_rdrv = None
            self.aw.clear()
            self.w.clear()
            self.b.clear()
            self.ar.clear()
            self.r.clear()
            while not self._r_queue.empty():
                self._r_queue.get_nowait()
        else:
            if self._cr_write is None:
                self._cr_write = cocotb.start_soon(self._process_write())
            if self._cr_read is None:
                self._cr_read = cocotb.start_soon(self._process_read())
            if self._cr_rdrv is None:
                self._cr_rdrv = cocotb.start_soon(self._r_driver())

    async def _r_driver(self):
        while True:
            r = await self._r_queue.get()
            await self.r.send(r)

    # -- bubbles / backpressure --------------------------------------------

    def set_pause_generator(self, aw=None, w=None, b=None, ar=None, r=None):
        """Insert bubbles / delays by gating channel handshakes.

        Each argument is an iterator yielding truthy values to pause and falsy
        to resume; pass ``None`` to leave a channel unchanged.  On the slave the
        request sinks (``aw``/``w``/``ar``) gate ``READY`` (request
        backpressure) while the response sources (``b``/``r``) gate ``VALID``
        (outgoing response bubbles).
        """
        for name, gen in (("aw", aw), ("w", w), ("b", b), ("ar", ar), ("r", r)):
            if gen is not None:
                getattr(self, name).set_pause_generator(gen)

    def clear_pause_generator(self):
        """Remove all pause generators (full-throughput, no bubbles)."""
        for ch in (self.aw, self.w, self.b, self.ar, self.r):
            ch.clear_pause_generator()

    # -- write path ---------------------------------------------------------

    async def _process_write(self):
        while True:
            aw = await self.aw.recv()
            awid = int(getattr(aw, "awid", 0))

            raw_addr = int(aw.awaddr)
            length = int(getattr(aw, "awlen", 0)) + 1
            size = int(getattr(aw, "awsize", self.max_burst_size))
            burst = AxiBurstType(int(getattr(aw, "awburst", AxiBurstType.INCR)))
            atop = int(getattr(aw, "awatop", 0))
            tagop = AxiTagOp(int(getattr(aw, "awtagop", 0)))
            num_bytes = 2 ** size
            span = num_bytes * length
            decode_ok = (not self._decode_error) or self._in_region(raw_addr, span)
            addr = (raw_addr - self.base) if self._decode_error else (raw_addr % self.size)
            aligned = (addr // num_bytes) * num_bytes

            if self.debug:
                self.log.debug("->AW       addr=0x%x awlen=%d awsize=%d "
                               "awid=%d atop=0x%02x%s", raw_addr, length - 1,
                               size, awid, atop,
                               "" if decode_ok else " OUT-OF-REGION")

            # collect all write beats
            payload = bytearray()
            strobes = []
            wtags = []
            wpoisons = []
            cur = aligned
            for n in range(length):
                w = await self.w.recv()
                data = int(w.wdata).to_bytes(self.byte_lanes, "little")
                strb = int(getattr(w, "wstrb", self.strb_mask)) if self._wstrb_present else self.strb_mask
                payload += data
                strobes.append(strb)
                if self._wpoison_present:
                    wpoisons.append(int(getattr(w, "wpoison", 0)))
                if self._wtag_present:
                    wtags.append(int(getattr(w, "wtag", 0)))

            b = self.b._transaction_obj()
            b.bid = awid
            b.bresp = AxiResp.OKAY if decode_ok else AxiResp.DECERR

            if not decode_ok:
                if self.debug:
                    self.log.debug("  DECERR    write addr=0x%x span=%d "
                                   "outside [0x%x,0x%x)", raw_addr, span,
                                   self.base, self.base + self.size)
                await self.b.send(b)
                continue

            if is_atomic(atop):
                self._do_atomic(atop, addr, size, payload, strobes, awid)
            else:
                self._do_normal_write(aligned, num_bytes, length, burst,
                                      payload, strobes, wpoisons)

            if tagop == AxiTagOp.UPDATE and self._wtag_present:
                tags = self._unpack_tags(wtags[0] if wtags else 0, addr, num_bytes * length)
                self.tags.apply(AxiTagOp.UPDATE, addr, num_bytes * length, tags)
            elif tagop == AxiTagOp.MATCH and self._wtag_present:
                tags = self._unpack_tags(wtags[0] if wtags else 0, addr, num_bytes * length)
                match = self.tags.apply(AxiTagOp.MATCH, addr, num_bytes * length, tags)
                if hasattr(b, "btagmatch"):
                    b.btagmatch = int(match)

            await self.b.send(b)

    @staticmethod
    def _wrap_bounds(aligned, num_bytes, length):
        """Lower/upper address of a WRAP burst's wrap window.

        For a WRAP burst the address wraps within an aligned block of
        ``num_bytes * length`` bytes; INCR/FIXED ignore these bounds.
        """
        total = num_bytes * length
        lower = (aligned // total) * total
        return lower, lower + total

    @staticmethod
    def _next_beat_addr(cur, num_bytes, burst, lower, upper):
        """Advance ``cur`` to the next beat address for the given burst type."""
        if burst == AxiBurstType.FIXED:
            return cur
        cur += num_bytes
        if burst == AxiBurstType.WRAP and cur >= upper:
            cur = lower
        return cur

    def _do_normal_write(self, aligned, num_bytes, length, burst,
                         payload, strobes, wpoisons):
        lower, upper = self._wrap_bounds(aligned, num_bytes, length)
        cur = aligned
        for n in range(length):
            beat = payload[n * self.byte_lanes:(n + 1) * self.byte_lanes]
            strb = strobes[n]
            word_addr = (cur // self.byte_lanes) * self.byte_lanes
            for i in range(self.byte_lanes):
                if strb & (1 << i):
                    a = (word_addr + i) % self.size
                    self.mem[a] = beat[i]
            if self._wpoison_present and n < len(wpoisons):
                self.poison.set_range(word_addr, self.byte_lanes, wpoisons[n])
            cur = self._next_beat_addr(cur, num_bytes, burst, lower, upper)

    def _do_atomic(self, atop, addr, size, payload, strobes, awid):
        # Gather the strobed write bytes in order; this yields a contiguous
        # operand (compare||swap for AtomicCompare) independent of byte lanes.
        operand = bytearray()
        for n, strb in enumerate(strobes):
            beat = payload[n * self.byte_lanes:(n + 1) * self.byte_lanes]
            for i in range(self.byte_lanes):
                if strb & (1 << i):
                    operand.append(beat[i])
        # AtomicCompare carries ``compare || swap``, so the memory element it
        # acts on is half the transferred operand; every other atomic operates
        # on the whole operand (its length, not the bus-derived ``num_bytes``,
        # which can be wider than the atomic element on a wide data bus).
        if atop == AWATOP_ATOMIC_COMPARE:
            element = len(operand) // 2
        else:
            element = len(operand)
        mem_old = self.read_mem(addr, element)
        mem_new, read_data = resolve_atomic(atop, mem_old, bytes(operand))
        self.write_mem(addr, mem_new)
        if self.debug:
            self.log.debug("  atomic    atop=0x%02x addr=0x%x elem=%d "
                           "old=%s new=%s read=%s", atop, addr, element,
                           mem_old.hex(), bytes(mem_new).hex(),
                           None if read_data is None else bytes(read_data).hex())
        if read_data is not None:
            self._enqueue_read_beat(awid, addr, size, read_data)

    def _enqueue_read_beat(self, rid, addr, size, data):
        num_bytes = 2 ** size
        lane = addr % self.byte_lanes
        word = bytearray(self.byte_lanes)
        word[lane:lane + num_bytes] = data[:num_bytes]
        r = self.r._transaction_obj()
        r.rid = rid
        r.rdata = int.from_bytes(word, "little")
        r.rlast = 1
        r.rresp = AxiResp.OKAY
        self._r_queue.put_nowait(r)

    # -- read path ----------------------------------------------------------

    async def _process_read(self):
        while True:
            ar = await self.ar.recv()
            arid = int(getattr(ar, "arid", 0))
            raw_addr = int(ar.araddr)
            length = int(getattr(ar, "arlen", 0)) + 1
            size = int(getattr(ar, "arsize", self.max_burst_size))
            burst = AxiBurstType(int(getattr(ar, "arburst", AxiBurstType.INCR)))
            tagop = AxiTagOp(int(getattr(ar, "artagop", 0)))
            num_bytes = 2 ** size
            span = num_bytes * length
            decode_ok = (not self._decode_error) or self._in_region(raw_addr, span)
            addr = (raw_addr - self.base) if self._decode_error else (raw_addr % self.size)
            cur = (addr // num_bytes) * num_bytes
            lower, upper = self._wrap_bounds(cur, num_bytes, length)

            if self.debug:
                self.log.debug("->AR       addr=0x%x arlen=%d arsize=%d "
                               "arid=%d%s", raw_addr, length - 1, size, arid,
                               "" if decode_ok else " OUT-OF-REGION")

            for n in range(length):
                r = self.r._transaction_obj()
                r.rid = arid
                r.rlast = 1 if n == length - 1 else 0
                if not decode_ok:
                    # No slave at this address: DECERR, data is don't-care.
                    r.rresp = AxiResp.DECERR
                    r.rdata = 0
                    self._r_queue.put_nowait(r)
                    cur = self._next_beat_addr(cur, num_bytes, burst, lower, upper)
                    continue
                word_addr = (cur // self.byte_lanes) * self.byte_lanes
                data = self.read_mem(word_addr % self.size, self.byte_lanes)
                r.rresp = AxiResp.OKAY
                r.rdata = int.from_bytes(data, "little")
                if self._rpoison_present and hasattr(r, "rpoison"):
                    r.rpoison = self.poison.beat_poison(word_addr, self.byte_lanes)
                if tagop in (AxiTagOp.TRANSFER, AxiTagOp.MATCH) and \
                        self._rtag_present and hasattr(r, "rtag"):
                    tags = self.tags.fetch(word_addr, self.byte_lanes)
                    r.rtag = self._pack_tags(tags)
                    if tagop == AxiTagOp.MATCH and hasattr(r, "rtagmatch"):
                        r.rtagmatch = int(AxiTagMatch.OK)
                self._r_queue.put_nowait(r)
                cur = self._next_beat_addr(cur, num_bytes, burst, lower, upper)

    # -- tag packing --------------------------------------------------------

    @staticmethod
    def _pack_tags(tags):
        value = 0
        for i, t in enumerate(tags):
            value |= (int(t) & _TAG_MASK) << (i * MTE_TAG_BITS)
        return value

    def _unpack_tags(self, value, address, length):
        from .constants import MTE_TAG_GRANULE_BYTES
        n = max(1, (length + MTE_TAG_GRANULE_BYTES - 1) // MTE_TAG_GRANULE_BYTES)
        return [(int(value) >> (i * MTE_TAG_BITS)) & _TAG_MASK for i in range(n)]
