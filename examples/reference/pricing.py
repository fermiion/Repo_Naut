def qualifies(total):
    """Orders of 100 or more qualify.

    >>> qualifies(99)
    False
    >>> qualifies(100)
    True
    >>> qualifies(101)
    True
    """
    return total >= 100
