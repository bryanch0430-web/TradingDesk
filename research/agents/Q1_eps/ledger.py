"""All errors confirmed in the reserved sample, by confidence and by direction of the news."""

import pathlib

import pandas as pd
from compare_labels import wilson
from compare_xbrl import joined

HERE = pathlib.Path(__file__).parent


def checked_counts(d: pd.DataFrame, bad: pd.DataFrame, floor: float) -> dict:
    """Returned EPS pairs at or above a confidence, with the confirmed errors among them."""
    g = d[d.has & (d.confidence >= floor)]
    k = bad[bad.accession.isin(g.accession)].kind.value_counts()
    wrong = int(k.get("wrong_sign", 0))
    return {
        "confidence >=": floor,
        "pairs": len(g),
        "wrong sign": wrong,
        "no valid pair": int(k.get("no_valid_pair", 0)),
        "wrong size": int(k.get("wrong_size", 0)),
        "wrong sign share": round(wrong / len(g), 4),
        "interval": wilson(wrong, len(g)),
    }


def main() -> None:
    d = joined()
    bad = pd.read_csv(HERE / "errors.csv", dtype={"accession": str})
    pd.set_option("display.width", 220)
    print(pd.DataFrame([checked_counts(d, bad, f) for f in (0, 0.7, 0.8, 0.9, 0.99)]).to_string(index=False))
    text = d.has & d.method.str.startswith("text", na=False)
    for name, m in (("text methods", text), ("table methods", d.has & ~text)):
        k = bad[bad.accession.isin(d[m].accession)].kind.value_counts().to_dict()
        print(name, int(m.sum()), k)
    w = bad[bad.kind == "wrong_sign"].merge(
        d[["accession", "eps", "eps_year_ago", "confidence", "method"]], on="accession"
    )
    print(w.drop(columns=["cause", "kind"]).to_string(index=False))
    print("true news of the wrong signs:", w.news.value_counts().to_dict())
    loss = (w.true_eps < 0) | (w.true_eps_year_ago < 0)
    print("wrong signs with a loss in one of the two quarters:", int(loss.sum()), "of", len(w))
    says = d.has & d.reason.str.contains("text says", na=False)
    print(
        "reason holds 'text says':",
        int(says.sum()),
        "of them in errors.csv:",
        int(d[says].accession.isin(bad.accession).sum()),
    )
    pre = d.has & (d.y <= 2009)
    print(
        "pairs filed 2004-2009:",
        int(pre.sum()),
        bad[bad.accession.isin(d[pre].accession)].kind.value_counts().to_dict(),
    )


if __name__ == "__main__":
    main()
