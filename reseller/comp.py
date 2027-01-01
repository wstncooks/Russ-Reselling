"""Quick flip check: is a Marketplace / estate sale find worth buying to resell on eBay?

python -m reseller comp "<what it is>" <asking price> ["<another item>" <price> ...]

Uses current eBay asking prices (Browse API; sold prices aren't available to this app),
estimates a realistic sale price, takes off eBay fees and the ad rate, and shows profit
and the most you should pay to clear your target margin.
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path

from . import ebay

FEE_PCT = 0.136      # eBay final value fee, most categories (on item + shipping)
FEE_FIXED = 0.40     # per-order fee
AD_RATE = 0.021      # promoted listings
SALE_FACTOR = 0.85   # asking prices run above what things actually sell for
MIN_PROFIT = 10.00   # target profit per item
MIN_ROI = 1.0        # ...and at least double your money
HOT_STR = 0.40       # your sell-through at or above this: allow paying 20% more
COLD_STR = 0.15      # at or below this (with 5+ of them active): pay 20% less
CROWDED = 2000       # this many competing eBay listings: flag it

ST_FILE = Path(__file__).resolve().parent.parent / "state" / "sell_through.json"


def _yours(query: str) -> tuple[str, dict | None, str, dict | None]:
    """Your own sell-through for the query's brand and item type (from `reseller sales`)."""
    if not ST_FILE.exists():
        return "", None, "", None
    from .sales import brand_of, type_of
    st = json.loads(ST_FILE.read_text())
    b, t = brand_of(query), type_of(query)
    return b, st["brands"].get(b) if b != "(other)" else None, t, st["types"].get(t) if t != "(other)" else None


def asking_prices(query: str) -> tuple[list[float], int]:
    d = ebay.rest("GET", "/buy/browse/v1/item_summary/search", params={"q": query, "limit": 100})
    return sorted(float(i["price"]["value"]) for i in d.get("itemSummaries", []) if "price" in i), int(d.get("total", 0))


def check(query: str, cost: float) -> dict:
    prices, total = asking_prices(query)
    if len(prices) < 5:
        return {"query": query, "cost": cost, "n": len(prices), "verdict": "NOT ENOUGH COMPS"}
    median = statistics.median(prices)
    low = prices[len(prices) // 4]
    sale = round(min(median * SALE_FACTOR, max(low, median * 0.7)), 2)
    net = sale * (1 - FEE_PCT - AD_RATE) - FEE_FIXED
    profit = round(net - cost, 2)
    max_buy = min(net - MIN_PROFIT, net / (1 + MIN_ROI))
    notes = []
    bname, b, tname, t = _yours(query)
    mine = b if b and (b["sold90"] + b["active"]) >= 3 else t if t else None
    label = bname if mine is b and b else tname
    if mine:
        notes.append(f"your {label}: {mine['sold90']} sold/{mine['active']} active = {mine['str']:.0%} sell-through"
                     + (f", ~{mine['median_days']} days to sell" if mine.get("median_days") is not None else ""))
        if mine["str"] >= HOT_STR and mine["sold90"] >= 2:
            max_buy *= 1.2
            notes.append("sells well for you: max buy +20%")
        elif mine["str"] <= COLD_STR and mine["active"] >= 5:
            max_buy *= 0.8
            notes.append("slow for you: max buy -20%")
    if total >= CROWDED:
        notes.append(f"crowded: {total:,} similar listings on eBay")
    max_buy = round(max_buy, 2)
    verdict = "BUY" if cost <= max_buy else ("MAYBE" if profit > 0 else "PASS")
    return {"query": query, "cost": cost, "n": len(prices), "total": total, "median_ask": round(median, 2),
            "low_ask": low, "est_sale": sale, "profit": profit, "max_buy": max(max_buy, 0), "verdict": verdict,
            "notes": notes}


def run(args: list[str]) -> None:
    pairs = list(zip(args[0::2], args[1::2]))
    print(f"{'verdict':<8} {'pay':>7} {'max buy':>8} {'est sale':>9} {'profit':>8} {'on eBay':>7}  item")
    for query, cost in pairs:
        r = check(query, float(str(cost).lstrip("$")))
        if r["verdict"] == "NOT ENOUGH COMPS":
            print(f"{'??':<8} {r['cost']:>7.2f} {'':>8} {'':>9} {'':>8} {r['n']:>6}  {query}  (too few eBay listings to judge)")
            continue
        print(f"{r['verdict']:<8} {r['cost']:>7.2f} {r['max_buy']:>8.2f} {r['est_sale']:>9.2f} "
              f"{r['profit']:>8.2f} {r['total']:>6}  {query}  (eBay asks ~${r['median_ask']:.0f}, low ${r['low_ask']:.0f})")
        for n in r["notes"]:
            print(f"{'':<44}- {n}")
