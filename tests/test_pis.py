"""PI name matching. Run with: .venv/bin/python tests/test_pis.py

These guard a bug that mattered: last-name + first-initial matching flagged 143 of 777
papers as PI papers, most of them wrong (a Treg immunologist "matched" a quantum photonics
paper). A false PI hit is expensive — it buys a big ranking boost and a 180-day stay.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.build import common_surnames, match_pis  # noqa: E402

PIS = [{"name": n} for n in
       ["Linghua Wang", "Alexander Marson", "X. Shawn Liu", "Miriam Mérad",
        "Shimon Sakaguchi", "James K. Nuñez", "Robert F. Siliciano"]]
COMMON = {"wang", "liu", "li", "zhang", "chen"}

CASES = [
    # (label, authors, paper matches a topic?, expected)
    ("full names, different person",   ["Lillian Thiel", "Lin Wang"],        False, []),
    ("full names, right person",       ["Jie Li", "Linghua Wang"],           True,  ["Linghua Wang"]),
    ("initials, off-topic",            ["A. Marson", "B. Shen"],             False, []),
    ("initials, on-topic, rare name",  ["A. Marson", "J. Doe"],              True,  ["Alexander Marson"]),
    ("initials, on-topic, common name", ["L. Wang"],                         True,  []),
    ("full given name beats initial",  ["Xing Liu"],                         True,  []),
    ("middle name as given",           ["X. Shawn Liu"],                     True,  ["X. Shawn Liu"]),
    ("accents fold",                   ["Miriam Merad"],                     True,  ["Miriam Mérad"]),
    ("no partial given-name match",    ["Shimo Sakaguchi"],                  True,  []),
    ("unicode hyphen in surname",      ["James K. Nuñez"],                   True,  ["James K. Nuñez"]),
    ("surname only, no given name",    ["Siliciano"],                        True,  []),
    ("empty author list",              [],                                   True,  []),
    ("two PIs on one paper",           ["James K. Nuñez", "Robert F. Siliciano"], True,
     ["James K. Nuñez", "Robert F. Siliciano"]),
]


def main() -> int:
    fails = 0
    for label, authors, on_topic, want in CASES:
        got = sorted(match_pis({"authors": authors}, PIS, on_topic, COMMON))
        ok = got == sorted(want)
        fails += not ok
        print(f"  {'ok  ' if ok else 'FAIL'} {label:34s} -> {got}")

    # common_surnames is measured from the corpus, not a fixed list.
    corpus = [{"authors": [f"A{i} Wang"]} for i in range(40)] + \
             [{"authors": ["Jane Tewhey"]}, {"authors": ["Bo Nunez"]}]
    common = common_surnames(corpus)
    for sur, want_in in (("wang", True), ("tewhey", False), ("nunez", False)):
        ok = (sur in common) == want_in
        fails += not ok
        print(f"  {'ok  ' if ok else 'FAIL'} surname {sur!r} flagged common={sur in common}")

    print("FAILURES:", fails) if fails else print("all passed")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
