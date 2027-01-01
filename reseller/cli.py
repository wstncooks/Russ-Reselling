"""Command line: python -m reseller <command> ...

  auth-url                  print the eBay link to approve this app on your seller account
  auth-finish <url>         finish sign-in with the address eBay's "accepted" page showed
  policies                  turn on business policies if needed and list them
  categories "<words>"      suggest eBay categories for an item
  aspects <category_id>     item specifics eBay wants for a category
  conditions <category_id>  allowed condition IDs for a category
  check <listing.json>...   upload photos and have eBay validate the listing (nothing goes live)
  post <listing.json>...    put the listing live on eBay
  photos <listing.json>...  re-upload a live listing's photos and replace them on eBay
  promote <listing.json>... promote live listings at the ad rate (config ad_rate, default 2.1%)
  comp "<item>" <price> ...  flip check: eBay comps, fees and profit for things you might buy
  sales                      refresh your sales history and show sell-through by brand
  stale [--apply]           stale-listing routine: price drops and promotion by listing age (see reseller/stale.py)
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import ebay

CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.json"
MAX_TITLE = 80
MAX_PHOTOS = 24


ENV_SETTINGS = {
    "postal_code": "EBAY_POSTAL_CODE",
    "shipping": "EBAY_SHIPPING_POLICY_ID",
    "return": "EBAY_RETURN_POLICY_ID",
    "payment": "EBAY_PAYMENT_POLICY_ID",
}


def load_config() -> dict:
    """config.json if present; any setting it leaves out comes from environment variables."""
    ebay._load_env_file()
    config = json.loads(CONFIG_FILE.read_text()) if CONFIG_FILE.exists() else {}
    config.setdefault("best_offer_default", True)
    config.setdefault("ad_rate", float(os.environ.get("EBAY_AD_RATE") or 2.1))
    policies = config.setdefault("policies", {})
    for key, var in ENV_SETTINGS.items():
        target = config if key == "postal_code" else policies
        if not target.get(key) and os.environ.get(var, "").strip():
            target[key] = os.environ[var].strip()
    missing = [k for k in ("shipping", "return", "payment") if not config.get("policies", {}).get(k)]
    if missing or not config.get("postal_code"):
        raise ebay.EbayError(f"config.json needs postal_code and policies for: {', '.join(missing) or '-'}")
    return config


def problems(listing: dict) -> list[str]:
    out = []
    for field in ("sku", "title", "description", "category_id", "condition_id", "price"):
        if not listing.get(field):
            out.append(f"missing {field}")
    pkg = listing.get("package") or {}
    if not (pkg.get("weight_lb") or pkg.get("weight_oz")):
        out.append("missing package weight (shipping is calculated from it)")
    if len(listing.get("title", "")) > MAX_TITLE:
        out.append(f"title is {len(listing['title'])} characters (eBay allows {MAX_TITLE})")
    photos = listing.get("photos", [])
    if not photos and not listing.get("photo_urls"):
        out.append("no photos")
    if len(photos) > MAX_PHOTOS:
        out.append(f"{len(photos)} photos (eBay allows {MAX_PHOTOS})")
    return out


def ensure_photos(listing: dict, base: Path) -> list[str]:
    """Upload photos once and remember their eBay URLs in the listing file."""
    if listing.get("photo_urls") and len(listing["photo_urls"]) == len(listing.get("photos", [])):
        return listing["photo_urls"]
    urls = []
    for rel in listing.get("photos", []):
        path = (base / rel).resolve()
        print(f"  uploading {path.name} ...")
        urls.append(ebay.upload_photo(path))
    listing["photo_urls"] = urls
    return urls


def run_listing(path: Path, *, live: bool) -> None:
    listing = json.loads(path.read_text())
    print(f"{path}: {listing.get('title', '(no title)')}")
    if listing.get("item_id"):
        print(f"  already listed as item {listing['item_id']}, skipping")
        return
    issues = problems(listing)
    if issues:
        print("  not sent: " + "; ".join(issues))
        return
    config = load_config()
    urls = ensure_photos(listing, path.parent)
    path.write_text(json.dumps(listing, indent=2) + "\n")
    result = ebay.list_item(listing, config, urls, live=live)
    for w in result["warnings"]:
        print(f"  eBay warning: {w}")
    if live:
        listing["item_id"] = result["item_id"]
        listing["status"] = "scheduled" if listing.get("schedule_time") else "listed"
        path.write_text(json.dumps(listing, indent=2) + "\n")
        if listing.get("schedule_time"):
            print(f"  SCHEDULED for {listing['schedule_time']} (UTC): https://www.ebay.com/itm/{result['item_id']}")
        else:
            print(f"  LIVE: https://www.ebay.com/itm/{result['item_id']}")
        promote_listings([path], config)
    else:
        listing["status"] = "checked"
        path.write_text(json.dumps(listing, indent=2) + "\n")
        print(f"  eBay accepted it (listing fee ${result['listing_fee']:.2f}). Not live yet.")


def promote_listings(paths: list[Path], config: dict) -> None:
    rate = float(config["ad_rate"])
    listings = {p: json.loads(p.read_text()) for p in paths}
    live = {p: l for p, l in listings.items() if l.get("item_id")}
    for p in listings.keys() - live.keys():
        print(f"{p}: not listed yet, not promoted")
    if not live:
        return
    results = ebay.promote([l["item_id"] for l in live.values()], rate)
    for p, l in live.items():
        res = results.get(l["item_id"], "no answer from eBay")
        if res == "ok":
            l["ad_rate"] = rate
            p.write_text(json.dumps(l, indent=2) + "\n")
            print(f"  promoted at {rate:g}%: {l['title']}")
        else:
            print(f"  NOT promoted ({res}): {l['title']}")


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    try:
        if cmd == "auth-url":
            print(ebay.consent_url())
        elif cmd == "auth-finish":
            ebay.exchange_code(args[0])
            print("Signed in to eBay.")
        elif cmd == "policies":
            ebay.opt_in_to_business_policies()
            for kind, items in ebay.list_policies().items():
                print(f"{kind}:")
                for p in items:
                    pid = p.get("fulfillmentPolicyId") or p.get("returnPolicyId") or p.get("paymentPolicyId")
                    print(f"  {pid}  {p['name']}  {p.get('description', '')}")
                if not items:
                    print("  (none)")
        elif cmd == "categories":
            for c in ebay.category_suggestions(" ".join(args)):
                print(f"{c['id']:>8}  {c['path']} > {c['name']}")
        elif cmd == "aspects":
            print(json.dumps(ebay.item_aspects(args[0]), indent=2))
        elif cmd == "conditions":
            for c in ebay.item_conditions(args[0]):
                print(f"{c['id']:>6}  {c['name']}")
        elif cmd == "comp":
            from . import comp
            comp.run(args)
        elif cmd == "sales":
            from . import sales
            sales.run(args)
        elif cmd == "stale":
            from . import stale
            stale.run(apply="--apply" in args)
        elif cmd == "promote":
            promote_listings([Path(p) for p in args], load_config())
        elif cmd == "photos":
            for p in args:
                path = Path(p)
                listing = json.loads(path.read_text())
                if not listing.get("item_id"):
                    print(f"{path}: not listed yet, skipping")
                    continue
                print(f"{path}: {listing['title']}")
                listing.pop("photo_urls", None)
                urls = ensure_photos(listing, path.parent)
                path.write_text(json.dumps(listing, indent=2) + "\n")
                for w in ebay.replace_photos(listing["item_id"], urls):
                    print(f"  eBay warning: {w}")
                print(f"  photos replaced: https://www.ebay.com/itm/{listing['item_id']}")
        elif cmd in ("check", "post"):
            for p in args:
                run_listing(Path(p), live=(cmd == "post"))
        else:
            print(f"Unknown command {cmd!r}\n{__doc__}")
            return 2
    except ebay.EbayError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0
