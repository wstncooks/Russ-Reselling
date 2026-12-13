"""eBay API access: sign-in (OAuth), business policies, categories, photo upload, listing.

Listings are created with eBay's Trading API (AddFixedPriceItem) rather than the
Inventory API. Listings made through the Inventory API are "inventory-managed",
and other tools (Seller Hub's editor, cross-listers such as Flyp) may not be able
to revise or end them. Trading API listings behave like ones made on ebay.com.
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

import requests

API = "https://api.ebay.com"
AUTH = "https://auth.ebay.com/oauth2/authorize"
TRADING = f"{API}/ws/api.dll"
MEDIA_API = "https://apim.ebay.com"
TRADING_COMPAT = "1349"
MARKETPLACE = "EBAY_US"
NS = {"e": "urn:ebay:apis:eBLBaseComponents"}

SCOPES = [
    "https://api.ebay.com/oauth/api_scope",
    "https://api.ebay.com/oauth/api_scope/sell.inventory",
    "https://api.ebay.com/oauth/api_scope/sell.account",
    "https://api.ebay.com/oauth/api_scope/sell.marketing",
]

TOKEN_FILE = Path(os.environ.get("RESELLER_HOME", Path.home() / ".config" / "russ-reselling")) / "ebay-token.json"
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class EbayError(RuntimeError):
    pass


# ---------------------------------------------------------------- settings

def _load_env_file() -> None:
    """Read KEY=value lines from the repo's .env (never committed) into os.environ."""
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def setting(name: str) -> str:
    _load_env_file()
    value = os.environ.get(name, "").strip()
    if not value:
        raise EbayError(
            f"{name} is not set. Add it as an environment variable in the cloud "
            f"environment's settings (or in a local .env file)."
        )
    return value


def _basic_auth() -> str:
    raw = f"{setting('EBAY_CLIENT_ID')}:{setting('EBAY_CLIENT_SECRET')}"
    return "Basic " + base64.b64encode(raw.encode()).decode()


# ---------------------------------------------------------------- sign-in

def consent_url() -> str:
    params = {
        "client_id": setting("EBAY_CLIENT_ID"),
        "response_type": "code",
        "redirect_uri": setting("EBAY_RUNAME"),
        "scope": " ".join(SCOPES),
        "state": uuid.uuid4().hex,
    }
    return AUTH + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def _save_token(data: dict) -> None:
    now = time.time()
    stored = _read_token() or {}
    stored["access_token"] = data["access_token"]
    stored["access_expires_at"] = now + int(data.get("expires_in", 7200)) - 120
    if "refresh_token" in data:
        stored["refresh_token"] = data["refresh_token"]
        stored["refresh_expires_at"] = now + int(data.get("refresh_token_expires_in", 0))
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps(stored, indent=2))
    TOKEN_FILE.chmod(0o600)


def _read_token() -> dict | None:
    if TOKEN_FILE.exists():
        return json.loads(TOKEN_FILE.read_text())
    return None


def exchange_code(redirected_url_or_code: str) -> None:
    """Swap the one-time code from eBay's 'accepted' page for long-lived sign-in."""
    text = redirected_url_or_code.strip()
    if "code=" in text:
        query = urllib.parse.urlparse(text).query or text.split("?", 1)[-1]
        code = urllib.parse.parse_qs(query)["code"][0]
    else:
        code = urllib.parse.unquote(text)
    resp = requests.post(
        f"{API}/identity/v1/oauth2/token",
        headers={"Authorization": _basic_auth(), "Content-Type": "application/x-www-form-urlencoded"},
        data={"grant_type": "authorization_code", "code": code, "redirect_uri": setting("EBAY_RUNAME")},
        timeout=30,
    )
    if resp.status_code != 200:
        raise EbayError(f"eBay refused the sign-in code ({resp.status_code}): {resp.text}")
    _save_token(resp.json())


def access_token() -> str:
    token = _read_token()
    if not token or "refresh_token" not in token:
        raise EbayError("Not signed in to eBay yet. Run: python -m reseller auth-url")
    if time.time() < token.get("access_expires_at", 0):
        return token["access_token"]
    resp = requests.post(
        f"{API}/identity/v1/oauth2/token",
        headers={"Authorization": _basic_auth(), "Content-Type": "application/x-www-form-urlencoded"},
        data={"grant_type": "refresh_token", "refresh_token": token["refresh_token"], "scope": " ".join(SCOPES)},
        timeout=30,
    )
    if resp.status_code != 200:
        raise EbayError(f"Could not refresh eBay sign-in ({resp.status_code}): {resp.text}")
    _save_token(resp.json())
    return resp.json()["access_token"]


