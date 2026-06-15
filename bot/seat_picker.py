from typing import List, Dict


def pick_seats(
    available: List[Dict],
    count: int,
    strategy: Dict,
    total_cols: int,
) -> List[Dict]:
    prefer_rows = strategy.get("prefer_rows", [])
    avoid_rows = set(strategy.get("avoid_rows", []))
    prefer_center = strategy.get("prefer_center", True)

    filtered = [s for s in available if s["row"] not in avoid_rows]
    by_row: Dict[int, List[Dict]] = {}
    for seat in filtered:
        by_row.setdefault(seat["row"], []).append(seat)

    all_rows = sorted(by_row.keys())

    if prefer_center and all_rows:
        mid_row = (all_rows[0] + all_rows[-1]) / 2.0
        extra_rows = sorted(
            (r for r in by_row if r not in prefer_rows),
            key=lambda r: abs(r - mid_row),
        )
    else:
        extra_rows = sorted(r for r in by_row if r not in prefer_rows)

    search_order = [r for r in prefer_rows if r in by_row] + extra_rows
    center_col = total_cols / 2.0

    for desired_count in range(count, 0, -1):
        for row in search_order:
            row_seats = sorted(by_row[row], key=lambda s: s["col"])
            cols = [s["col"] for s in row_seats]
            run = _best_contiguous_run(cols, desired_count, center_col)
            if run is not None:
                start, end = run
                return [s for s in row_seats if start <= s["col"] <= end]

    return []


def _best_contiguous_run(cols: List[int], count: int, center_col: float):
    best = None
    best_dist = float("inf")
    for i in range(len(cols) - count + 1):
        run = cols[i : i + count]
        if run[-1] - run[0] != count - 1:
            continue
        mid = (run[0] + run[-1]) / 2.0
        dist = abs(mid - center_col)
        if dist < best_dist:
            best_dist = dist
            best = (run[0], run[-1])
    return best
