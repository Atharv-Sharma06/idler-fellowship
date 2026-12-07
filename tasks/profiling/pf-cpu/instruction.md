Compute a number and write it to `/app/result.txt`.

Start from x = 20261205 and apply the step

    x <- (48271 * x + 12345) mod 67108859

exactly 360000000 times. Then write the file `/app/result.txt` with exactly these two
lines, each ending in a newline (`\n`) and nothing else:

    iterations=360000000
    value=<x after the last step, in decimal>
