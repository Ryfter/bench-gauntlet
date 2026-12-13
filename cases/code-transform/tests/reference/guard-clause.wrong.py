def access(user, flag):
    if user is None:
        return 'missing'
    if not flag:
        return 'denied'
    return 'ok'
