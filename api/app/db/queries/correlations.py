"""Statistics used in daily correlation reports."""

from statistics import correlation


def pearson_r(x: list[float], y: list[float]) -> float | None:
    """Report Pearson r for at least three pairs with variation on both axes."""
    if len(x) < 3 or min(x) == max(x) or min(y) == max(y):
        return None
    return correlation(x, y)
