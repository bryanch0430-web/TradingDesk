"""My own reading of the 120 sampled releases, written before the parser was run on any test file.

Fields: k = row of sample120.csv; eps, eps_year_ago = GAAP diluted total of the quarter and of the year-ago
quarter, as printed;
where = table | text | none (no pair of quarters printed); note.
"""

import pathlib

import pandas as pd

RAW = """
0;2.45;0.37;table;six columns Q1-Q3 of both years
1;-0.13;-0.10;table;
2;3.32;2.40;table;
3;7.84;-0.47;table;to common; total before preferred dividends 7.97
4;;;none;lease document, no results
5;0.69;0.41;table;
6;0.40;0.38;table;
7;-0.97;-0.47;table;Q4
8;-0.08;-0.21;table;
9;0.14;0.26;table;
10;0.30;0.23;table;
11;1.28;0.78;table;
12;0.26;0.31;table;
13;0.65;0.00;table;
14;0.22;0.11;table;
15;0.18;0.45;table;Q4
16;0.22;0.22;table;prior quarter column 0.25 in the middle; Q4
17;0.18;-0.45;table;
18;0.28;0.46;table;Q4
19;-0.37;-0.19;table;
20;0.28;0.29;table;bank
21;0.28;0.31;table;
22;0.43;0.35;table;
23;0.24;0.26;text;bank
24;;;none;annual figures only
25;0.34;0.38;table;bank
26;;;none;preliminary range
27;0.17;0.09;table;REIT
28;1.07;1.21;table;prior quarter column in the middle
29;-1.22;0.32;table;Q4; revised figure; first published -1.14
30;-0.12;;none;year-ago EPS not printed; net loss 3066 against 11951
31;0.18;0.20;table;
32;-0.51;-0.35;table;
33;1.24;1.09;table;prior quarter column in the middle
34;;;none;no exhibit numbers
35;0.78;9.54;table;Loews common; discontinued operations a year ago
36;0.31;0.76;table;
37;-0.13;-1.98;text;successor and predecessor columns in the table
38;0.04;0.06;table;
39;-4.80;-0.18;table;write-down
40;0.27;0.13;table;
41;0.06;0.15;table;
42;0.31;0.77;table;REIT
43;0.30;0.18;table;five quarters
44;0.02;0.02;table;level
45;0.29;0.36;table;Q4
46;-0.03;0.07;table;Q4 bank
47;-2.61;-1.37;table;bank, five quarters
48;0.34;0.27;table;Q4
49;0.00;-0.03;table;printed (0.00)
50;;;none;guidance
51;0.70;0.94;text;bank
52;0.33;0.96;table;
53;0.61;0.47;table;
54;;;none;preliminary revenue
55;0.25;0.31;table;
56;0.49;0.60;text;
57;0.05;0.01;table;
58;0.26;0.28;table;middle column is pro forma 2011 (0.17)
59;0.28;0.70;table;Q4 bank, prior quarter in the middle
60;0.66;-0.04;table;partnership
61;-0.19;0.42;table;
62;;;none;preliminary
63;0.09;0.15;table;
64;0.50;0.18;table;
65;0.26;-0.23;table;Q4; label column in the middle of the table
66;0.16;0.05;table;fund: change in net assets per share
67;0.07;0.01;table;Q4
68;0.56;0.27;table;Q4
69;2.54;1.30;table;
70;-0.34;-0.14;table;
71;1.09;0.70;table;
72;-0.01;-0.05;table;
73;1.19;14.64;table;gain on sale of discontinued business a year ago; continuing 0.75 and 0.11
74;0.92;0.82;table;bank, five quarters
75;-0.80;0.04;text;
76;0.06;0.05;table;bank
77;0.06;-0.49;table;
78;0.24;0.65;table;
79;-0.42;0.72;table;
80;0.27;0.38;table;Q4
81;0.01;-0.01;table;
82;-0.07;-0.54;table;
83;;;none;compared with the prior quarter only
84;0.28;0.35;table;Q4; continuing 0.38 and 0.33 point the other way
85;2.21;2.28;table;continuing 2.48 and 2.28 point the other way
86;-0.53;-0.09;table;
87;0.46;0.11;text;
88;0.71;-1.13;table;
89;-0.32;-0.24;table;
90;-0.16;-0.21;table;
91;0.54;0.39;table;
92;0.57;0.54;table;bank
93;9.11;7.47;table;
94;-0.15;1.13;table;
95;-0.41;-0.95;table;reverse split; net loss nearly level
96;0.44;0.40;table;
97;0.30;0.33;table;bank
98;0.29;0.37;table;ambiguous: one class now, class A 0.37 and class B 0.07 before the listing; net income up
99;-0.13;0.09;table;Q4
100;;;none;slides, prior quarter only
101;0.00;-0.06;table;printed as a dash
102;-0.28;0.64;table;Q4; quarter only in the reconciliation tables and text
103;0.53;-0.39;table;Q4
104;;;none;results of a listed subsidiary (Telenet, euro); 0.26 and 0.55 are not the filer's
105;-0.23;-0.10;table;
106;0.65;0.61;table;bank, prior quarter in the middle
107;0.38;0.19;table;bank, prior quarter in the middle
108;;;none;no quarter
109;-0.39;-0.60;table;Q4
110;0.35;-0.16;table;
111;;;none;preliminary
112;-1.58;-0.17;table;
113;2.21;2.64;table;
114;;;none;pro forma half year
115;-0.70;;none;Q4; year-ago quarter belongs to the predecessors, no EPS; net loss 36503 against 6200
116;2.66;1.42;table;
117;0.23;0.05;table;
118;0.30;0.36;table;
119;-0.05;0.27;table;
"""


def table() -> pd.DataFrame:
    rows = [x.split(";", 4) for x in RAW.strip().splitlines()]
    d = pd.DataFrame(rows, columns=["k", "eps", "eps_year_ago", "where", "note"])
    d["k"] = d.k.astype(int)
    for c in ("eps", "eps_year_ago"):
        d[c] = pd.to_numeric(d[c])
    return d


if __name__ == "__main__":
    here = pathlib.Path(__file__).parent
    s = pd.read_csv(here / "sample120.csv", dtype={"accession": str})
    d = table()
    assert list(d.k) == list(range(120))
    out = pd.concat([s[["accession", "ticker", "y", "filingDate"]], d.drop(columns="k")], axis=1)
    out.to_csv(here / "labels120.csv", index_label="k")
    print(out["where"].value_counts().to_dict(), out.eps_year_ago.notna().sum())
