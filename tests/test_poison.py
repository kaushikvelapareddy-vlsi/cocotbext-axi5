"""Unit tests for AXI5 poison tracking and width helpers (pure Python)."""

from cocotbext.axi5 import PoisonMap, poison_width, tag_width


def test_set_and_query_single_chunk():
    pm = PoisonMap()
    pm.set_range(0x08, 8, 0b1)
    assert pm.is_poisoned(0x08)
    assert not pm.is_poisoned(0x00)


def test_set_clear_range():
    pm = PoisonMap()
    pm.set_range(0x00, 32, 0b1111)   # 4 chunks poisoned
    assert pm.get_range(0x00, 32) == 0b1111
    pm.set_range(0x00, 32, 0b0101)   # clear chunks 1 and 3
    assert pm.get_range(0x00, 32) == 0b0101


def test_beat_poison_vector():
    pm = PoisonMap()
    pm.set_range(0x00, 16, 0b10)     # second 8-byte chunk poisoned
    assert pm.beat_poison(0x00, 16) == 0b10


def test_poison_width_helper():
    assert poison_width(64) == 1      # 8 bytes -> 1 chunk
    assert poison_width(128) == 2
    assert poison_width(512) == 8


def test_tag_width_helper():
    # 16-byte data bus -> 1 granule -> 4 tag bits
    assert tag_width(128) == 4
    # 64-byte data bus -> 4 granules -> 16 tag bits
    assert tag_width(512) == 16


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} poison/width tests passed")


if __name__ == "__main__":
    _run_all()