# ---------------------------------------------------------------- REST helpers

def rest(method: str, path: str, **kwargs) -> dict:
    headers = kwargs.pop("headers", {})
    headers.setdefault("Authorization", f"Bearer {access_token()}")
    headers.setdefault("Content-Type", "application/json")
    headers.setdefault("X-EBAY-C-MARKETPLACE-ID", MARKETPLACE)
    resp = requests.request(method, API + path, headers=headers, timeout=60, **kwargs)
    if resp.status_code >= 400:
        raise EbayError(f"{method} {path} failed ({resp.status_code}): {resp.text}")
    return resp.json() if resp.content else {}


# ---------------------------------------------------------------- business policies

def opt_in_to_business_policies() -> None:
    programs = rest("GET", "/sell/account/v1/program/get_opted_in_programs").get("programs", [])
    if not any(p.get("programType") == "SELLING_POLICY_MANAGEMENT" for p in programs):
        rest("POST", "/sell/account/v1/program/opt_in", json={"programType": "SELLING_POLICY_MANAGEMENT"})


def list_policies() -> dict[str, list[dict]]:
    q = f"?marketplace_id={MARKETPLACE}"
    return {
        "shipping": rest("GET", "/sell/account/v1/fulfillment_policy" + q).get("fulfillmentPolicies", []),
        "return": rest("GET", "/sell/account/v1/return_policy" + q).get("returnPolicies", []),
        "payment": rest("GET", "/sell/account/v1/payment_policy" + q).get("paymentPolicies", []),
    }


# ---------------------------------------------------------------- categories

def category_suggestions(query: str) -> list[dict]:
    tree = rest("GET", f"/commerce/taxonomy/v1/get_default_category_tree_id?marketplace_id={MARKETPLACE}")
    tree_id = tree["categoryTreeId"]
    data = rest(
        "GET",
        f"/commerce/taxonomy/v1/category_tree/{tree_id}/get_category_suggestions?q={urllib.parse.quote(query)}",
    )
    out = []
    for s in data.get("categorySuggestions", []):
        cat = s["category"]
        path = " > ".join(a["categoryName"] for a in reversed(s.get("categoryTreeNodeAncestors", [])))
        out.append({"id": cat["categoryId"], "name": cat["categoryName"], "path": path})
    return out


def item_aspects(category_id: str) -> list[dict]:
    """Item specifics eBay wants for a category, required ones first."""
    tree = rest("GET", f"/commerce/taxonomy/v1/get_default_category_tree_id?marketplace_id={MARKETPLACE}")
    data = rest(
        "GET",
        f"/commerce/taxonomy/v1/category_tree/{tree['categoryTreeId']}"
        f"/get_item_aspects_for_category?category_id={category_id}",
    )
    out = []
    for a in data.get("aspects", []):
        c = a.get("aspectConstraint", {})
        out.append({
            "name": a["localizedAspectName"],
            "required": c.get("aspectRequired", False),
            "usage": c.get("aspectUsage", ""),
            "multi": c.get("itemToAspectCardinality") == "MULTI",
            "values": [v["localizedValue"] for v in a.get("aspectValues", [])[:40]],
        })
    out.sort(key=lambda a: (not a["required"], a["usage"] != "RECOMMENDED"))
    return out


def item_conditions(category_id: str) -> list[dict]:
    data = rest(
        "GET",
        f"/sell/metadata/v1/marketplace/{MARKETPLACE}/get_item_condition_policies?filter=categoryIds:%7B{category_id}%7D",
    )
    policies = data.get("itemConditionPolicies", [])
    if not policies:
        return []
    return [
        {"id": c["conditionId"], "name": c.get("conditionDescription", "")}
        for c in policies[0].get("itemConditions", [])
    ]


# ---------------------------------------------------------------- Promoted Listings

def _campaign_name(rate: float) -> str:
    return f"Russ Reselling {rate:g}%"


