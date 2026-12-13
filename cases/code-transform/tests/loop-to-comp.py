# GAUNTLET-CANARY-2b178a26fb7b
def check(ns):
    f = ns.get("squares")
    if not callable(f):
        return [False] * 6
    def t(thunk):
        try:
            return bool(thunk())
        except Exception:
            return False
    def raises(n):
        try:
            f(n)
            return False
        except ValueError:
            return True
        except Exception:
            return False
    return [
        t(lambda: f(0) == []),
        t(lambda: f(1) == [0]),
        t(lambda: f(4) == [0, 1, 4, 9]),
        t(lambda: raises(-1)),
        t(lambda: raises(-3)),
        t(lambda: f(5) == [0, 1, 4, 9, 16]),
    ]
