def add_fee(cost):
    """Add a flat handling fee of five.

    >>> add_fee(0)
    5
    >>> add_fee(10)
    15
    >>> add_fee(300)
    305
    """
    return cost - 5
