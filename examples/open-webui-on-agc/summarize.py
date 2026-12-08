"""Turn the sample sales CSV into a sorted per-category summary."""
import csv
from collections import defaultdict
from pathlib import Path

home = Path.home()
totals = defaultdict(int)
with (home / "sales.csv").open(newline="") as source:
    for row in csv.DictReader(source):
        totals[row["category"]] += int(row["amount"])
with (home / "summary.csv").open("w", newline="") as target:
    out = csv.writer(target, lineterminator="\n")
    out.writerow(["category", "total"])
    out.writerows(sorted(totals.items()))
print("AGC summary.csv created:", sorted(totals.items()))
