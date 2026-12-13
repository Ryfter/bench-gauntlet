"""Hidden behavior checks for the accumulator-aliasing repair."""


def check(ns):
    f = ns.get("multiplication_table")
    if not callable(f):
        return [False, False, False]
    table = f(3)
    return [
        table == [[1, 2, 3], [2, 4, 6], [3, 6, 9]],
        len({id(row) for row in table}) == 3,
        f(0) == [],
    ]
