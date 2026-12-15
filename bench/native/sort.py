def qs(xs):
    if len(xs) <= 1:
        return xs
    p = xs[0]
    return qs([x for x in xs[1:] if x < p]) + [p] + qs([x for x in xs[1:] if x >= p])
seed = 42
nums = [0]
for i in range(1, 20000):
    seed = (seed * 1103515245 + 12345) % 2147483648
    nums.append(seed % 1000000)
s = qs(nums)
print(s[0]); print(s[19999])
