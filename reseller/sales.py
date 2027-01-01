"""Your own sell-through: what sells, how fast, by brand.

python -m reseller sales            refresh sales history from eBay and print the brand report

eBay only hands back the last 90 days of orders, so each run merges new sales into
state/sales.json (committed) and the history grows over time.

Sell-through for a brand = units sold in the last 90 days / (sold + currently active).
"""

from __future__ import annotations

import json
import re
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import ebay
from .stale import X, _t, active_listings

ROOT = Path(__file__).resolve().parent.parent
SALES_FILE = ROOT / "state" / "sales.json"
WINDOW_DAYS = 90

# Brands to recognise in titles. Brands from your own listing files are added automatically.
KNOWN = """Levi's|Levis|Wrangler|Carhartt|Patagonia|The North Face|North Face|Columbia|Pendleton|Woolrich|Filson|
Nike|Adidas|Reebok|Puma|Under Armour|Lululemon|Vuori|prAna|Kuhl|Kühl|Arc'teryx|Marmot|REI|L.L. Bean|LL Bean|Eddie Bauer|
Ralph Lauren|Polo Ralph Lauren|Tommy Hilfiger|Nautica|Lands' End|Lands End|J.Crew|Gap|Old Navy|Banana Republic|Abercrombie|American Eagle|
Hollister|Buckle|BKE|Miss Me|Rock Revival|Silver Jeans|Ariat|Cinch|Roper|Panhandle Slim|Rock & Roll|Dickies|Ben Davis|
Harley-Davidson|Harley Davidson|Disney|Marvel|Nintendo|Vans|Converse|Dr. Martens|Timberland|Red Wing|Birkenstock|
Peter Millar|Johnnie-O|Vineyard Vines|Travis Mathew|Robert Graham|Tommy Bahama|Brooks Brothers|Orvis|Cabela's|Mossy Oak|
Realtree|Duluth|Ed Hardy|Affliction|Champion|Starter|Russell|Stussy|Supreme|Hurley|Quiksilver|Billabong|Volcom|O'Neill|
Fly Racing|Fox Racing|BILT|Oakley|Costa|Jason Wu|Juicy Couture|Free People|Anthropologie|Madewell|Uniqlo|Rodd & Gunn|
Third Rail|Scully|Dixxon|Upcountry|Corral West|Idaho|Dravus|Duck Head|Chaps|Bass Pro|Filson|Stetson|Resistol""".replace("\n", "")


def _brand_patterns() -> list[tuple[str, re.Pattern]]:
    names = {n.strip() for n in KNOWN.split("|") if n.strip()}
    for f in (ROOT / "listings").glob("*.json"):
        try:
            b = json.loads(f.read_text()).get("aspects", {}).get("Brand", [None])[0]
        except Exception:
            b = None
        if b and b.lower() not in ("unbranded", "vintage"):
            names.add(b)
    canon = {"levis": "Levi's", "north face": "The North Face", "kühl": "Kuhl", "ll bean": "L.L. Bean",
             "lands end": "Lands' End", "harley davidson": "Harley-Davidson", "polo": "Ralph Lauren", "bke": "Buckle",
             "polo ralph lauren": "Ralph Lauren", "us air force": "US Military", "us army": "US Military",
             "rock & roll denim": "Rock & Roll Cowboy", "rock & roll": "Rock & Roll Cowboy"}
    pats = []
    for n in sorted(names, key=len, reverse=True):
        label = canon.get(n.lower(), n)
        pats.append((label, re.compile(r"(?<![A-Za-z])" + re.escape(n) + r"(?![A-Za-z])", re.I)))
    return pats


_PATS: list | None = None


def brand_of(title: str) -> str:
    global _PATS
    if _PATS is None:
        _PATS = _brand_patterns()
    for label, p in _PATS:
        if p.search(title):
            return label
    return "(other)"


TYPES = [
    ("Emblems & car parts", r"emblem|hood ornament|nameplate|script|badge|hubcap|body by fisher"),
    ("Trading cards", r"\bcard\b|\brc\b|rookie|topps|donruss|panini|upper deck|fleer|prizm"),
    ("Jeans", r"jeans|\b50[15]\b|\b55[09]\b|denim pant|bootcut|boot cut|straight leg"),
    ("Pants & shorts", r"pants|shorts|chino|trouser|joggers|cargo"),
    ("Jackets & coats", r"jacket|coat|parka|anorak|windbreaker|vest|shell|bomber"),
    ("Sweatshirts & hoodies", r"hoodie|sweatshirt|crewneck|quarter zip|1/4 zip|pullover|fleece"),
    ("Sweaters", r"sweater|cardigan|knit"),
    ("Button-up shirts", r"button|pearl snap|snap shirt|flannel|western shirt|dress shirt"),
    ("Tees & polos", r"t-shirt|tee\b|polo|jersey|thermal|long sleeve|shirt"),
    ("Shoes & boots", r"shoe|sneaker|boot|cleat|sandal"),
    ("Hats & bags", r"\bhat\b|\bcap\b|beanie|bag|backpack|wallet"),
    ("Toys & games", r"toy|lego|nintendo|playstation|xbox|game|plush|funko"),
]
_TYPE_PATS = [(n, re.compile(p, re.I)) for n, p in TYPES]


def type_of(title: str) -> str:
    for n, p in _TYPE_PATS:
        if p.search(title):
            return n
    return "(other)"


def _load() -> dict:
    if SALES_FILE.exists():
        return json.loads(SALES_FILE.read_text())
    return {"sales": {}}


