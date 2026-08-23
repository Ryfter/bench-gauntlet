# GAUNTLET-CANARY-db26d88cfe1a
def check(ns):
    f = ns.get("line_total")
    if not callable(f):
        return [False] * 5
    def t(thunk):
        try:
            return bool(thunk())
        except Exception:
            return False
    return [
        t(lambda: f(0, 10) == 0),
        t(lambda: f(3, 5) == 15),
        t(lambda: f(2, -4) == -8),
        t(lambda: f(10, 0) == 0),
        t(lambda: isinstance(f(1, 1), int) or isinstance(f(1, 1), float)),
    ]
