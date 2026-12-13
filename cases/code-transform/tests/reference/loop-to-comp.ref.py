def squares(n):
    if n < 0:
        raise ValueError('n')
    return [i * i for i in range(n)]
