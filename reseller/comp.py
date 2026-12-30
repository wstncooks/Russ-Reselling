"""Quick flip check: is a Marketplace / estate sale find worth buying to resell on eBay?

python -m reseller comp "<what it is>" <asking price> ["<another item>" <price> ...]

Uses current eBay asking prices (Browse API; sold prices aren't available to this app),
estimates a realistic sale price, takes off eBay fees and the ad rate, and shows profit
and the most you should pay to clear your target margin.
"""

from __future__ import annotations

import statistics

from . import ebay

FEE_PCT = 0.136      # eBay final value fee, most categories (on item + shipping)
FEE_FIXED = 0.40     # per-order fee
AD_RATE = 0.021      # promoted listings
SALE_FACTOR = 0.85   # asking prices run above what things actually sell for
MIN_PROFIT = 10.00   # target profit per item
MIN_ROI = 1.0        # ...and at least double your money


def asking_prices(query: str) -> list[float]:
    d = ebay.rest("GET", "/buy/browse/v1/item_summary/search", params={"q": query, "limit": 100})
    return sorted(float(i["price"]["value"]) for i in d.get("itemSummaries", []) if "price" in i)


def check(query: str, cost: float) -> dict:
    prices = asking_prices(query)
    if len(prices) < 5:
        return {"query": query, "cost": cost, "n": len(prices), "verdict": "NOT ENOUGH COMPS"}
    median = statistics.median(prices)
    low = prices[len(prices) // 4]
    sale = round(min(median * SALE_FACTOR, max(low, median * 0.7)), 2)
    net = sale * (1 - FEE_PCT - AD_RATE) - FEE_FIXED
    profit = round(net - cost, 2)
    max_buy = round(min(net - MIN_PROFIT, net / (1 + MIN_ROI)), 2)
    verdict = "BUY" if cost <= max_buy else ("MAYBE" if profit > 0 else "PASS")
    return {"query": query, "cost": cost, "n": len(prices), "median_ask": round(median, 2),
            "low_ask": low, "est_sale": sale, "profit": profit, "max_buy": max(max_buy, 0), "verdict": verdict}


def run(args: list[str]) -> None:
    pairs = list(zip(args[0::2], args[1::2]))
    print(f"{'verdict':<8} {'pay':>7} {'max buy':>8} {'est sale':>9} {'profit':>8} {'comps':>6}  item")
    for query, cost in pairs:
        r = check(query, float(str(cost).lstrip("$")))
        if r["verdict"] == "NOT ENOUGH COMPS":
            print(f"{'??':<8} {r['cost']:>7.2f} {'':>8} {'':>9} {'':>8} {r['n']:>6}  {query}  (too few eBay listings to judge)")
            continue
        print(f"{r['verdict']:<8} {r['cost']:>7.2f} {r['max_buy']:>8.2f} {r['est_sale']:>9.2f} "
              f"{r['profit']:>8.2f} {r['n']:>6}  {query}  (eBay asks ~${r['median_ask']:.0f}, low ${r['low_ask']:.0f})")
