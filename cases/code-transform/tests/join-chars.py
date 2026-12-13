# GAUNTLET-CANARY-08417129cd25
def check(ns):
    f = ns.get("take_digits")
    if not callable(f):
        return [False] * 6
    def t(thunk):
        try:
            return bool(thunk())
        except Exception:
            return False
    return [
        t(lambda: f("") == ""),
        t(lambda: f("ab") == ""),
        t(lambda: f("a1b2") == "12"),
        t(lambda: f("2026") == "2026"),
        t(lambda: f("x0y") == "0"),
        t(lambda: f("no-digits!") == ""),
    ]
