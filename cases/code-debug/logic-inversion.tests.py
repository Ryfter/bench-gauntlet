"""Hidden behavior checks for the logic-inversion repair."""


def check(ns):
    f = ns.get("all_positive")
    if not callable(f):
        return [False, False, False]
    return [f([1, 2, 3]) is True, f([1, 0, 3]) is False, f([]) is True]