def ensure_campaign(rate: float) -> str:
    """Return the ID of the running cost-per-sale campaign at this ad rate, creating it if needed."""
    name = _campaign_name(rate)
    data = rest("GET", "/sell/marketing/v1/ad_campaign?campaign_status=RUNNING&limit=100")
    for c in data.get("campaigns", []):
        if c.get("campaignName") == name:
            return c["campaignId"]
    resp = requests.post(
        API + "/sell/marketing/v1/ad_campaign",
        headers={"Authorization": f"Bearer {access_token()}", "Content-Type": "application/json"},
        json={
            "campaignName": name,
            "marketplaceId": MARKETPLACE,
            "fundingStrategy": {"fundingModel": "COST_PER_SALE", "bidPercentage": f"{rate:g}"},
            "startDate": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
        timeout=60,
    )
    if resp.status_code >= 400:
        raise EbayError(f"Could not create the promoted listings campaign ({resp.status_code}): {resp.text}")
    return resp.headers["Location"].rstrip("/").split("/")[-1]


def promote(item_ids: list[str], rate: float) -> dict[str, str]:
    """Promote listings at a fixed ad rate (percent of sale). Returns {item_id: "ok" or error}."""
    campaign = ensure_campaign(rate)
    resp = requests.post(
        f"{API}/sell/marketing/v1/ad_campaign/{campaign}/bulk_create_ads_by_listing_id",
        headers={"Authorization": f"Bearer {access_token()}", "Content-Type": "application/json"},
        json={"requests": [{"listingId": i, "bidPercentage": f"{rate:g}"} for i in item_ids]},
        timeout=60,
    )
    if resp.status_code >= 400 and resp.status_code != 207:
        raise EbayError(f"Promoting listings failed ({resp.status_code}): {resp.text}")
    out = {}
    for r in resp.json().get("responses", []):
        errs = r.get("errors") or []
        # 35036 / "already exists": the listing is already in this campaign
        if not errs or any(str(e.get("errorId")) == "35036" for e in errs):
            out[r["listingId"]] = "ok"
        else:
            out[r["listingId"]] = "; ".join(e.get("message", "") for e in errs)
    return out


# ---------------------------------------------------------------- Trading API

def _trading(call: str, body_xml: str, files: dict | None = None) -> ET.Element:
    headers = {
        "X-EBAY-API-SITEID": "0",
        "X-EBAY-API-COMPATIBILITY-LEVEL": TRADING_COMPAT,
        "X-EBAY-API-CALL-NAME": call,
        "X-EBAY-API-IAF-TOKEN": access_token(),
    }
    payload = f'<?xml version="1.0" encoding="utf-8"?>\n{body_xml}'
    if files:
        boundary = "----reseller" + uuid.uuid4().hex
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="XML Payload"\r\n'
            f"Content-Type: text/xml;charset=utf-8\r\n\r\n{payload}\r\n".encode()
        ]
        for name, data in files.items():
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
                f"Content-Type: application/octet-stream\r\nContent-Transfer-Encoding: binary\r\n\r\n".encode()
                + data + b"\r\n"
            )
        parts.append(f"--{boundary}--\r\n".encode())
        data = b"".join(parts)
    else:
        headers["Content-Type"] = "text/xml"
        data = payload.encode()
    resp = requests.post(TRADING, headers=headers, data=data, timeout=120)
    root = ET.fromstring(resp.content)
    ack = root.findtext("e:Ack", namespaces=NS)
    if ack not in ("Success", "Warning"):
        errors = [
            f"{e.findtext('e:ErrorCode', namespaces=NS)}: {e.findtext('e:LongMessage', namespaces=NS)}"
            for e in root.findall("e:Errors", NS)
            if e.findtext("e:SeverityCode", namespaces=NS) == "Error"
        ]
        raise EbayError(f"{call} failed: " + "; ".join(errors or [resp.text]))
    return root


def warnings(root: ET.Element) -> list[str]:
    return [
        e.findtext("e:LongMessage", namespaces=NS) or ""
        for e in root.findall("e:Errors", NS)
        if e.findtext("e:SeverityCode", namespaces=NS) == "Warning"
    ]


def upload_photo(path: Path) -> str:
    """Upload a photo to eBay's picture hosting (Media API) and return its URL.

    eBay keeps an uploaded photo for 30 days unless a listing uses it.
    """
    resp = requests.post(
        MEDIA_API + "/commerce/media/v1_beta/image/create_image_from_file",
        headers={"Authorization": f"Bearer {access_token()}"},
        files={"image": (path.name, path.read_bytes(), "image/jpeg")},
        timeout=120,
    )
    if resp.status_code >= 400:
        raise EbayError(f"uploading {path.name} failed ({resp.status_code}): {resp.text}")
    url = resp.json().get("imageUrl")
    if not url:
        raise EbayError(f"eBay accepted {path.name} but returned no picture URL")
    return url


