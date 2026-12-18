from kitt.ui.range_model import RangeModel


def test_values_clamped_and_ordered():
    m = RangeModel(0, 100, 80, 20)
    assert (m.low, m.high) == (20, 80)
    assert m.set_values(-5, 150) == (0, 100)


def test_position_roundtrip():
    m = RangeModel(0, 100, 10, 90)
    assert m.to_pos(50, 10, 210) == 110
    assert m.to_value(110, 10, 210) == 50
    assert m.to_value(-40, 10, 210) == 0
    assert m.to_value(999, 10, 210) == 100


def test_pick_nearest_handle():
    m = RangeModel(0, 100, 20, 80)
    assert m.pick(30, 0, 100) == "low"
    assert m.pick(70, 0, 100) == "high"
    assert m.pick(5, 0, 100) == "low"


def test_handles_cannot_cross():
    m = RangeModel(0, 100, 20, 80)
    assert m.move("low", 95) == (80, 80)
    assert m.move("high", 10) == (80, 80)
    m.set_values(30, 60)
    assert m.step("high", 10) == (30, 70)
    assert m.step("low", -50) == (0, 70)


def test_same_spot_handles_split_by_side():
    m = RangeModel(0, 100, 50, 50)
    assert m.pick(40, 0, 100) == "low"
    assert m.pick(60, 0, 100) == "high"
