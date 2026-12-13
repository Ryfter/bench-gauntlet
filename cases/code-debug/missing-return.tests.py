"""Hidden behavior checks for the missing-return repair."""


def check(ns):
    f = ns.get("collect_evens")
    if not callable(f):
        return [False, False, False]
    return [
        f([1, 2, 4, 5]) == [2, 4],
        f([]) == [],
        f([-2, -1, 0]) == [-2, 0],
    ]
