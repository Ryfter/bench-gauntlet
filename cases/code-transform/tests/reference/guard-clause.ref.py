def access(user, flag):
    if user is None:
        return 'missing'
    if not flag:
        return 'denied'
    if not user.get('active'):
        return 'inactive'
    return 'ok'
