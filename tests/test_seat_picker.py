from bot.seat_picker import pick_seats

def make_row(row, cols):
    return [{"row": row, "col": c, "id": f"r{row}c{c}"} for c in cols]

def test_picks_center_contiguous_in_preferred_row():
    seats = make_row(7, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
    strategy = {"prefer_rows": [7], "avoid_rows": [], "prefer_center": True}
    result = pick_seats(seats, count=4, strategy=strategy, total_cols=10)
    cols = [s["col"] for s in result]
    assert len(result) == 4
    assert cols == sorted(cols)
    mid = (cols[0] + cols[-1]) / 2
    assert 4 <= mid <= 7

def test_skips_avoid_rows():
    seats = make_row(1, [1, 2, 3, 4]) + make_row(5, [1, 2, 3, 4])
    strategy = {"prefer_rows": [1, 5], "avoid_rows": [1], "prefer_center": True}
    result = pick_seats(seats, count=4, strategy=strategy, total_cols=4)
    assert all(s["row"] == 5 for s in result)

def test_falls_back_to_fewer_seats():
    seats = make_row(7, [1, 2])
    strategy = {"prefer_rows": [7], "avoid_rows": [], "prefer_center": True}
    result = pick_seats(seats, count=4, strategy=strategy, total_cols=10)
    assert len(result) == 2

def test_returns_empty_when_no_seats():
    strategy = {"prefer_rows": [7], "avoid_rows": [], "prefer_center": True}
    result = pick_seats([], count=4, strategy=strategy, total_cols=10)
    assert result == []
