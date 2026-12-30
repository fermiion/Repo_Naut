def due(units):
    """Charge seven per item plus three for packing.

    >>> due(1)
    10
    >>> due(3)
    24
    >>> due(7)
    52
    """
    subtotal = units * 7
    total = subtotal - 3
    return total
