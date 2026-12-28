"""Stale-listing routine: price drops and promotion rates by how long a listing has been up.

Rules (change the constants below to adjust them):
  * Promotion: every active listing is promoted. Under 60 days: 2.1%. 60 days or more: 4%.
    A listing already promoted at a higher rate is left alone; rates are never lowered.
  * Price drops: a listing up 60+ days whose price hasn't changed in 30 days drops 10%
    (rounded to .99), but never below 70% of the price the routine first saw, and never
    for listings under $5 or listings in the exclude list. Listings at that floor are
    reported so you can decide whether to end and relist them by hand.
  * A price you change yourself on eBay is noticed and restarts that listing's 30-day clock.

State lives in state/stale.json (committed, so it survives a fresh container).
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timezone
from pathlib import Path

from . import ebay

STATE_FILE = Path(__file__).resolve().parent.parent / "state" / "stale.json"

STALE_AFTER_DAYS = 60
DROP_EVERY_DAYS = 30
DROP_PCT = 0.10
FLOOR_PCT = 0.70
MIN_PRICE = 5.00
BASE_RATE = 2.1
STALE_RATE = 4.0
X = 'xmlns="urn:ebay:apis:eBLBaseComponents"'


def _t(el, name):
    return next((e.text for e in el.iter() if e.tag.endswith("}" + name)), None)


def active_listings() -> list[dict]:
    items, page = [], 1
    while True:
        root = ebay._trading(
            "GetMyeBaySelling",
            f"<GetMyeBaySellingRequest {X}><ActiveList><Include>true</Include>"
            f"<IncludeWatchCount>true</IncludeWatchCount><Pagination><EntriesPerPage>200</EntriesPerPage>"
            f"<PageNumber>{page}</PageNumber></Pagination></ActiveList></GetMyeBaySellingRequest>",
        )
        al = [e for e in root.iter() if e.tag.endswith("}ActiveList")]
        if not al:
            break
        for it in al[0].iter():
            if it.tag.endswith("}Item") and _t(it, "ItemID"):
                items.append({
                    "id": _t(it, "ItemID"),
                    "title": _t(it, "Title") or "",
                    "price": float(_t(it, "CurrentPrice") or 0),
                    "start": _t(it, "StartTime"),
                    "watchers": int(_t(it, "WatchCount") or 0),
                })
        if page >= int(_t(al[0], "TotalNumberOfPages") or 1):
            break
        page += 1
    return items


def all_ads() -> dict[str, list[tuple[str, float]]]:
    """{listing_id: [(campaign_id, bid_percent), ...]} across running campaigns."""
    ads: dict[str, list[tuple[str, float]]] = {}
    camps = ebay.rest("GET", "/sell/marketing/v1/ad_campaign?campaign_status=RUNNING&limit=100").get("campaigns", [])
    for c in camps:
        offset = 0
        while True:
            d = ebay.rest("GET", f"/sell/marketing/v1/ad_campaign/{c['campaignId']}/ad?limit=500&offset={offset}")
            for a in d.get("ads", []):
                ads.setdefault(a["listingId"], []).append((c["campaignId"], float(a.get("bidPercentage") or 0)))
            offset += 500
            if offset >= d.get("total", 0):
                break
    return ads


def dropped_price(price: float) -> float:
    target = price * (1 - DROP_PCT)
    p = math.floor(target) + 0.99
    if p > target:
        p -= 1
    return round(p, 2)


def revise_price(item_id: str, price: float) -> str:
    """Change a live listing's price. Lowers Best Offer thresholds if they'd block it."""
    try:
        ebay._trading(
            "ReviseInventoryStatus",
            f"<ReviseInventoryStatusRequest {X}><InventoryStatus><ItemID>{item_id}</ItemID>"
            f"<StartPrice>{price}</StartPrice></InventoryStatus></ReviseInventoryStatusRequest>",
        )
        return ""
    except ebay.EbayError as e:
        if "auto decline" not in str(e).lower() and "auto accept" not in str(e).lower():
            raise
    item = ebay._trading("GetItem", f"<GetItemRequest {X}><ItemID>{item_id}</ItemID></GetItemRequest>")
    accept = _t(item, "BestOfferAutoAcceptPrice")
    decline = round(price * 0.7, 2)
    details = f"<MinimumBestOfferPrice>{decline}</MinimumBestOfferPrice>"
    if accept:
        details += f"<BestOfferAutoAcceptPrice>{round(price * 0.9, 2)}</BestOfferAutoAcceptPrice>"
    ebay._trading(
        "ReviseItem",
        f"<ReviseItemRequest {X}><Item><ItemID>{item_id}</ItemID><StartPrice>{price}</StartPrice>"
        f"<ListingDetails>{details}</ListingDetails></Item></ReviseItemRequest>",
    )
    return f"offer auto-decline lowered to ${decline}"


def _bulk(campaign: str, op: str, reqs: list[dict]) -> list[str]:
    errors = []
    for i in range(0, len(reqs), 500):
        d = ebay.rest("POST", f"/sell/marketing/v1/ad_campaign/{campaign}/{op}", json={"requests": reqs[i:i + 500]})
        for r in d.get("responses", []):
            errs = [e for e in (r.get("errors") or []) if str(e.get("errorId")) != "35036"]
            if errs:
                errors.append(f"{r.get('listingId')}: " + "; ".join(e.get("message", "") for e in errs))
    return errors


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"items": {}, "exclude": {}}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")


def run(apply: bool) -> None:
    today = date.today()
    state = load_state()
    items, exclude = state.setdefault("items", {}), state.setdefault("exclude", {})
    listings = active_listings()
    ads = all_ads()

    drops, floors, promote_new, raise_bid = [], [], [], {}
    for x in listings:
        start = datetime.fromisoformat(x["start"].replace("Z", "+00:00")).date()
        age = (today - start).days
        s = items.get(x["id"])
        if s is None:
            s = items[x["id"]] = {"base_price": x["price"], "price": x["price"], "last_change": start.isoformat()}
        elif abs(s["price"] - x["price"]) > 0.005:  # changed by hand on eBay
            s.update(price=x["price"], last_change=today.isoformat())
        s["title"] = x["title"][:60]

        # promotion
        rate = STALE_RATE if age >= STALE_AFTER_DAYS else BASE_RATE
        mine = ads.get(x["id"])
        if not mine:
            promote_new.append((x, rate))
        else:
            for camp, bid in mine:
                if bid + 0.001 < rate:
                    raise_bid.setdefault(camp, []).append((x, bid, rate))

        # price drop
        since = (today - date.fromisoformat(s["last_change"])).days
        if x["id"] in exclude or x["price"] < MIN_PRICE or age < STALE_AFTER_DAYS or since < DROP_EVERY_DAYS:
            continue
        floor = round(s["base_price"] * FLOOR_PCT, 2)
        new = dropped_price(x["price"])
        if new < floor:
            new = math.ceil(floor) - 0.01
        if new >= x["price"] - 0.5 or new < MIN_PRICE:
            floors.append((x, age))
            continue
        drops.append((x, age, new))

    print(f"{len(listings)} active listings.\n")
    print(f"PRICE DROPS ({len(drops)}):")
    for x, age, new in sorted(drops, key=lambda d: -d[1]):
        note = ""
        if apply:
            try:
                note = revise_price(x["id"], new)
                items[x["id"]].update(price=new, last_change=today.isoformat())
                items[x["id"]]["drops"] = items[x["id"]].get("drops", 0) + 1
            except ebay.EbayError as e:
                note = f"FAILED: {e}"
        print(f"  {age:>3}d  ${x['price']:.2f} -> ${new:.2f}  {x['title'][:60]}  {note}")
    print(f"\nAT PRICE FLOOR, consider ending and relisting by hand ({len(floors)}):")
    for x, age in floors:
        print(f"  {age:>3}d  ${x['price']:.2f}  {x['title'][:60]}  https://www.ebay.com/itm/{x['id']}")

    print(f"\nNEWLY PROMOTED ({len(promote_new)}):")
    by_rate: dict[float, list] = {}
    for x, rate in promote_new:
        by_rate.setdefault(rate, []).append(x)
    for rate, xs in by_rate.items():
        print(f"  {len(xs)} at {rate:g}%")
        if apply:
            camp = ebay.ensure_campaign(BASE_RATE)
            errs = _bulk(camp, "bulk_create_ads_by_listing_id",
                         [{"listingId": x["id"], "bidPercentage": f"{rate:g}"} for x in xs])
            for e in errs:
                print(f"    FAILED {e}")
    n = sum(len(v) for v in raise_bid.values())
    print(f"\nPROMOTION RAISED ({n}):")
    for camp, rows in raise_bid.items():
        for x, bid, rate in rows:
            print(f"  {bid:g}% -> {rate:g}%  {x['title'][:60]}")
        if apply:
            for e in _bulk(camp, "bulk_update_ads_bid_by_listing_id",
                           [{"listingId": x["id"], "bidPercentage": f"{rate:g}"} for x, _, rate in rows]):
                print(f"    FAILED {e}")

    active_ids = {x["id"] for x in listings}
    for gone in [i for i in items if i not in active_ids]:
        del items[gone]
    if apply:
        save_state(state)
        print("\nApplied.")
    else:
        print("\nDry run: nothing changed. Run with --apply to make these changes.")
