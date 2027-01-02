# Listing rules

Preferences from the seller. Follow these whenever writing or pricing a listing.

## Pricing
- Price from **sold** prices, not asking prices. Competitive, but don't leave easy money on the table.
- Say which prices came from real sales and which are estimates from asking prices.
- **Target: a bit under typical sold value so it sells fast, but not cheap.** Aim for roughly
  10–20% below the middle of real sold prices for the same item and condition. Don't price at
  the bottom of the sold range, and never below it.
- When sold data is thin, anchor on the **best close match that actually sold**, not on the
  cheapest comparables, and don't discount extra just because the evidence is weak.
- **Vintage pieces** (60s–90s, Talon/Scovill zips, made-in-USA or made-in-England tags,
  workwear, military, single-stitch tees) sell to collectors who snap up underpriced items.
  Price them toward the middle of the sold range and rely on Best Offer to negotiate down.
  (Example: an unlabeled 60s–70s olive Talon-zip jacket listed at $39.99 sold within minutes;
  a close match had sold for $95, so ~$75 would have been right.)
- If an item sells within minutes or hours of listing, it was probably underpriced. Note it
  and price similar items higher next time.

## Brand / keyword rules
- **Levi's 501**: put "XX" in the title (e.g. "Levi's 501 XX"). Buyers search for it.
- **Dickies pants**: style them as **Y2K / baggy / skater**, not workwear. Use words like
  "Baggy", "Y2K", "Skater" in the title, Fit = Baggy, and a streetwear-leaning description.
  Leave "Work"/"Workwear" out of the title.

## Photos
- Make sure every photo is upright and crop out clutter around the item.

## Promoted Listings
- Promote every listing at **2.1%** (Promoted Listings Standard, cost per sale).
  `post` does this automatically; `python -m reseller promote listings/*.json` catches up any missed.

## Measurements from photos
- The tape is laid either pit to pit or top to bottom. The number where the garment edge meets the tape is the measurement. Don't worry about where the tape starts; read the end value and include it.

## Stale listings (weekly routine: `python -m reseller stale --apply`)
- Every active listing is promoted: 2.1% under 60 days, 4% at 60+ days. Rates are never lowered.
- 60+ days with no price change in 30 days: drop 10% (to .99), floor 70% of the first price seen, skip under $5.
- Listings in `state/stale.json` "exclude" are never dropped. Listings at the floor are reported for a manual end/relist decision.

## Posting

- Always show the drafts to Russ and get an explicit "post" before posting anything live or scheduling it, even when the request says to post or schedule.
