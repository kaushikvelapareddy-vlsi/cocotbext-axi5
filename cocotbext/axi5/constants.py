"""
AXI5 constants and signal-encoding helpers.

This module is intentionally free of any cocotb / simulator dependency so that
the AXI5 encoding logic can be unit-tested with a plain Python interpreter.

References:
    * AMBA AXI and ACE Protocol Specification, AXI5 (ARM IHI 0022H)
"""

import enum

# Re-export the AXI4 enums from cocotbext-axi when available so downstream code
# can import everything AXI-related from one place.  Import is optional to keep
# the pure-Python core usable without cocotbext-axi installed.
try:  # pragma: no cover - thin re-export shim
    from cocotbext.axi.constants import (
        AxiBurstType,
        AxiBurstSize,
        AxiLockType,
        AxiCacheBit,
        AxiProt,
        AxiResp,
    )
except Exception:  # pragma: no cover
    class AxiBurstType(enum.IntEnum):
        FIXED = 0b00
        INCR = 0b01
        WRAP = 0b10

    class AxiResp(enum.IntEnum):
        OKAY = 0b00
        EXOKAY = 0b01
        SLVERR = 0b10
        DECERR = 0b11


# ---------------------------------------------------------------------------
# Atomic transactions (AWATOP)
# ---------------------------------------------------------------------------

class AxiAtomicTxn(enum.IntEnum):
    """AWATOP[5:4] - atomic transaction class."""
    NON_ATOMIC = 0b00
    STORE = 0b01
    LOAD = 0b10
    SWAP_COMPARE = 0b11


class AxiAtomicOp(enum.IntEnum):
    """AWATOP[2:0] - arithmetic/logical operation for AtomicStore / AtomicLoad."""
    ADD = 0b000
    CLR = 0b001
    EOR = 0b010
    SET = 0b011
    SMAX = 0b100
    SMIN = 0b101
    UMAX = 0b110
    UMIN = 0b111


# AWATOP[3] - operand endianness for the arithmetic operations
ATOP_ENDIAN_LITTLE = 0
ATOP_ENDIAN_BIG = 1

# Fully-encoded values for the swap/compare class
AWATOP_NON_ATOMIC = 0b000000
AWATOP_ATOMIC_SWAP = 0b110000     # 0x30
AWATOP_ATOMIC_COMPARE = 0b110001  # 0x31

AWATOP_WIDTH = 6


def atomic_store(op, big_endian=False):
    """Encode an AtomicStore AWATOP value."""
    return (int(AxiAtomicTxn.STORE) << 4) | (int(bool(big_endian)) << 3) | int(op)


def atomic_load(op, big_endian=False):
    """Encode an AtomicLoad AWATOP value."""
    return (int(AxiAtomicTxn.LOAD) << 4) | (int(bool(big_endian)) << 3) | int(op)


def decode_atop(atop):
    """Decode an AWATOP value into ``(txn, big_endian, op)``.

    ``op`` is only meaningful for the STORE/LOAD classes.
    """
    atop = int(atop)
    txn = AxiAtomicTxn((atop >> 4) & 0b11)
    big_endian = bool((atop >> 3) & 0b1)
    op = AxiAtomicOp(atop & 0b111)
    return txn, big_endian, op


def is_atomic(atop):
    """True if the AWATOP value describes any atomic transaction."""
    return int(atop) != AWATOP_NON_ATOMIC


def atomic_returns_data(atop):
    """True if the atomic transaction returns read data on the R channel.

    AtomicLoad, AtomicSwap and AtomicCompare return the original memory
    contents; AtomicStore does not.
    """
    atop = int(atop)
    if atop in (AWATOP_ATOMIC_SWAP, AWATOP_ATOMIC_COMPARE):
        return True
    return (atop >> 4) & 0b11 == int(AxiAtomicTxn.LOAD)


# ---------------------------------------------------------------------------
# Memory Tagging Extension (MTE) - AWTAGOP / ARTAGOP
# ---------------------------------------------------------------------------

class AxiTagOp(enum.IntEnum):
    """AWTAGOP / ARTAGOP - allocation-tag operation."""
    INVALID = 0b00   # no tag transfer
    TRANSFER = 0b01  # tags transferred, no match check
    UPDATE = 0b10    # write: update stored tags
    MATCH = 0b11     # write/read: check tags against stored allocation tags


class AxiTagMatch(enum.IntEnum):
    """BTAGMATCH / RTAGMATCH - result of an MTE match operation."""
    OK = 0b00     # all granule tags matched
    FAIL = 0b01   # at least one granule tag mismatched


# An allocation tag covers a 16-byte granule and is 4 bits wide.
MTE_TAG_GRANULE_BYTES = 16
MTE_TAG_BITS = 4


# ---------------------------------------------------------------------------
# Poison - WPOISON / RPOISON
# ---------------------------------------------------------------------------

# One poison bit guards each 64-bit (8-byte) chunk of the data bus.
POISON_CHUNK_BYTES = 8


# ---------------------------------------------------------------------------
# Helpers for parameterizing optional-signal widths from the data width
# ---------------------------------------------------------------------------

def poison_width(data_width):
    """Width of the WPOISON / RPOISON signal for a given data bus width."""
    return max(1, (data_width // 8) // POISON_CHUNK_BYTES)


def tag_width(data_width):
    """Width of the WTAG / RTAG signal for a given data bus width."""
    byte_lanes = data_width // 8
    granules = max(1, byte_lanes // MTE_TAG_GRANULE_BYTES)
    return granules * MTE_TAG_BITS