def _start_time(item_id: str) -> str | None:
    try:
        r = ebay._trading("GetItem", f"<GetItemRequest {X}><ItemID>{item_id}</ItemID>"
                                     f"<OutputSelector>ListingDetails</OutputSelector></GetItemRequest>")
        return _t(r, "StartTime")
    except Exception:
        return None


def refresh() -> dict:
    data = _load()
    sales = data["sales"]
    now = datetime.now(timezone.utc)
    frm = (now - timedelta(days=WINDOW_DAYS - 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    to = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    page = 1
    while True:
        r = ebay._trading("GetOrders", f"<GetOrdersRequest {X}><CreateTimeFrom>{frm}</CreateTimeFrom>"
                          f"<CreateTimeTo>{to}</CreateTimeTo><OrderRole>Seller</OrderRole><Pagination>"
                          f"<EntriesPerPage>100</EntriesPerPage><PageNumber>{page}</PageNumber></Pagination></GetOrdersRequest>")
        for o in (e for e in r.iter() if e.tag.endswith("}Order")):
            if (_t(o, "OrderStatus") or "") in ("Cancelled", "Inactive"):
                continue
            created = _t(o, "CreatedTime")
            for tx in (e for e in o.iter() if e.tag.endswith("}Transaction")):
                iid = _t(tx, "ItemID")
                key = f"{iid}:{_t(tx, 'TransactionID')}"
                if key in sales:
                    continue
                sales[key] = {"item_id": iid, "title": _t(tx, "Title") or "", "sold": created,
                              "price": float(_t(tx, "TransactionPrice") or 0),
                              "qty": int(_t(tx, "QuantityPurchased") or 1), "listed": None}
        if page >= int(_t(r, "TotalNumberOfPages") or 1):
            break
        page += 1
    need = sorted({s["item_id"] for s in sales.values() if not s.get("listed")})
    with ThreadPoolExecutor(8) as ex:
        starts = dict(zip(need, ex.map(_start_time, need)))
    for s in sales.values():
        if not s.get("listed") and starts.get(s["item_id"]):
            s["listed"] = starts[s["item_id"]]
    data["updated"] = now.isoformat()
    SALES_FILE.parent.mkdir(exist_ok=True)
    SALES_FILE.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    return data


def _days(a: str, b: str) -> float:
    f = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
    return max((f(b) - f(a)).total_seconds() / 86400, 0)


def brand_stats(data: dict | None = None, active: list[dict] | None = None, key=None) -> dict[str, dict]:
    key = key or brand_of
    data = data or _load()
    active = active if active is not None else active_listings()
    cutoff = datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)
    st: dict[str, dict] = {}
    for s in data["sales"].values():
        b = st.setdefault(key(s["title"]), {"sold90": 0, "sold_all": 0, "active": 0, "days": [], "prices": []})
        b["sold_all"] += s["qty"]
        if datetime.fromisoformat(s["sold"].replace("Z", "+00:00")) >= cutoff:
            b["sold90"] += s["qty"]
        if s.get("listed"):
            b["days"].append(_days(s["listed"], s["sold"]))
        b["prices"].append(s["price"])
    for a in active:
        st.setdefault(key(a["title"]), {"sold90": 0, "sold_all": 0, "active": 0, "days": [], "prices": []})["active"] += 1
    for b in st.values():
        tot = b["sold90"] + b["active"]
        b["str"] = b["sold90"] / tot if tot else 0
        b["median_days"] = round(statistics.median(b["days"])) if b["days"] else None
        b["avg_price"] = round(statistics.mean(b["prices"]), 2) if b["prices"] else None
    return st


def _table(title: str, st: dict) -> None:
    print(f"{title:<22}{'sold90':>7}{'active':>7}{'STR':>6}{'days':>6}{'avg $':>8}")
    rows = sorted(st.items(), key=lambda kv: (-(kv[1]["sold90"]), -kv[1]["str"]))
    for name, b in rows:
        if b["sold90"] == 0 and b["active"] < 3:
            continue
        d = "" if b["median_days"] is None else str(b["median_days"])
        p = "" if b["avg_price"] is None else f"{b['avg_price']:.2f}"
        print(f"{name[:21]:<22}{b['sold90']:>7}{b['active']:>7}{b['str']:>6.0%}{d:>6}{p:>8}")
    print()


def save_summary(data: dict, active: list[dict]) -> dict:
    """Cache brand and type stats so comp can use them without calling eBay again."""
    summ = {"updated": data.get("updated"),
            "brands": {k: {x: v[x] for x in ("sold90", "active", "str", "median_days", "avg_price")}
                       for k, v in brand_stats(data, active).items()},
            "types": {k: {x: v[x] for x in ("sold90", "active", "str", "median_days", "avg_price")}
                      for k, v in brand_stats(data, active, key=type_of).items()}}
    (ROOT / "state" / "sell_through.json").write_text(json.dumps(summ, indent=1, sort_keys=True) + "\n")
    return summ


def run(args: list[str]) -> None:
    data = refresh()
    active = active_listings()
    save_summary(data, active)
    st = brand_stats(data, active)
    allsold = sum(b["sold90"] for b in st.values())
    print(f"{len(data['sales'])} sales on file; {allsold} sold in the last {WINDOW_DAYS} days; {len(active)} active listings")
    print(f"overall sell-through: {allsold / (allsold + len(active)):.0%}\n")
    _table("brand", st)
    _table("type", brand_stats(data, active, key=type_of))
