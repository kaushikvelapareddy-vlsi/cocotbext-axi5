"""Unit tests for the AXI5 MTE allocation-tag store (pure Python)."""

from cocotbext.axi5 import TagStore, AxiTagOp, AxiTagMatch


def test_update_and_fetch():
    ts = TagStore()
    ts.apply(AxiTagOp.UPDATE, 0x40, 16, [0xA])
    assert ts.get_tag(0x40) == 0xA
    assert ts.fetch(0x40, 16) == [0xA]


def test_update_multiple_granules():
    ts = TagStore()
    ts.apply(AxiTagOp.UPDATE, 0x00, 48, [0x1, 0x2, 0x3])
    assert ts.fetch(0x00, 48) == [0x1, 0x2, 0x3]


def test_match_ok():
    ts = TagStore()
    ts.apply(AxiTagOp.UPDATE, 0x80, 16, [0x7])
    assert ts.apply(AxiTagOp.MATCH, 0x80, 16, [0x7]) == AxiTagMatch.OK


def test_match_fail():
    ts = TagStore()
    ts.apply(AxiTagOp.UPDATE, 0x80, 16, [0x7])
    assert ts.apply(AxiTagOp.MATCH, 0x80, 16, [0x3]) == AxiTagMatch.FAIL


def test_match_against_default_zero():
    ts = TagStore()
    assert ts.apply(AxiTagOp.MATCH, 0x100, 16, [0x0]) == AxiTagMatch.OK
    assert ts.apply(AxiTagOp.MATCH, 0x100, 16, [0x5]) == AxiTagMatch.FAIL


def test_tag_masked_to_4_bits():
    ts = TagStore()
    ts.set_tag(0x10, 0xFF)
    assert ts.get_tag(0x10) == 0xF


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tag tests passed")


if __name__ == "__main__":
    _run_all()
