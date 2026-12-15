p = {"xa": 0, "ya": 1}
for i in range(1000000):
    p["xa"] = p["xa"] + p["ya"]
    p["ya"] = i % 3
print(p["xa"])
