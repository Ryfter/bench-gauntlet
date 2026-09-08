"""Hidden behavior checks for the index-error repair."""


def check(ns):
    f = ns.get("last_element")
    if not callable(f):
        return [False, False, False]
    return [f([1, 2, 3]) == 3, f(["x"]) == "x", f((4, 5)) == 5]
