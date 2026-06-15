from bot.seat_picker import pick_seats


def make_seats(row, cols):
    return [{"row": row, "col": c, "id": f"r{row}c{c}"} for c in cols]


# ---------------------------------------------------------------------------
# Center column selection
# ---------------------------------------------------------------------------

def test_picks_center_contiguous_in_preferred_row():
    seats = make_seats(7, list(range(1, 11)))
    result = pick_seats(seats, count=4, strategy={"prefer_rows": [7], "avoid_rows": [], "prefer_center": True}, total_cols=10)
    cols = [s["col"] for s in result]
    assert len(result) == 4
    assert cols == sorted(cols)
    mid = (cols[0] + cols[-1]) / 2
    assert 4 <= mid <= 7, f"Expected center pick, got cols {cols}"


def test_picks_closest_to_center_among_multiple_runs():
    # cols 1-4 and 7-10: center run 7-10 is closer to midpoint col 14 (total_cols=20)
    seats = make_seats(1, [1, 2, 3, 4, 7, 8, 9, 10])
    result = pick_seats(seats, count=4, strategy={"prefer_rows": [], "avoid_rows": [], "prefer_center": True}, total_cols=20)
    cols = [s["col"] for s in result]
    assert cols == [7, 8, 9, 10], f"Should pick run closer to center, got {cols}"


# ---------------------------------------------------------------------------
# Middle row preference (prefer_center=True sorts rows by proximity to mid-row)
# ---------------------------------------------------------------------------

def test_prefer_center_picks_middle_row_first():
    # Rows 1-8 available; without prefer_center it would pick row 1 (alphabetical/sorted asc)
    rows = list(range(1, 9))
    seats = []
    for r in rows:
        seats += make_seats(r, [10, 11, 12, 13])
    result = pick_seats(seats, count=4, strategy={"prefer_rows": [], "avoid_rows": [], "prefer_center": True}, total_cols=28)
    picked_row = result[0]["row"]
    # Mid row = (1+8)/2 = 4.5 → rows 4 or 5 nearest
    assert picked_row in (4, 5), f"Expected middle row (4 or 5), got row {picked_row}"


def test_prefer_center_false_picks_first_row():
    rows = list(range(1, 9))
    seats = []
    for r in rows:
        seats += make_seats(r, [10, 11, 12, 13])
    result = pick_seats(seats, count=4, strategy={"prefer_rows": [], "avoid_rows": [], "prefer_center": False}, total_cols=28)
    picked_row = result[0]["row"]
    assert picked_row == 1, f"Expected row 1 when prefer_center=False, got {picked_row}"


# ---------------------------------------------------------------------------
# prefer_rows overrides center-row sort
# ---------------------------------------------------------------------------

def test_prefer_rows_tried_before_center_rows():
    seats = make_seats(3, [10, 11, 12, 13]) + make_seats(5, [10, 11, 12, 13])
    result = pick_seats(seats, count=4, strategy={"prefer_rows": [3], "avoid_rows": [], "prefer_center": True}, total_cols=20)
    assert all(s["row"] == 3 for s in result), "prefer_rows=[3] should be picked first"


# ---------------------------------------------------------------------------
# avoid_rows
# ---------------------------------------------------------------------------

def test_skips_avoid_rows():
    seats = make_seats(1, [1, 2, 3, 4]) + make_seats(5, [1, 2, 3, 4])
    result = pick_seats(seats, count=4, strategy={"prefer_rows": [1, 5], "avoid_rows": [1], "prefer_center": True}, total_cols=4)
    assert all(s["row"] == 5 for s in result)


# ---------------------------------------------------------------------------
# Fallback to fewer seats
# ---------------------------------------------------------------------------

def test_falls_back_to_fewer_seats_than_requested():
    seats = make_seats(7, [1, 2])
    result = pick_seats(seats, count=4, strategy={"prefer_rows": [7], "avoid_rows": [], "prefer_center": True}, total_cols=10)
    assert len(result) == 2


def test_falls_back_to_one_seat():
    seats = make_seats(3, [5])
    result = pick_seats(seats, count=4, strategy={"prefer_rows": [], "avoid_rows": [], "prefer_center": True}, total_cols=10)
    assert len(result) == 1
    assert result[0]["col"] == 5


def test_returns_empty_when_no_seats():
    result = pick_seats([], count=4, strategy={"prefer_rows": [7], "avoid_rows": [], "prefer_center": True}, total_cols=10)
    assert result == []


# ---------------------------------------------------------------------------
# Contiguity
# ---------------------------------------------------------------------------

def test_does_not_pick_non_contiguous_seats():
    # cols 1, 3, 5 — no run of 2 contiguous; falls back to 1
    seats = make_seats(1, [1, 3, 5])
    result = pick_seats(seats, count=2, strategy={"prefer_rows": [], "avoid_rows": [], "prefer_center": True}, total_cols=10)
    assert len(result) == 1


def test_picks_contiguous_run_not_first_available():
    # cols available: 1, 5, 6, 7 — best run of 3 is 5-7, not starting at 1
    seats = make_seats(1, [1, 5, 6, 7])
    result = pick_seats(seats, count=3, strategy={"prefer_rows": [], "avoid_rows": [], "prefer_center": True}, total_cols=10)
    cols = [s["col"] for s in result]
    assert cols == [5, 6, 7], f"Expected [5,6,7], got {cols}"


# ---------------------------------------------------------------------------
# Multi-row: tries next row when current row can't fill count
# ---------------------------------------------------------------------------

def test_falls_through_to_next_row_when_count_unmet():
    # row 1 has only 2 seats, row 2 has 4 contiguous
    seats = make_seats(1, [4, 5]) + make_seats(2, [3, 4, 5, 6])
    result = pick_seats(seats, count=4, strategy={"prefer_rows": [], "avoid_rows": [], "prefer_center": True}, total_cols=10)
    assert len(result) == 4
    assert all(s["row"] == 2 for s in result)