def _item_xml(listing: dict, config: dict, photo_urls: list[str]) -> str:
    def tag(name: str, value) -> str:
        return f"<{name}>{escape(str(value))}</{name}>" if value not in (None, "") else ""

    specifics = "".join(
        "<NameValueList>" + tag("Name", name)
        + "".join(tag("Value", v) for v in (values if isinstance(values, list) else [values]))
        + "</NameValueList>"
        for name, values in listing.get("aspects", {}).items()
    )
    pictures = "".join(tag("PictureURL", u) for u in photo_urls)
    package = ""
    pkg = listing.get("package")
    if pkg:
        total_oz = round(float(pkg.get("weight_lb", 0)) * 16 + float(pkg.get("weight_oz", 0)))
        lb, oz = divmod(total_oz, 16)
        dims = "".join(
            f'<{name} unit="in">{escape(str(pkg[key]))}</{name}>'
            for name, key in (("PackageLength", "length_in"), ("PackageWidth", "width_in"), ("PackageDepth", "depth_in"))
            if pkg.get(key)
        )
        package = (
            "<ShippingPackageDetails>"
            + f'<WeightMajor unit="lbs">{lb}</WeightMajor><WeightMinor unit="oz">{oz}</WeightMinor>'
            + dims
            + "</ShippingPackageDetails>"
        )
    policies = config["policies"]
    best_offer = ""
    if listing.get("best_offer", config.get("best_offer_default", False)):
        best_offer = "<BestOfferDetails><BestOfferEnabled>true</BestOfferEnabled></BestOfferDetails>"
    return (
        "<Item>"
        + tag("Title", listing["title"])
        + f"<Description><![CDATA[{listing['description']}]]></Description>"
        + f"<PrimaryCategory>{tag('CategoryID', listing['category_id'])}</PrimaryCategory>"
        + f'<StartPrice currencyID="USD">{float(listing["price"]):.2f}</StartPrice>'
        + tag("ConditionID", listing["condition_id"])
        + tag("ConditionDescription", listing.get("condition_description"))
        + "<Country>US</Country><Currency>USD</Currency>"
        + tag("PostalCode", config["postal_code"])
        + "<ListingDuration>GTC</ListingDuration><ListingType>FixedPriceItem</ListingType>"
        + tag("Quantity", listing.get("quantity", 1))
        + tag("SKU", listing["sku"])
        + tag("ScheduleTime", listing.get("schedule_time"))
        + (f"<PictureDetails>{pictures}</PictureDetails>" if pictures else "")
        + (f"<ItemSpecifics>{specifics}</ItemSpecifics>" if specifics else "")
        + "<SellerProfiles>"
        + f"<SellerShippingProfile>{tag('ShippingProfileID', policies['shipping'])}</SellerShippingProfile>"
        + f"<SellerReturnProfile>{tag('ReturnProfileID', policies['return'])}</SellerReturnProfile>"
        + f"<SellerPaymentProfile>{tag('PaymentProfileID', policies['payment'])}</SellerPaymentProfile>"
        + "</SellerProfiles>"
        + package
        + best_offer
        + "</Item>"
    )


def replace_photos(item_id: str, photo_urls: list[str]) -> list[str]:
    """Replace all photos on a live listing. Returns eBay's warnings."""
    pictures = "".join(f"<PictureURL>{escape(u)}</PictureURL>" for u in photo_urls)
    body = (
        '<ReviseFixedPriceItemRequest xmlns="urn:ebay:apis:eBLBaseComponents">'
        "<ErrorLanguage>en_US</ErrorLanguage><WarningLevel>High</WarningLevel>"
        f"<Item><ItemID>{escape(item_id)}</ItemID><PictureDetails>{pictures}</PictureDetails></Item>"
        "</ReviseFixedPriceItemRequest>"
    )
    return warnings(_trading("ReviseFixedPriceItem", body))


def list_item(listing: dict, config: dict, photo_urls: list[str], *, live: bool) -> dict:
    """Check a listing with eBay (live=False) or post it (live=True)."""
    call = "AddFixedPriceItem" if live else "VerifyAddFixedPriceItem"
    body = (
        f'<{call}Request xmlns="urn:ebay:apis:eBLBaseComponents">'
        "<ErrorLanguage>en_US</ErrorLanguage><WarningLevel>High</WarningLevel>"
        + _item_xml(listing, config, photo_urls)
        + f"</{call}Request>"
    )
    root = _trading(call, body)
    fees = {
        f.findtext("e:Name", namespaces=NS): float(f.findtext("e:Fee", default="0", namespaces=NS))
        for f in root.findall("e:Fees/e:Fee", NS)
    }
    return {
        "item_id": root.findtext("e:ItemID", namespaces=NS),
        "listing_fee": round(sum(v for k, v in fees.items() if k == "ListingFee"), 2),
        "warnings": warnings(root),
    }
