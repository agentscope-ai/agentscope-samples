def median(values):
    """Return the median of a non-empty list of numbers."""
    n = len(values)
    middle = n // 2
    if n % 2 == 1:
        return values[middle]
    return (values[middle - 1] + values[middle]) / 2
