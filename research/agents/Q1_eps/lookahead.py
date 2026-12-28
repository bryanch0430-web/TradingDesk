"""Does the parser read anything besides the filing?

60 test filings are copied under neutral names to an empty folder and parsed in reverse order while every file
opening, network call and process start is recorded.
"""

import pathlib
import shutil
import sys
import tempfile

import pandas as pd
from run_parser import W, eps_parser

SEEN: list[tuple[str, str]] = []
WATCH = {
    "open",
    "socket.connect",
    "socket.getaddrinfo",
    "subprocess.Popen",
    "os.system",
    "urllib.Request",
    "os.listdir",
    "glob.glob",
}


def hook(event: str, args: tuple) -> None:
    if event in WATCH:
        SEEN.append((event, str(args[0]) if args else ""))


def same(a: object, b: object) -> bool:
    return a == b or (pd.isna(a) and pd.isna(b))


def main(n: int = 60, seed: int = 7) -> None:
    d = pd.read_parquet(W / "data/research/agents/Q1_eps/parsed_test.parquet")
    d = d[d.method.notna()].sample(n, random_state=seed).reset_index(drop=True)
    cols = [
        "eps",
        "eps_year_ago",
        "net_income",
        "net_income_year_ago",
        "period_end",
        "method",
        "confidence",
        "reason",
    ]
    diff, other = [], set()
    with tempfile.TemporaryDirectory(dir=W / "data/research/agents/Q1_eps") as t:
        eps_parser.parse(
            str(W / f"data/research/press/test/{d.accession[0]}.gz")
        )  # first call loads lazy modules
        sys.addaudithook(hook)
        for i in reversed(range(n)):
            p = pathlib.Path(t) / f"f{i}.gz"
            shutil.copyfile(W / f"data/research/press/test/{d.accession[i]}.gz", p)
            SEEN.clear()
            r = eps_parser.parse(str(p))
            other |= {s for s in SEEN if pathlib.Path(s[1]) != p}
            assert any(pathlib.Path(s[1]) == p for s in SEEN)
            diff += [(d.accession[i], c) for c in cols if not same(r[c], d.at[i, c])]
            p.unlink()
    print("filings", n, "fields that differ from the first run", diff, "anything else opened", other)


if __name__ == "__main__":
    main()
