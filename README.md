# cocotbext-axi5

AXI5 Verification IP for [cocotb](https://www.cocotb.org/), built on top of
[cocotbext-axi](https://github.com/alexforencich/cocotbext-axi).

It adds the AXI5 features that AXI4 does not cover, and provides an AXI5
**master** and a memory-backed AXI5 **slave (RAM)**:

| Feature | Signals | Status |
|---|---|---|
| Atomic transactions | `AWATOP`, R-channel response | ADD/CLR/EOR/SET/SMAX/SMIN/UMAX/UMIN + Swap + Compare |
| Data poison | `WPOISON` / `RPOISON` | per-8-byte tracking |
| MTE allocation tags | `AWTAGOP`/`ARTAGOP`, `WTAG`/`RTAG`, `BTAGMATCH`/`RTAGMATCH` | transfer / update / match |
| Wakeup | `AWAKEUP` / `ARWAKEUP` | driven sideband |
| Trace | `AWTRACE` / `ARTRACE` | driven sideband |
| Loopback | `AWLOOP` / `ARLOOP` / `BLOOP` / `RLOOP` | driven sideband |
| Unique ID | `AWIDUNQ` / `ARIDUNQ` | driven sideband |

All signal widths are parameterized and inferred from the connected DUT.

## Architecture

The package separates **simulator-independent semantics** (fully unit tested
without a simulator) from the **cocotb integration layer**:

```
cocotbext/axi5/
  constants.py   AXI5 enums + AWATOP encode/decode + width helpers   (pure)
  atomic.py      atomic ALU + transaction resolver                   (pure)
  tag.py         MTE allocation-tag store                            (pure)
  poison.py      per-8-byte poison map                               (pure)
  channels.py    AXI5 bus/channel definitions (extends define_stream)
  axi5_master.py Axi5Master  (drives AW/W/AR, samples B/R, atomics)
  axi5_ram.py    Axi5Ram     (memory slave: atomics, tags, poison)
```

## AWATOP encoding (AXI5)

```
AWATOP[5:4]  00 non-atomic   01 AtomicStore   10 AtomicLoad   11 Swap/Compare
AWATOP[3]    operand endianness (0 little, 1 big)
AWATOP[2:0]  ADD CLR EOR SET SMAX SMIN UMAX UMIN
Swap    = 0x30      Compare = 0x31  (write data = compare || swap)
```

* **AtomicStore** – read-modify-write, B response only.
* **AtomicLoad** – read-modify-write, returns the *original* value on R.
* **AtomicSwap** – `mem = wdata`, returns original on R.
* **AtomicCompare** – if `mem == compare` then `mem = swap`, returns original on R.

## Usage

```python
from cocotbext.axi5 import Axi5Bus, Axi5Master, Axi5Ram, AxiAtomicOp

bus = Axi5Bus.from_prefix(dut, "axi")
master = Axi5Master(bus, dut.clk, dut.rst, reset_active_level=True)
ram    = Axi5Ram(bus, dut.clk, dut.rst, reset_active_level=True, size=2**16)

await master.write(0x100, b"hello world")
data = (await master.read(0x100, 11)).data

# atomic add, returns the original memory value
resp = await master.atomic_load(AxiAtomicOp.ADD, 0x200, (5).to_bytes(8, "little"))

# compare-and-swap
resp = await master.atomic_compare(0x400,
                                   (0x1234).to_bytes(4, "little"),
                                   (0xBEEF).to_bytes(4, "little"))

# AXI5 sidebands as keyword args
await master.write(0x10, b"\x01", awakeup=1, awtrace=1)
```

### Pipelined / out-of-order

The master is pipelined: the non-blocking `init_*` calls queue a transaction and
return a `cocotb` `Event`.  Many can be in flight at once and responses are
routed back to the issuing operation by transaction ID, so a subordinate may
return them out of order across IDs.

```python
# launch several transactions without awaiting
events = [master.init_write(0x1000 + i*0x40, payload[i], awid=i) for i in range(8)]
for ev in events:
    await ev.wait()            # ev.data is an Axi5WriteResp

r0 = master.init_read(0x1000, 64, arid=0)
r1 = master.init_read(0x2000, 64, arid=1)
await r1.wait(); await r0.wait()   # complete in any order

await master.wait()            # block until no transactions are in flight
```

### Bubbles, delays and timeouts

Insert handshake bubbles (gaps on `VALID`) and response backpressure (gaps on
`READY`) with pause generators, and bound how long a response may take:

```python
# 1-cycle bubble every 4 on the listed channels
master.set_pause_generator(aw=gen(), w=gen(), ar=gen(), b=gen(), r=gen())
master.clear_pause_generator()

# the slave supports the same API; on the RAM the request sinks (aw/w/ar) gate
# READY (request backpressure) and the response sources (b/r) gate VALID
ram.set_pause_generator(aw=gen(), w=gen(), ar=gen(), b=gen(), r=gen())
ram.clear_pause_generator()

# raise Axi5TimeoutError if a response is not received in time
master = Axi5Master(bus, dut.clk, dut.rst, timeout=500, timeout_unit="ns")
try:
    await master.read(0x100, 4)
except Axi5TimeoutError:
    ...
# pipelined: use wait_for() to honour the same timeout on an init_* Event
await master.wait_for(master.init_read(0x200, 4))
```

### Address decode (slave region)

By default the RAM is a flat buffer: any address is taken modulo `size`, so
out-of-range accesses *wrap* and always return `OKAY`.  Pass `decode_error=True`
to make the slave model a single mapped window `[base, base+size)` instead — any
access (or burst) that falls outside the window completes with `DECERR` and has
no memory effect.  Both `base` and `size` are configurable.

```python
# slave responds only to [0x0, 0x1000); everything else is a decode error
ram = Axi5Ram(bus, dut.clk, dut.rst, size=0x1000, base=0x0, decode_error=True)

(await master.write(0x40,   b"\xde\xad")).resp   # AxiResp.OKAY   (in region)
(await master.write(0x4000, b"\x01")).resp       # AxiResp.DECERR (out of region)
(await master.read(0xFFC, 16)).resp              # AxiResp.DECERR (burst crosses top)
```

Leaving `decode_error` unset preserves the original flat-wrap behaviour
(`base` is ignored), so existing testbenches are unaffected.

### Debug tracing

Both models can emit a detailed `logging.debug` trace of every transaction
(request issue, AW/AR sends, B/R responses, and atomic read-modify-write
old/new/read values).  Tracing is gated so normal runs are unaffected, and can
be enabled two ways:

```python
# 1. per-instance constructor argument (True/False forces it; None follows env)
master = Axi5Master(bus, dut.clk, dut.rst, debug=True)
ram    = Axi5Ram(bus, dut.clk, dut.rst, debug=True)
```

```sh
# 2. environment variable (1 / true / yes / on); add COCOTB_LOG_LEVEL=DEBUG so
#    the lines pass any global log filter
COCOTBEXT_AXI5_DEBUG=1 COCOTB_LOG_LEVEL=DEBUG SIM=verilator python3 test_axi5_ram.py
```

When enabled, the model raises its own logger to `DEBUG`, so traces appear
regardless of the global cocotb log level.  Example output:

```
init_write  addr=0x100 len=32 awid=0 size=3 atop=0x00
  AW->      addr=0x100 awlen=3 awsize=3 awid=0
->AW       addr=0x100 awlen=3 awsize=3 awid=0 atop=0x00
  <-B       bid=0 resp=OKAY remaining=0
init_atomic atop=0x82 addr=0x200 len=8 awid=1 size=3 returns_read=True
  atomic    atop=0x82 addr=0x200 elem=8 old=64000000... new=69000000... read=64000000...
  <-R       rid=1 resp=OKAY rlast=1 remaining=0
```

## Testing

The simulator-independent core is tested with a plain interpreter:

```sh
cd cocotbext-axi5
python3 run_tests.py        # 22 pure tests (11 atomic, 6 tag, 5 poison)
```

The end-to-end cocotb tests (master <-> RAM over `axi5_passthrough.sv`) need a
simulator and `cocotbext-axi` installed:

```sh
cd cocotbext-axi5/tests
SIM=verilator python3 test_axi5_ram.py
```

### Geometry configurations

`test_runner.py` builds and runs the full suite three times across different bus
geometries (Questa shown; the suite must pass on all three):

| Build | `DATA_WIDTH` | `ID_WIDTH` | `ADDR_WIDTH` |
|---|---|---|---|
| `sim_build_0` | 64  | 8 | 32 |
| `sim_build_1` | 128 | 8 | 32 |
| `sim_build_2` | 32  | 4 | 32 |

```sh
cd cocotbext-axi5/tests
python3 test_runner.py -s questa      # runs all three configs -> TESTS=10 each
```

### What is covered (10 cocotb tests × 3 geometries)

| Test | Verifies |
|---|---|
| `test_write_read` | basic INCR write then read-back integrity |
| `test_atomic_add` | `AtomicLoad ADD` returns original value, memory updated |
| `test_atomic_swap` | `AtomicSwap` returns original, memory replaced |
| `test_atomic_compare` | `AtomicCompare` swaps on match, returns original |
| `test_pipelined_out_of_order` | many in-flight IDs, responses completed out of order |
| `test_bubbles_and_delays` | pause generators on **both** master and RAM (VALID/READY gaps) |
| `test_response_timeout` | blocked response raises `Axi5TimeoutError` |
| `test_decode_error` | single-region decode: in-region OKAY, out-of-region / boundary-crossing DECERR |
| `test_poison_roundtrip` | `WPOISON` written, `RPOISON` mirrored on read-back |
| `test_mte_tags` | MTE tag `UPDATE` then `MATCH` → `BTAGMATCH` OK / FAIL |


## Status / limitations

* Master is pipelined with per-ID out-of-order response routing; responses for
  the same ID complete in issue order (as required by AXI).
* Bubbles/backpressure via per-channel pause generators on **both** the master
  and the RAM; optional response timeout raises `Axi5TimeoutError`.
* The master issues INCR bursts; the RAM honours INCR, FIXED (held address) and
  WRAP (address wraps within the aligned `size*len` window) on both the read and
  write data paths.
* Optional single-region address decode (`base`/`size`, `decode_error=True`)
  returns `DECERR` for out-of-region accesses; default is flat-wrap, OKAY-always.
* The master surfaces response sidebands: `Axi5WriteResp.tagmatch` (BTAGMATCH),
  `Axi5ReadResp.poison` (RPOISON, OR-ed across beats) and `Axi5ReadResp.tagmatch`
  (RTAGMATCH). MTE allocation tags and data poison are verified end-to-end.
* Untranslated-transaction (`*MMUVALID`) and `*NSAID` are carried as sideband but
  not yet modelled functionally.

## License

MIT.
