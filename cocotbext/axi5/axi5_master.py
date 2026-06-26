"""
AXI5 master model.

This master owns every channel (AW/W/B/AR/R) so it can drive the AXI5 sideband
signals and correlate the read-data response of an atomic transaction (which is
issued on the write-address channel but answered on the read-data channel).

Transactions are **pipelined**: multiple reads/writes/atomics may be in flight
at once.  Responses are routed back to the issuing operation by transaction ID,
so subordinates are free to return them out of order across IDs (responses for
the same ID are completed in issue order, as required by AXI).

Scope: INCR bursts with full byte-strobe support, plus single-element atomic
transactions.
"""

import logging
from collections import defaultdict, deque
from typing import NamedTuple, Optional

import cocotb
from cocotb.queue import Queue
from cocotb.triggers import Event, First, Timer

from cocotbext.axi.constants import AxiBurstType, AxiResp
from cocotbext.axi.reset import Reset

from .version import __version__
from ._debug import debug_enabled
from .channels import (
    AxiAW5Source, AxiW5Source, AxiB5Sink, AxiAR5Source, AxiR5Sink,
)
from .constants import (
    AWATOP_NON_ATOMIC, AWATOP_ATOMIC_SWAP, AWATOP_ATOMIC_COMPARE,
    AxiAtomicOp, atomic_store, atomic_load, is_atomic, atomic_returns_data,
)

MAX_BURST_LEN = 256
PAGE = 0x1000


def _safe_int(value):
    """Best-effort ``int()`` of a sampled signal; ``None`` if unresolvable (x/z).

    Optional response sidebands (``btagmatch``/``rpoison``/``rtagmatch``) are
    only driven by the subordinate for the transactions that use them; on every
    other transfer the wire is left undriven (x), so capture must tolerate that.
    """
    try:
        return int(value)
    except Exception:
        return None


class Axi5TimeoutError(TimeoutError):
    """Raised when a response is not received within the configured timeout."""


class Axi5WriteResp(NamedTuple):
    address: int
    length: int
    resp: AxiResp
    tagmatch: Optional[int] = None  # BTAGMATCH for an MTE write-MATCH, else None


class Axi5ReadResp(NamedTuple):
    address: int
    data: bytes
    resp: AxiResp
    poison: Optional[int] = None    # OR of RPOISON across beats, None if absent
    tagmatch: Optional[int] = None  # RTAGMATCH for an MTE read-MATCH, else None

    def __bytes__(self):
        return self.data


class Axi5AtomicResp(NamedTuple):
    address: int
    resp: AxiResp
    data: Optional[bytes]  # original memory contents for load/swap/compare


class _WriteOp:
    """In-flight write/atomic context, completed by the B collector."""
    __slots__ = ("address", "length", "remaining_bursts", "resp", "tagmatch",
                 "event")

    def __init__(self, address, length, n_bursts, event):
        self.address = address
        self.length = length
        self.remaining_bursts = n_bursts
        self.resp = AxiResp.OKAY
        self.tagmatch = None
        self.event = event


class _ReadOp:
    """In-flight read/atomic-read context, completed by the R collector."""
    __slots__ = ("address", "length", "num_bytes", "byte_lanes",
                 "start_offset", "cycle_offset", "first", "atomic",
                 "remaining_beats", "data", "resp", "poison", "tagmatch",
                 "event")

    def __init__(self, address, length, num_bytes, byte_lanes,
                 start_offset, cycle_offset, n_beats, atomic, event):
        self.address = address
        self.length = length
        self.num_bytes = num_bytes
        self.byte_lanes = byte_lanes
        self.start_offset = start_offset
        self.cycle_offset = cycle_offset
        self.first = True
        self.atomic = atomic
        self.remaining_beats = n_beats
        self.data = bytearray()
        self.resp = AxiResp.OKAY
        self.poison = None
        self.tagmatch = None
        self.event = event


class _WriteReq(NamedTuple):
    atop: int
    address: int
    data: bytes
    awid: int
    size: int
    sb: dict
    write_event: Event
    read_event: Optional[Event]  # set for atomics that return read data


class _ReadReq(NamedTuple):
    address: int
    length: int
    arid: int
    size: int
    sb: dict
    event: Event


