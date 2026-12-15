n = 2000000
flags = [True] * (n + 1)
count = 0
p = 2
while p <= n:
    if flags[p]:
        count += 1
        m = p * p
        while m <= n:
            flags[m] = False
            m += p
    p += 1
print(count)
