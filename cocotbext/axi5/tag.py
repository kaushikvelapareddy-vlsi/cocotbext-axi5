"""
AXI5 Memory Tagging Extension (MTE) allocation-tag store - simulator
independent model used by the slave/RAM and by unit tests.

Each 16-byte granule of memory has an associated 4-bit allocation tag.  The
store implements the AWTAGOP / ARTAGOP operations: TRANSFER, UPDATE and MATCH.
"""

from .constants import (
    AxiTagOp,
    AxiTagMatch,
    MTE_TAG_GRANULE_BYTES,
    MTE_TAG_BITS,
)

_TAG_MASK = (1 << MTE_TAG_BITS) - 1


class TagStore:
    """Sparse allocation-tag store keyed by granule index."""

    def __init__(self, granule_bytes=MTE_TAG_GRANULE_BYTES):
        self.granule_bytes = granule_bytes
        self._tags = {}

    def _granule(self, address):
        return address // self.granule_bytes

    def get_tag(self, address):
        """Return the stored 4-bit tag for the granule covering ``address``."""
        return self._tags.get(self._granule(address), 0) & _TAG_MASK

    def set_tag(self, address, tag):
        """Unconditionally store ``tag`` for the granule covering ``address``."""
        self._tags[self._granule(address)] = int(tag) & _TAG_MASK

    def apply(self, tag_op, address, length, tags):
        """Apply an MTE tag operation spanning ``length`` bytes from ``address``.

        Args:
            tag_op: :class:`AxiTagOp`.
            address: byte address (granule aligned).
            length: number of bytes covered by the access.
            tags: iterable of per-granule 4-bit tags supplied with the access.

        Returns:
            :class:`AxiTagMatch` for MATCH operations, otherwise ``None``.
        """
        tag_op = AxiTagOp(tag_op)
        tags = [int(t) & _TAG_MASK for t in tags]

        n_granules = max(1, (length + self.granule_bytes - 1) // self.granule_bytes)
        base = self._granule(address)

        if tag_op == AxiTagOp.INVALID:
            return None

        if tag_op == AxiTagOp.TRANSFER:
            return None

        if tag_op == AxiTagOp.UPDATE:
            for i in range(n_granules):
                tag = tags[i] if i < len(tags) else 0
                self._tags[base + i] = tag
            return None

        if tag_op == AxiTagOp.MATCH:
            for i in range(n_granules):
                supplied = tags[i] if i < len(tags) else 0
                stored = self._tags.get(base + i, 0) & _TAG_MASK
                if supplied != stored:
                    return AxiTagMatch.FAIL
            return AxiTagMatch.OK

        return None  # pragma: no cover

    def fetch(self, address, length):
        """Return the list of stored per-granule tags covering the access."""
        n_granules = max(1, (length + self.granule_bytes - 1) // self.granule_bytes)
        base = self._granule(address)
        return [self._tags.get(base + i, 0) & _TAG_MASK for i in range(n_granules)]
