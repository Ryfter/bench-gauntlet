"""Hidden behavior checks for the wrong-operator repair."""


def check(ns):
    f = ns.get("area_of_rectangle")
    if not callable(f):
        return [False, False, False]
    return [f(3, 4) == 12, f(0, 8) == 0, f(2.5, 4) == 10]
