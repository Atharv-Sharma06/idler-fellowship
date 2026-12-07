Write data to disk durably, then write a summary to `/app/result.txt`.

Create the directory `/app/pf-io-data` and write 8 files into it, named
`part-1.bin` to `part-8.bin`. Each file is exactly 134217728 bytes long and
consists of the line `cascadebench-profiling-io` followed by a newline, repeated, cut off at that length.
Flush each file to stable storage (fsync) after writing it. Then compute the SHA-256 of the
concatenation of all files in name order, write `/app/result.txt` with exactly these three
lines, each ending in a newline:

    bytes=1073741824
    files=8
    sha256=<the digest, lower-case hexadecimal>

and finally delete `/app/pf-io-data`.
