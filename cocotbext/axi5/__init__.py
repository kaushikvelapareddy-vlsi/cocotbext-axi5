"""
cocotbext-axi5 - AXI5 verification IP for cocotb.

Extends cocotbext-axi (AXI4) with AXI5 features: atomic transactions, data
poison, MTE allocation tags, wakeup, trace, loopback and unique-ID sidebands.
Provides an AXI5 master and a memory-backed AXI5 slave (RAM).
"""

from .version import __version__

from .constants import (
    AxiBurstType, AxiResp,
    AxiAtomicTxn, AxiAtomicOp, AxiTagOp, AxiTagMatch,
    AWATOP_NON_ATOMIC, AWATOP_ATOMIC_SWAP, AWATOP_ATOMIC_COMPARE, AWATOP_WIDTH,
    ATOP_ENDIAN_LITTLE, ATOP_ENDIAN_BIG,
    atomic_store, atomic_load, decode_atop, is_atomic, atomic_returns_data,
    poison_width, tag_width,
)

from .atomic import atomic_alu, resolve_atomic
from .tag import TagStore
from .poison import PoisonMap

# cocotb-dependent layers (channels + models) are imported lazily so the
# pure-Python core can be used and unit tested without cocotb / cocotbext-axi /
# a simulator present.
try:  # pragma: no cover
    from .channels import (
        AxiAW5Bus, AxiW5Bus, AxiB5Bus, AxiAR5Bus, AxiR5Bus,
        Axi5WriteBus, Axi5ReadBus, Axi5Bus,
    )
    from .axi5_master import (
        Axi5Master, Axi5WriteResp, Axi5ReadResp, Axi5AtomicResp,
        Axi5TimeoutError,
    )
    from .axi5_ram import Axi5Ram
except Exception:  # pragma: no cover
    pass
