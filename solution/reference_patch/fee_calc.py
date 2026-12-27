MAX_INT64 = (1 << 63) - 1


def _check(value):
    if type(value) is not int or value < 0 or value > MAX_INT64:
        raise ValueError("int64 nonnegative integer required")


def fee(gmv):
    _check(gmv)
    first = min(100000, gmv)
    middle = min(400000, max(0, gmv - 100000))
    last = max(0, gmv - 500000)
    weighted = first * 100 + middle * 60 + last * 25
    return (weighted + 5000) // 10000


def incremental(previous, gross):
    _check(previous)
    _check(gross)
    total = previous + gross
    _check(total)
    return fee(total) - fee(previous)
