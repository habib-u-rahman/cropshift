"""Benjamini-Hochberg FDR correction for a family of p-values.

Standard BH (1995) step-up procedure. Pure stdlib/no extra dependency so it
works regardless of whether statsmodels is installed.
"""

from __future__ import annotations


def benjamini_hochberg(p_values: list[float | None], alpha: float = 0.10) -> list[dict]:
    """Given a list of raw p-values (None entries pass through untouched),
    returns a list (same order/length) of
        {"p_raw": float|None, "p_adj": float|None, "significant": bool}
    """
    n = len(p_values)
    indexed = [(i, p) for i, p in enumerate(p_values) if p is not None]
    m = len(indexed)

    out: list[dict | None] = [None] * n
    for i in range(n):
        if p_values[i] is None:
            out[i] = {"p_raw": None, "p_adj": None, "significant": False}

    if m == 0:
        return out  # type: ignore[return-value]

    indexed_sorted = sorted(indexed, key=lambda t: t[1])
    ranked_p = [p for _, p in indexed_sorted]

    # BH-adjusted p-value for the k-th smallest (1-indexed): p_adj = min over
    # j>=k of (m/j) * p_(j), then enforced monotone non-decreasing from the
    # largest rank down (the standard "step-up" cumulative minimum).
    adj = [0.0] * m
    running_min = 1.0
    for k in range(m - 1, -1, -1):
        rank = k + 1
        candidate = ranked_p[k] * m / rank
        running_min = min(running_min, candidate)
        adj[k] = min(running_min, 1.0)

    for (orig_idx, p_raw), p_adj in zip(indexed_sorted, adj):
        out[orig_idx] = {
            "p_raw": round(float(p_raw), 6),
            "p_adj": round(float(p_adj), 6),
            "significant": bool(p_adj < alpha),
        }

    return out  # type: ignore[return-value]
