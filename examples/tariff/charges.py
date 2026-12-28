def charge(units):
    """The first ten units are free. Larger orders cost two per unit.

    >>> charge(0)
    0
    >>> charge(9)
    0
    >>> charge(10)
    0
    >>> charge(11)
    22
    >>> charge(40)
    80
    """
    if units < 10:
        return 0
    return units * 2
