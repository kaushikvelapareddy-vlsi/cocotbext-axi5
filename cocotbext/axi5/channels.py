"""
AXI5 channel and bus definitions.

These extend the AXI4 channels from cocotbext-axi with the optional AXI5
sideband signals (atomics, poison, MTE tags, wakeup, trace, loopback,
unique-ID).  The bus object mirrors :class:`cocotbext.axi.AxiBus` so the
AXI5 master/slave models can reuse the upstream channel source/sink drivers.

Variable-width signals (``*user``, ``*loop``, ``wpoison``/``rpoison``,
``wtag``/``rtag``/``btag``) take their width from the connected DUT signal.
"""

from cocotbext.axi.stream import define_stream

from .constants import AWATOP_WIDTH


# Write address channel ------------------------------------------------------
AxiAW5Bus, AxiAW5Transaction, AxiAW5Source, AxiAW5Sink, AxiAW5Monitor = define_stream(
    "AxiAW5",
    signals=["awid", "awaddr", "awlen", "awsize", "awburst", "awvalid", "awready"],
    # NOTE: ``valid_signal``/``ready_signal`` must be given explicitly.  The
    # auto-detector in define_stream picks the *last* signal ending in
    # "valid"/"ready", which would wrongly select the optional ``awmmuvalid``
    # sideband as the handshake-valid instead of ``awvalid``.
    valid_signal="awvalid",
    ready_signal="awready",
    optional_signals=[
        "awlock", "awcache", "awprot", "awqos", "awregion", "awuser",
        # AXI5 sideband
        "awatop", "awakeup", "awtrace", "awloop", "awidunq",
        "awnsaid", "awtagop", "awmmuvalid",
    ],
    signal_widths={
        "awlen": 8, "awsize": 3, "awburst": 2, "awlock": 1,
        "awcache": 4, "awprot": 3, "awqos": 4, "awregion": 4,
        "awatop": AWATOP_WIDTH, "awakeup": 1, "awtrace": 1, "awidunq": 1,
        "awnsaid": 4, "awtagop": 2, "awmmuvalid": 1,
    },
)

# Write data channel ---------------------------------------------------------
AxiW5Bus, AxiW5Transaction, AxiW5Source, AxiW5Sink, AxiW5Monitor = define_stream(
    "AxiW5",
    signals=["wdata", "wlast", "wvalid", "wready"],
    valid_signal="wvalid",
    ready_signal="wready",
    optional_signals=["wstrb", "wuser", "wpoison", "wtag", "wtagupdate", "wtrace"],
    signal_widths={"wlast": 1, "wtrace": 1},
)

# Write response channel -----------------------------------------------------
AxiB5Bus, AxiB5Transaction, AxiB5Source, AxiB5Sink, AxiB5Monitor = define_stream(
    "AxiB5",
    signals=["bid", "bvalid", "bready"],
    valid_signal="bvalid",
    ready_signal="bready",
    optional_signals=["bresp", "buser", "btag", "btagmatch", "bloop", "btrace"],
    signal_widths={"bresp": 2, "btagmatch": 1, "btrace": 1},
)

# Read address channel -------------------------------------------------------
AxiAR5Bus, AxiAR5Transaction, AxiAR5Source, AxiAR5Sink, AxiAR5Monitor = define_stream(
    "AxiAR5",
    signals=["arid", "araddr", "arlen", "arsize", "arburst", "arvalid", "arready"],
    # See AxiAW5 note: avoid auto-detecting the optional ``armmuvalid`` sideband
    # as the handshake-valid instead of ``arvalid``.
    valid_signal="arvalid",
    ready_signal="arready",
    optional_signals=[
        "arlock", "arcache", "arprot", "arqos", "arregion", "aruser",
        # AXI5 sideband
        "arakeup", "arwakeup", "artrace", "arloop", "aridunq",
        "arnsaid", "artagop", "armmuvalid",
    ],
    signal_widths={
        "arlen": 8, "arsize": 3, "arburst": 2, "arlock": 1,
        "arcache": 4, "arprot": 3, "arqos": 4, "arregion": 4,
        "arwakeup": 1, "artrace": 1, "aridunq": 1,
        "arnsaid": 4, "artagop": 2, "armmuvalid": 1,
    },
)

# Read data channel ----------------------------------------------------------
AxiR5Bus, AxiR5Transaction, AxiR5Source, AxiR5Sink, AxiR5Monitor = define_stream(
    "AxiR5",
    signals=["rid", "rdata", "rlast", "rvalid", "rready"],
    valid_signal="rvalid",
    ready_signal="rready",
    optional_signals=["rresp", "ruser", "rpoison", "rtag", "rtagmatch", "rloop", "rtrace"],
    signal_widths={"rresp": 2, "rlast": 1, "rtagmatch": 1, "rtrace": 1},
)


class Axi5WriteBus:
    def __init__(self, aw=None, w=None, b=None):
        self.aw = aw
        self.w = w
        self.b = b

    @classmethod
    def from_entity(cls, entity, **kwargs):
        return cls(
            AxiAW5Bus.from_entity(entity, **kwargs),
            AxiW5Bus.from_entity(entity, **kwargs),
            AxiB5Bus.from_entity(entity, **kwargs),
        )

    @classmethod
    def from_prefix(cls, entity, prefix, **kwargs):
        return cls(
            AxiAW5Bus.from_prefix(entity, prefix, **kwargs),
            AxiW5Bus.from_prefix(entity, prefix, **kwargs),
            AxiB5Bus.from_prefix(entity, prefix, **kwargs),
        )

    @classmethod
    def from_channels(cls, aw, w, b):
        return cls(aw, w, b)


class Axi5ReadBus:
    def __init__(self, ar=None, r=None):
        self.ar = ar
        self.r = r

    @classmethod
    def from_entity(cls, entity, **kwargs):
        return cls(
            AxiAR5Bus.from_entity(entity, **kwargs),
            AxiR5Bus.from_entity(entity, **kwargs),
        )

    @classmethod
    def from_prefix(cls, entity, prefix, **kwargs):
        return cls(
            AxiAR5Bus.from_prefix(entity, prefix, **kwargs),
            AxiR5Bus.from_prefix(entity, prefix, **kwargs),
        )

    @classmethod
    def from_channels(cls, ar, r):
        return cls(ar, r)


class Axi5Bus:
    """AXI5 bus: ``write`` (aw/w/b) and ``read`` (ar/r) sub-buses."""

    def __init__(self, write=None, read=None):
        self.write = write
        self.read = read

    @classmethod
    def from_entity(cls, entity, **kwargs):
        return cls(
            Axi5WriteBus.from_entity(entity, **kwargs),
            Axi5ReadBus.from_entity(entity, **kwargs),
        )

    @classmethod
    def from_prefix(cls, entity, prefix, **kwargs):
        return cls(
            Axi5WriteBus.from_prefix(entity, prefix, **kwargs),
            Axi5ReadBus.from_prefix(entity, prefix, **kwargs),
        )

    @classmethod
    def from_channels(cls, aw, w, b, ar, r):
        return cls(
            Axi5WriteBus.from_channels(aw, w, b),
            Axi5ReadBus.from_channels(ar, r),
        )