class Axi5Master(Reset):
    def __init__(self, bus, clock, reset=None, reset_active_level=True,
                 timeout=None, timeout_unit="ns", debug=None):
        self.bus = bus
        self.clock = clock
        self.reset = reset

        # When set, awaiting a response longer than this raises Axi5TimeoutError.
        self.timeout = timeout
        self.timeout_unit = timeout_unit

        self.log = logging.getLogger(f"cocotb.{bus.write.aw._entity._name}")
        self.log.info("AXI5 master (pipelined)")
        self.log.info("cocotbext-axi5 version %s", __version__)

        self.aw = AxiAW5Source(bus.write.aw, clock, reset, reset_active_level)
        self.w = AxiW5Source(bus.write.w, clock, reset, reset_active_level)
        self.b = AxiB5Sink(bus.write.b, clock, reset, reset_active_level)
        self.ar = AxiAR5Source(bus.read.ar, clock, reset, reset_active_level)
        self.r = AxiR5Sink(bus.read.r, clock, reset, reset_active_level)

        self.address_width = len(self.aw.bus.awaddr)
        self.id_count = 2 ** len(self.aw.bus.awid)
        self.width = len(self.w.bus.wdata)
        self.byte_lanes = self.width // 8
        self.strb_mask = (1 << self.byte_lanes) - 1
        self.max_burst_size = (self.byte_lanes - 1).bit_length()

        self._wstrb_present = hasattr(self.w.bus, "wstrb")

        # Gated per-transaction tracing (env COCOTBEXT_AXI5_DEBUG or debug=).
        self.debug = debug_enabled() if debug is None else bool(debug)
        if self.debug:
            self.log.setLevel(logging.DEBUG)
            self.log.debug("debug tracing enabled (width=%d, byte_lanes=%d, "
                           "id_count=%d, max_burst_size=%d)",
                           self.width, self.byte_lanes, self.id_count,
                           self.max_burst_size)

        # request queues feeding the single AW/AR writer coroutines
        self._write_req_q = Queue()
        self._read_req_q = Queue()
        # per-ID FIFOs of in-flight ops, drained by the B/R collectors
        self._write_ops = defaultdict(deque)
        self._read_ops = defaultdict(deque)

        self._cur_wid = 0
        self._cur_rid = 0
        self.in_flight = 0
        self._idle = Event()
        self._idle.set()

        self._cr_writer = None
        self._cr_reader = None
        self._cr_b = None
        self._cr_r = None
        self._init_reset(reset, reset_active_level)

    # -- reset --------------------------------------------------------------

    def _handle_reset(self, state):
        if state:
            for cr in (self._cr_writer, self._cr_reader, self._cr_b, self._cr_r):
                if cr is not None:
                    cr.kill()
            self._cr_writer = self._cr_reader = self._cr_b = self._cr_r = None
            for ch in (self.aw, self.w, self.b, self.ar, self.r):
                ch.clear()
            self._flush_pending()
            self.in_flight = 0
            self._idle.set()
        else:
            if self._cr_writer is None:
                self._cr_writer = cocotb.start_soon(self._writer())
            if self._cr_reader is None:
                self._cr_reader = cocotb.start_soon(self._reader())
            if self._cr_b is None:
                self._cr_b = cocotb.start_soon(self._process_b())
            if self._cr_r is None:
                self._cr_r = cocotb.start_soon(self._process_r())

    def _flush_pending(self):
        for q in (self._write_req_q, self._read_req_q):
            while not q.empty():
                req = q.get_nowait()
                ev = getattr(req, "write_event", None) or getattr(req, "event", None)
                if ev is not None:
                    ev.set(None)
        for table in (self._write_ops, self._read_ops):
            for dq in table.values():
                while dq:
                    op = dq.popleft()
                    op.event.set(None)
            table.clear()

    # -- helpers ------------------------------------------------------------

    def idle(self):
        return self.in_flight == 0

    async def wait(self):
        while not self.idle():
            await self._idle.wait()

    # -- bubbles / backpressure --------------------------------------------

    def set_pause_generator(self, aw=None, w=None, b=None, ar=None, r=None):
        """Insert bubbles / delays by gating channel handshakes.

        Each argument is an iterator yielding truthy values to pause and falsy
        to resume; pass ``None`` to leave a channel unchanged.  Sources
        (``aw``/``w``/``ar``) gate ``VALID`` (outgoing bubbles); sinks
        (``b``/``r``) gate ``READY`` (response backpressure / delays).
        """
        for name, gen in (("aw", aw), ("w", w), ("b", b), ("ar", ar), ("r", r)):
            if gen is not None:
                getattr(self, name).set_pause_generator(gen)

    def clear_pause_generator(self):
        """Remove all pause generators (full-throughput, no bubbles)."""
        for ch in (self.aw, self.w, self.b, self.ar, self.r):
            ch.clear_pause_generator()

    # -- response waiting (with optional timeout) --------------------------

    async def _await_event(self, event):
        """Await a response Event, raising Axi5TimeoutError if it never fires."""
        if self.timeout is None or event.is_set():
            await event.wait()
            return event.data
        await First(event.wait(), Timer(self.timeout, self.timeout_unit))
        if not event.is_set():
            raise Axi5TimeoutError(
                f"AXI5 master: no response within "
                f"{self.timeout} {self.timeout_unit}")
        return event.data

    async def wait_for(self, event):
        """Await an Event returned by ``init_*`` honouring the master timeout."""
        return await self._await_event(event)

    def _next_wid(self):
        wid = self._cur_wid
        self._cur_wid = (self._cur_wid + 1) % self.id_count
        return wid

    def _next_rid(self):
        rid = self._cur_rid
        self._cur_rid = (self._cur_rid + 1) % self.id_count
        return rid

    def _set_sideband(self, txn, prefix, sb):
        """Apply optional sideband kwargs (wakeup/trace/loop/idunq/...)."""
        for name, value in sb.items():
            attr = prefix + name
            if hasattr(txn, attr):
                setattr(txn, attr, int(value))

    def _bursts(self, address, total_bytes, num_bytes):
        """Yield (burst_addr, beats) tuples respecting 4K and 256-beat limits."""
        remaining = (total_bytes + (address % num_bytes) + num_bytes - 1) // num_bytes
        cur = (address // num_bytes) * num_bytes
        while remaining > 0:
            beats = min(remaining, MAX_BURST_LEN)
            beats = min(beats, (PAGE - (cur & (PAGE - 1))) // num_bytes or 1)
            yield cur, beats
            cur += beats * num_bytes
            remaining -= beats

    def _count_bursts(self, address, total_bytes, num_bytes):
        return len(list(self._bursts(address, total_bytes, num_bytes)))

    def _track(self):
        self.in_flight += 1
        self._idle.clear()

    def _untrack(self):
        self.in_flight -= 1
        if self.in_flight == 0:
            self._idle.set()

    # -- write issue --------------------------------------------------------

    def init_write(self, address, data, awid=None, size=None,
                   atop=AWATOP_NON_ATOMIC, **sb):
        """Queue a write (non-blocking).  Returns an Event set with the result."""
        data = bytes(data)
        size = self.max_burst_size if size is None else size
        awid = self._next_wid() if awid is None else awid
        event = Event()
        self._track()
        if self.debug:
            self.log.debug("init_write  addr=0x%x len=%d awid=%d size=%d "
                           "atop=0x%02x", address, len(data), awid, size,
                           int(atop))
        self._write_req_q.put_nowait(
            _WriteReq(int(atop), address, data, awid, size, sb, event, None))
        return event

    async def write(self, address, data, awid=None, size=None, **sb):
        event = self.init_write(address, data, awid, size, **sb)
        return await self._await_event(event)

    async def _writer(self):
        while True:
            req = await self._write_req_q.get()
            num_bytes = 2 ** req.size
            n_bursts = self._count_bursts(req.address, len(req.data), num_bytes)

            op = _WriteOp(req.address, len(req.data), n_bursts, req.write_event)
            self._write_ops[req.awid].append(op)

            if req.read_event is not None:
                element = num_bytes
                rop = _ReadOp(req.address, element, element, self.byte_lanes,
                              req.address % self.byte_lanes, 0, 1,
                              atomic=True, event=req.read_event)
                self._read_ops[req.awid].append(rop)

            await self._send_write(req)

    async def _send_write(self, req):
        size = req.size
        data = req.data
        address = req.address
        num_bytes = 2 ** size

        word_addr = (address // self.byte_lanes) * self.byte_lanes
        aligned_addr = (address // num_bytes) * num_bytes
        start_offset = address % self.byte_lanes
        end_offset = ((address + len(data) - 1) % self.byte_lanes) + 1
        cycles = (len(data) + (address % num_bytes) + num_bytes - 1) // num_bytes

        beats = []
        offset = 0
        cycle_offset = aligned_addr - word_addr
        for k in range(cycles):
            start = start_offset if k == 0 else cycle_offset
            stop = end_offset if k == cycles - 1 else cycle_offset + num_bytes
            strb = (self.strb_mask << start) & self.strb_mask & \
                   (self.strb_mask >> (self.byte_lanes - stop))
            val = 0
            for j in range(start, stop):
                if offset < len(data):
                    val |= data[offset] << (j * 8)
                    offset += 1
            beats.append((val, strb))
            cycle_offset = (cycle_offset + num_bytes) % self.byte_lanes

        burst_addr = aligned_addr
        k = 0
        while k < cycles:
            beats_in_burst = min(cycles - k, MAX_BURST_LEN)
            beats_in_burst = min(
                beats_in_burst,
                (PAGE - (burst_addr & (PAGE - 1))) // num_bytes or 1)
            beats_in_burst = max(1, beats_in_burst)

            aw = self.aw._transaction_obj()
            aw.awid = req.awid
            aw.awaddr = burst_addr
            aw.awlen = beats_in_burst - 1
            aw.awsize = size
            aw.awburst = AxiBurstType.INCR
            if hasattr(aw, "awatop"):
                aw.awatop = int(req.atop)
            self._set_sideband(aw, "aw", req.sb)
            if self.debug:
                self.log.debug("  AW->      addr=0x%x awlen=%d awsize=%d "
                               "awid=%d", burst_addr, beats_in_burst - 1,
                               size, req.awid)
            await self.aw.send(aw)

            for i in range(beats_in_burst):
                val, strb = beats[k + i]
                w = self.w._transaction_obj()
                w.wdata = val
                if self._wstrb_present:
                    w.wstrb = strb
                w.wlast = (i == beats_in_burst - 1)
                self._set_sideband(w, "w", req.sb)
                await self.w.send(w)

            k += beats_in_burst
            burst_addr += beats_in_burst * num_bytes

    async def _process_b(self):
        while True:
            b = await self.b.recv()
            bid = int(getattr(b, "bid", 0))
            dq = self._write_ops.get(bid)
            assert dq, f"unexpected B response for id 0x{bid:x}"
            op = dq[0]
            resp = AxiResp(int(getattr(b, "bresp", AxiResp.OKAY)))
            if resp != AxiResp.OKAY:
                op.resp = resp
            if hasattr(b, "btagmatch"):
                tm = _safe_int(b.btagmatch)
                if tm is not None:
                    op.tagmatch = tm
            op.remaining_bursts -= 1
            if self.debug:
                self.log.debug("  <-B       bid=%d resp=%s remaining=%d",
                               bid, resp.name, op.remaining_bursts)
            if op.remaining_bursts == 0:
                dq.popleft()
                op.event.set(Axi5WriteResp(op.address, op.length, op.resp,
                                           op.tagmatch))
                self._untrack()

    # -- read issue ---------------------------------------------------------

    def init_read(self, address, length, arid=None, size=None, **sb):
        """Queue a read (non-blocking).  Returns an Event set with the result."""
        size = self.max_burst_size if size is None else size
        arid = self._next_rid() if arid is None else arid
        event = Event()
        self._track()
        if self.debug:
            self.log.debug("init_read   addr=0x%x len=%d arid=%d size=%d",
                           address, length, arid, size)
        self._read_req_q.put_nowait(
            _ReadReq(address, length, arid, size, sb, event))
        return event

    async def read(self, address, length, arid=None, size=None, **sb):
        event = self.init_read(address, length, arid, size, **sb)
        return await self._await_event(event)

    async def _reader(self):
        while True:
            req = await self._read_req_q.get()
            num_bytes = 2 ** req.size
            word_addr = (req.address // self.byte_lanes) * self.byte_lanes
            cycle_offset = ((req.address // num_bytes) * num_bytes) - word_addr
            n_beats = sum(b for _, b in self._bursts(req.address, req.length, num_bytes))

            op = _ReadOp(req.address, req.length, num_bytes, self.byte_lanes,
                         req.address % self.byte_lanes, cycle_offset, n_beats,
                         atomic=False, event=req.event)
            self._read_ops[req.arid].append(op)

            for burst_addr, beats in self._bursts(req.address, req.length, num_bytes):
                ar = self.ar._transaction_obj()
                ar.arid = req.arid
                ar.araddr = burst_addr
                ar.arlen = beats - 1
                ar.arsize = req.size
                ar.arburst = AxiBurstType.INCR
                self._set_sideband(ar, "ar", req.sb)
                await self.ar.send(ar)

    async def _process_r(self):
        while True:
            r = await self.r.recv()
            rid = int(getattr(r, "rid", 0))
            dq = self._read_ops.get(rid)
            assert dq, f"unexpected R response for id 0x{rid:x}"
            op = dq[0]
            cycle_resp = AxiResp(int(getattr(r, "rresp", AxiResp.OKAY)))
            if cycle_resp != AxiResp.OKAY:
                op.resp = cycle_resp
            cycle_data = int(r.rdata)

            if op.atomic:
                lane = op.address % op.byte_lanes
                for j in range(lane, lane + op.num_bytes):
                    op.data.append((cycle_data >> (j * 8)) & 0xff)
            else:
                start = op.start_offset if op.first else op.cycle_offset
                stop = op.cycle_offset + op.num_bytes
                for j in range(start, stop):
                    op.data.append((cycle_data >> (j * 8)) & 0xff)
                op.cycle_offset = (op.cycle_offset + op.num_bytes) % op.byte_lanes
                op.first = False

            if hasattr(r, "rpoison"):
                rp = _safe_int(r.rpoison)
                if rp is not None:
                    op.poison = rp if op.poison is None else (op.poison | rp)
            if hasattr(r, "rtagmatch"):
                tm = _safe_int(r.rtagmatch)
                if tm is not None:
                    op.tagmatch = tm

            op.remaining_beats -= 1
            if self.debug:
                self.log.debug("  <-R       rid=%d resp=%s rlast=%d "
                               "remaining=%d", rid, cycle_resp.name,
                               int(getattr(r, "rlast", 0)), op.remaining_beats)
            if op.remaining_beats == 0:
                dq.popleft()
                op.event.set(Axi5ReadResp(op.address,
                                          bytes(op.data[:op.length]), op.resp,
                                          op.poison, op.tagmatch))
                self._untrack()

    # -- atomics ------------------------------------------------------------

    def init_atomic(self, atop, address, data, awid=None, size=None, **sb):
        """Queue an atomic transaction (non-blocking).

        Returns an Event set with an :class:`Axi5AtomicResp`.
        """
        if not is_atomic(atop):
            raise ValueError("atop does not describe an atomic transaction")
        size = self.max_burst_size if size is None else size
        awid = self._next_wid() if awid is None else awid
        data = bytes(data)

        want_read = atomic_returns_data(atop)
        write_event = Event()
        read_event = Event() if want_read else None
        result_event = Event()

        self._track()
        if self.debug:
            self.log.debug("init_atomic atop=0x%02x addr=0x%x len=%d awid=%d "
                           "size=%d returns_read=%s", int(atop), address,
                           len(data), awid, size, want_read)
        self._write_req_q.put_nowait(
            _WriteReq(int(atop), address, data, awid, size, sb,
                      write_event, read_event))

        cocotb.start_soon(
            self._finish_atomic(address, write_event, read_event, result_event))
        return result_event

    async def _finish_atomic(self, address, write_event, read_event, result_event):
        await write_event.wait()
        wresp = write_event.data
        read_data = None
        resp = wresp.resp if wresp is not None else AxiResp.SLVERR
        if read_event is not None:
            await read_event.wait()
            if read_event.data is not None:
                rr = read_event.data
                read_data, rresp = rr.data, rr.resp
                if rresp != AxiResp.OKAY:
                    resp = rresp
        result_event.set(Axi5AtomicResp(address, resp, read_data))

    async def atomic(self, atop, address, data, awid=None, size=None, **sb):
        event = self.init_atomic(atop, address, data, awid, size, **sb)
        return await self._await_event(event)

    async def atomic_store(self, op, address, data, **kw):
        return await self.atomic(atomic_store(AxiAtomicOp(op)), address, data, **kw)

    async def atomic_load(self, op, address, data, **kw):
        return await self.atomic(atomic_load(AxiAtomicOp(op)), address, data, **kw)

    async def atomic_swap(self, address, data, **kw):
        return await self.atomic(AWATOP_ATOMIC_SWAP, address, data, **kw)

    async def atomic_compare(self, address, compare, swap, **kw):
        return await self.atomic(AWATOP_ATOMIC_COMPARE, address,
                                 bytes(compare) + bytes(swap), **kw)
