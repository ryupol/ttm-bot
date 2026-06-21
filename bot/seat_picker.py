from typing import List, Dict, Optional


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
    if not filtered:
        return []

    by_row: Dict[int, List[Dict]] = {}
    for seat in filtered:
        by_row.setdefault(seat["row"], []).append(seat)

    all_rows = sorted(by_row.keys())
    mid_row = (all_rows[0] + all_rows[-1]) / 2.0
    center_col = total_cols / 2.0

    if prefer_center:
        extra_rows = sorted(
            (r for r in by_row if r not in prefer_rows),
            key=lambda r: abs(r - mid_row),
        )
    else:
        extra_rows = sorted(r for r in by_row if r not in prefer_rows)

    search_order = [r for r in prefer_rows if r in by_row] + extra_rows

    target = min(count, len(filtered))

    # Phase 1: full adjacent block of `target`
    for row in search_order:
        run = _best_contiguous_run([s["col"] for s in sorted(by_row[row], key=lambda s: s["col"])], target, center_col)
        if run is not None:
            start, end = run
            return [s for s in sorted(by_row[row], key=lambda s: s["col"]) if start <= s["col"] <= end]

    # Phase 2: largest adjacent seed + fill individual seats to reach `target`
    seed: Optional[List[Dict]] = None
    for row in search_order:
        row_seats = sorted(by_row[row], key=lambda s: s["col"])
        cols = [s["col"] for s in row_seats]
        for desired_cnt in range(target - 1, 0, -1):
            run = _best_contiguous_run(cols, desired_cnt, center_col)
            if run is not None:
                start, end = run
                seed = [s for s in row_seats if start <= s["col"] <= end]
                break
        if seed:
            break

    if seed:
        picked_ids = {s["id"] for s in seed}
        seed_center_col = (seed[0]["col"] + seed[-1]["col"]) / 2.0
        seed_row = seed[0]["row"]
        pool = sorted(
            (s for s in filtered if s["id"] not in picked_ids),
            key=lambda s: (abs(s["row"] - seed_row) * 1000 + abs(s["col"] - seed_center_col)),
        )
        picks = list(seed)
        for s in pool:
            if len(picks) >= target:
                break
            picks.append(s)
        return picks

    # Phase 3: no adjacent run at all — pick individual seats closest to center
    return sorted(filtered, key=lambda s: abs(s["col"] - center_col))[:target]


def _best_contiguous_run(cols: List[int], count: int, center_col: float):
    best = None
    best_dist = float("inf")
    for i in range(len(cols) - count + 1):
        run = cols[i: i + count]
        if run[-1] - run[0] != count - 1:
            continue
        mid = (run[0] + run[-1]) / 2.0
        dist = abs(mid - center_col)
        if dist < best_dist:
            best_dist = dist
            best = (run[0], run[-1])
    return best
