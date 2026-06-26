"""
AXI5 data-poison tracking - simulator independent model.

A poison bit guards each aligned 8-byte (64-bit) chunk of memory.  The map is
sparse: only poisoned chunks are stored.  Helpers convert between byte ranges
and per-beat WPOISON / RPOISON bit vectors.
"""

from .constants import POISON_CHUNK_BYTES


class PoisonMap:
    """Sparse per-8-byte poison tracking keyed by chunk index."""

    def __init__(self, chunk_bytes=POISON_CHUNK_BYTES):
        self.chunk_bytes = chunk_bytes
        self._poisoned = set()

    def _chunk(self, address):
        return address // self.chunk_bytes

    def is_poisoned(self, address):
        """True if the 8-byte chunk covering ``address`` is poisoned."""
        return self._chunk(address) in self._poisoned

    def set_range(self, address, length, poison_bits):
        """Mark/clear poison for ``length`` bytes starting at ``address``.

        ``poison_bits`` is an integer bit-vector, one bit per chunk, LSB first.
        """
        n_chunks = max(1, (length + self.chunk_bytes - 1) // self.chunk_bytes)
        base = self._chunk(address)
        for i in range(n_chunks):
            chunk = base + i
            if (poison_bits >> i) & 1:
                self._poisoned.add(chunk)
            else:
                self._poisoned.discard(chunk)

    def get_range(self, address, length):
        """Return a poison bit-vector (one bit per chunk, LSB first)."""
        n_chunks = max(1, (length + self.chunk_bytes - 1) // self.chunk_bytes)
        base = self._chunk(address)
        bits = 0
        for i in range(n_chunks):
            if (base + i) in self._poisoned:
                bits |= 1 << i
        return bits

    def beat_poison(self, address, byte_lanes):
        """Return the WPOISON/RPOISON vector for one data beat at ``address``."""
        return self.get_range(address, byte_lanes)
