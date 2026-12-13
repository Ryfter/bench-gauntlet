# GAUNTLET-CANARY-010cd608b998
def check(ns):
    f = ns.get("access")
    if not callable(f):
        return [False] * 6
    def t(thunk):
        try:
            return bool(thunk())
        except Exception:
            return False
    return [
        t(lambda: f(None, True) == "missing"),
        t(lambda: f({"active": True}, False) == "denied"),
        t(lambda: f({"active": False}, True) == "inactive"),
        t(lambda: f({"active": True}, True) == "ok"),
        t(lambda: f({}, True) == "inactive"),
        t(lambda: f(None, False) == "missing"),
    ]
