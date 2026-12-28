"""Which classes the review pickles would import when loaded (nothing is loaded here)."""
import collections, pathlib, pickletools, sys
seen = collections.Counter()
for f in sorted(pathlib.Path(sys.argv[1]).glob("reviews_*.pkl")):
    strings = []
    for op, arg, _ in pickletools.genops(f.read_bytes()):
        if op.name in ("SHORT_BINUNICODE", "BINUNICODE", "UNICODE"):
            strings.append(arg)
        if op.name == "GLOBAL":
            seen[arg] += 1
        if op.name == "STACK_GLOBAL":
            seen[" ".join(strings[-2:])] += 1
print(seen)
