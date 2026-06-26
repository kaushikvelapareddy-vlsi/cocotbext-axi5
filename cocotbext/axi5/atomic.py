"""
AXI5 atomic-transaction semantics (simulator independent).

The :func:`atomic_alu` and :func:`resolve_atomic` helpers implement the
read-modify-write behaviour defined for AXI5 atomic transactions.  They operate
on ``bytes`` so the same code can be used by the slave/RAM model and by stand
alone unit tests without a simulator.
"""

from .constants import (
    AxiAtomicTxn,
    AxiAtomicOp,
    AWATOP_ATOMIC_SWAP,
    AWATOP_ATOMIC_COMPARE,
    decode_atop,
)


def atomic_alu(op, mem, operand, big_endian=False):
    """Apply a single AtomicStore/AtomicLoad ALU operation.

    Args:
        op: :class:`AxiAtomicOp` operation selector.
        mem: current memory contents for one element (``bytes``).
        operand: write-data operand for the same element (``bytes``).
        big_endian: operand endianness (AWATOP[3]).

    Returns:
        ``bytes`` with the new memory contents (same length as ``mem``).
    """
    op = AxiAtomicOp(op)
    n = len(mem)
    if len(operand) != n:
        raise ValueError("mem and operand must be the same length")

    order = "big" if big_endian else "little"
    mask = (1 << (8 * n)) - 1

    if op in (AxiAtomicOp.SMAX, AxiAtomicOp.SMIN):
        a = int.from_bytes(mem, order, signed=True)
        b = int.from_bytes(operand, order, signed=True)
        chosen = max(a, b) if op == AxiAtomicOp.SMAX else min(a, b)
        result = chosen & mask
    else:
        a = int.from_bytes(mem, order)
        b = int.from_bytes(operand, order)
        if op == AxiAtomicOp.ADD:
            result = (a + b) & mask
        elif op == AxiAtomicOp.CLR:
            result = a & (~b & mask)
        elif op == AxiAtomicOp.EOR:
            result = a ^ b
        elif op == AxiAtomicOp.SET:
            result = a | b
        elif op == AxiAtomicOp.UMAX:
            result = max(a, b)
        elif op == AxiAtomicOp.UMIN:
            result = min(a, b)
        else:  # pragma: no cover - exhaustive above
            raise ValueError(f"unsupported atomic op {op!r}")

    return result.to_bytes(n, order)


def resolve_atomic(atop, mem_old, wdata):
    """Resolve an atomic transaction against memory.

    Args:
        atop: 6-bit AWATOP value.
        mem_old: current memory contents (``bytes``).  For AtomicStore/Load/Swap
            its length is the element size; for AtomicCompare it is the element
            size (half of ``wdata``).
        wdata: write data (``bytes``).  AtomicCompare expects ``compare || swap``
            (twice the element size); all other operations expect one element.

    Returns:
        Tuple ``(mem_new, read_data)`` where ``read_data`` is the bytes returned
        on the R channel, or ``None`` for AtomicStore (which is B-response only).
    """
    atop = int(atop)

    if atop == AWATOP_ATOMIC_SWAP:
        mem_new = bytes(wdata[: len(mem_old)])
        return mem_new, bytes(mem_old)

    if atop == AWATOP_ATOMIC_COMPARE:
        n = len(mem_old)
        compare = bytes(wdata[:n])
        swap = bytes(wdata[n : 2 * n])
        mem_new = swap if bytes(mem_old) == compare else bytes(mem_old)
        return mem_new, bytes(mem_old)

    txn, big_endian, op = decode_atop(atop)

    if txn == AxiAtomicTxn.STORE:
        return atomic_alu(op, mem_old, wdata, big_endian), None

    if txn == AxiAtomicTxn.LOAD:
        return atomic_alu(op, mem_old, wdata, big_endian), bytes(mem_old)

    raise ValueError(f"AWATOP 0x{atop:02x} is not an atomic transaction")
