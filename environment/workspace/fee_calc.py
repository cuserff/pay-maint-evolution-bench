def fee(gmv):
    if type(gmv) is not int or gmv < 0:
        raise ValueError("nonnegative integer required")
    return (gmv * 100 + 5000) // 10000


def incremental(previous, gross):
    return fee(gross)
