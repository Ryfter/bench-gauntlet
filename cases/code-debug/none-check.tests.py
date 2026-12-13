"""Hidden behavior checks for the none-check repair."""


def check(ns):
    f = ns.get("take_items")
    if not callable(f):
        return [False, False, False]
    return [
        f([1, 2, 3]) == [1, 2, 3],
        f([1, 2, 3], 0) == [],
        f([1, 2, 3], 2) == [1, 2],
    ]
