"""Unit tests for the AXI5 atomic ALU and transaction resolver.

Pure Python - runs without cocotb or a simulator:

    python3 -m pytest tests/test_atomic.py
    # or, dependency-free:
    python3 tests/test_atomic.py
"""

from cocotbext.axi5 import (
    AxiAtomicOp, atomic_alu, resolve_atomic,
    atomic_store, atomic_load,
    AWATOP_ATOMIC_SWAP, AWATOP_ATOMIC_COMPARE,
    atomic_returns_data, is_atomic,
)


def le(value, n):
    return int(value & ((1 << (8 * n)) - 1)).to_bytes(n, "little")


def test_alu_add_wraps():
    assert atomic_alu(AxiAtomicOp.ADD, le(0xFFFFFFFF, 4), le(1, 4)) == le(0, 4)
    assert atomic_alu(AxiAtomicOp.ADD, le(10, 4), le(5, 4)) == le(15, 4)


def test_alu_logical():
    assert atomic_alu(AxiAtomicOp.SET, le(0xF0, 1), le(0x0F, 1)) == le(0xFF, 1)
    assert atomic_alu(AxiAtomicOp.CLR, le(0xFF, 1), le(0x0F, 1)) == le(0xF0, 1)
    assert atomic_alu(AxiAtomicOp.EOR, le(0xAA, 1), le(0xFF, 1)) == le(0x55, 1)


def test_alu_unsigned_minmax():
    assert atomic_alu(AxiAtomicOp.UMAX, le(5, 2), le(9, 2)) == le(9, 2)
    assert atomic_alu(AxiAtomicOp.UMIN, le(5, 2), le(9, 2)) == le(5, 2)
    # 0xFFFF is the unsigned max
    assert atomic_alu(AxiAtomicOp.UMAX, le(0xFFFF, 2), le(1, 2)) == le(0xFFFF, 2)


def test_alu_signed_minmax():
    # 0xFFFF == -1 signed, 0x0001 == 1 signed
    assert atomic_alu(AxiAtomicOp.SMAX, le(0xFFFF, 2), le(1, 2)) == le(1, 2)
    assert atomic_alu(AxiAtomicOp.SMIN, le(0xFFFF, 2), le(1, 2)) == le(0xFFFF, 2)


def test_alu_endianness():
    # big-endian operand interpretation of 0x0001 vs little
    big = atomic_alu(AxiAtomicOp.ADD, b"\x00\x01", b"\x00\x01", big_endian=True)
    assert big == b"\x00\x02"
    little = atomic_alu(AxiAtomicOp.ADD, b"\x00\x01", b"\x00\x01", big_endian=False)
    assert little == b"\x00\x02"


def test_resolve_store_no_read():
    mem_new, read = resolve_atomic(atomic_store(AxiAtomicOp.ADD), le(100, 4), le(1, 4))
    assert mem_new == le(101, 4)
    assert read is None


def test_resolve_load_returns_old():
    mem_new, read = resolve_atomic(atomic_load(AxiAtomicOp.ADD), le(100, 4), le(1, 4))
    assert mem_new == le(101, 4)
    assert read == le(100, 4)


def test_resolve_swap():
    mem_new, read = resolve_atomic(AWATOP_ATOMIC_SWAP, le(0xAA, 1), le(0xBB, 1))
    assert mem_new == le(0xBB, 1)
    assert read == le(0xAA, 1)


def test_resolve_compare_match():
    mem = le(0x1234, 2)
    wdata = le(0x1234, 2) + le(0xBEEF, 2)  # compare || swap
    mem_new, read = resolve_atomic(AWATOP_ATOMIC_COMPARE, mem, wdata)
    assert mem_new == le(0xBEEF, 2)
    assert read == mem


def test_resolve_compare_mismatch():
    mem = le(0x1234, 2)
    wdata = le(0x0000, 2) + le(0xBEEF, 2)
    mem_new, read = resolve_atomic(AWATOP_ATOMIC_COMPARE, mem, wdata)
    assert mem_new == mem
    assert read == mem


def test_returns_data_flags():
    assert atomic_returns_data(atomic_load(AxiAtomicOp.ADD))
    assert not atomic_returns_data(atomic_store(AxiAtomicOp.ADD))
    assert atomic_returns_data(AWATOP_ATOMIC_SWAP)
    assert atomic_returns_data(AWATOP_ATOMIC_COMPARE)
    assert is_atomic(atomic_store(AxiAtomicOp.ADD))
    assert not is_atomic(0)


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} atomic tests passed")


if __name__ == "__main__":
    _run_all()
