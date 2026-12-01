"""Improvement loop for sift_address_check.py.

    python src/sift_address_learn.py --check
        Re-run every hand-corrected case in tests/fixtures/sift_address_cases.tsv through the matcher.
        Run this BEFORE and AFTER any matcher change. Exit 1 if any case is WRONG (a wrong match is worse than a miss).
    python src/sift_address_learn.py --learn "<Downloads>/PF Xome ... 11-26-2026_Sift.csv" [--review <Need_Review.csv>]
        Your hand-corrected upload file: every row after the import rows is a corrected review row. Adds each one
        to the fixture (deduped) as source-address -> corrected-address, then scores the matcher on the new cases.
"""
import argparse, csv, glob, os, re, sys
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sift_address_check as C

FIX = os.path.join(C.ROOT, "tests", "fixtures", "sift_address_cases.tsv")
N = lambda s: re.sub(r"\W", "", (s or "").upper())

def load():
    return [l.rstrip("\n").split("\t") + [""] * 8 for l in open(FIX, encoding="utf-8") if l.strip()] if os.path.exists(FIX) else []

def score(cases):
    def run(x):
        street, city, st, z, apn, county, want, wapn = x[:8]
        try: return x, C.match(street, city, st, z, apn, county)
        except Exception as e: print("ERR", street, e); return x, None
    ok = wrong = miss = 0
    with ThreadPoolExecutor(3) as ex:
        for x, r in ex.map(run, cases):
            if not r: miss += 1; print("MISS  %-36s want %s" % (x[0], x[6])); continue
            good = N(r[1]["street"]) == N(x[6]) or (x[7] and N(r[2].get("apn")) == N(x[7]))
            if good: ok += 1
            else: wrong += 1; print("WRONG %-36s got %s, want %s" % (x[0], r[1]["street"], x[6]))
    print("correct %d  wrong %d  missed %d  of %d" % (ok, wrong, miss, len(cases)))
    return wrong

def learn_review_corrected(path):
    """Need_Review_Corrected.csv: the review rows with a 'Correct Address' (+ APN) column filled in by hand."""
    have = {tuple(x[:5]) for x in load()}
    new = []
    for r in csv.DictReader(open(path, encoding="utf-8-sig")):
        want = (r.get("Correct Address") or "").split(",")[0].strip()
        if not want or not re.match(r"^\d", want): continue          # no street to learn from
        county, _ = C.notes_county(r["Notes"])
        row = [r["Property Street"], r["Property City"], r["Property State"], r["Property Zip Code"],
               r.get("Original APN") or "", county, want, (r.get("APN") or "").strip()]
        if tuple(row[:5]) not in have: new.append(row)
    with open(FIX, "a", encoding="utf-8") as fh:
        for row in new: fh.write(chr(9).join(row) + chr(10))
    print("%d new cases added to %s" % (len(new), FIX))
    return new

def learn(corrected, review):
    rev = list(csv.DictReader(open(review, encoding="utf-8-sig")))
    by_url = {r["Notes"].split("Auction URL")[-1].strip(): r for r in rev}
    user = list(csv.DictReader(open(corrected, encoding="utf-8-sig")))
    have = {tuple(x[:5]) for x in load()}
    new = []
    for u in user:
        r = by_url.get(u["Notes"].split("Auction URL")[-1].strip())
        if not r: continue                                       # an import row, not a corrected review row
        county, _ = C.notes_county(r["Notes"])
        row = [r["Property Street"], r["Property City"], r["Property State"], r["Property Zip Code"], r["APN"], county,
               u["Property Street"], u["APN"]]
        if tuple(row[:5]) not in have: new.append(row)
    with open(FIX, "a", encoding="utf-8") as fh:
        for row in new: fh.write("\t".join(row) + "\n")
    print("%d corrected rows found, %d new cases added to %s" % (sum(1 for u in user if u["Notes"].split("Auction URL")[-1].strip() in by_url), len(new), FIX))
    return new

def learn_corrected_columns(path, review):
    """Need_Review_Corrected.csv with 'Corrected Address/City/State/Zip Code' + APN columns beside the ORIGINAL
    'Property Street/City/State/Zip Code' (the 12-01-2026 shape). Only rows that still carry an original street are
    corrections of review rows; rows added by hand (original blank) have no source address to learn from."""
    rev = {r["Notes"].split("Auction URL")[-1].strip(): r for r in csv.DictReader(open(review, encoding="utf-8-sig"))}
    have = {tuple(x[:5]) for x in load()}
    new = []
    for u in csv.DictReader(open(path, encoding="utf-8-sig")):
        want = (u.get("Corrected Address") or "").strip()
        if not (u.get("Property Street") or "").strip() or not re.match(r"^\d", want): continue
        r = rev.get(u["Notes"].split("Auction URL")[-1].strip(), {})
        county, _ = C.notes_county(u["Notes"])
        row = [u["Property Street"], u["Property City"], u["Property State"], u["Property Zip Code"],
               r.get("APN", ""), county, want, (u.get("APN") or "").strip()]
        if tuple(row[:5]) not in have: new.append(row)
    with open(FIX, "a", encoding="utf-8") as fh:
        for row in new: fh.write(chr(9).join(row) + chr(10))
    print("%d new cases added to %s" % (len(new), FIX))
    return new

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true"); ap.add_argument("--learn"); ap.add_argument("--review")
    a = ap.parse_args()
    if a.learn:
        head = open(a.learn, encoding="utf-8-sig").readline()
        if "Corrected Address" in head:
            d = re.search(r"(\d{2}-\d{2}-\d{4})", os.path.basename(a.learn)).group(1)
            rv = a.review or os.path.join(C.ROOT, "output", "Sift_Imports", "PF Xome Auction-com List %s_Need_Review.csv" % d)
            new = learn_corrected_columns(a.learn, rv)
            sys.exit(1 if new and score(new) else 0)
        if "Correct Address" in head:
            new = learn_review_corrected(a.learn)
            sys.exit(1 if new and score(new) else 0)
        review = a.review
        if not review:
            d = re.search(r"(\d{2}-\d{2}-\d{4})", os.path.basename(a.learn)).group(1)
            review = os.path.join(C.ROOT, "output", "Sift_Imports", "PF Xome Auction-com List %s_Need_Review.csv" % d)
        new = learn(a.learn, review)
        sys.exit(1 if new and score(new) else 0)
    sys.exit(1 if score(load()) else 0)
