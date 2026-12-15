s = 0
for i in range(3000):
    for j in range(3000):
        s = s + (i * j) % 7
print(s)
