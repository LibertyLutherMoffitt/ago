import sys
out = sys.stdout
for i in range(200000):
    out.write("line " + str(i) + ": " + "ago" + "\n")
