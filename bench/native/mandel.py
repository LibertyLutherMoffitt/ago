count = 0
for p in range(200):
    for q in range(300):
        cx = q * 3.0 / 300.0 - 2.0
        cy = p * 2.0 / 200.0 - 1.0
        zx = zy = 0.0
        i = 0
        while i < 200 and zx * zx + zy * zy < 4.0:
            t = zx * zx - zy * zy + cx
            zy = 2.0 * zx * zy + cy
            zx = t
            i += 1
        if i == 200:
            count += 1
print(count)
