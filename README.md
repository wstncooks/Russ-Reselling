# Russ Reselling

Turns photos of in-person inventory into eBay listings. Flyp then imports them from
eBay and cross-lists them.

## Flow

1. **Photos**: one folder per item in Google Drive under
   `Reselling Inventory/1 - To List/`.
2. **Write**: Claude looks at the photos and writes a listing file in `listings/`
   (title, description, category, condition, item specifics, price).
3. **Review**: you approve or change each listing.
4. **Check**: `python -m reseller check listings/<item>.json` uploads the photos and has
   eBay validate the listing. Nothing goes live.
5. **Post**: `python -m reseller post listings/<item>.json` puts it live on eBay.
   The item's Drive folder then moves to `2 - Listed`.
6. **Flyp**: import from eBay and cross-list.

Listings are made with eBay's Trading API, so they behave like listings made on
ebay.com and can be edited in Seller Hub or ended by a cross-lister.

## One-time setup

Settings (never commit these; put them in the cloud environment's variables or a
local `.env`):

| Variable | Where it comes from |
|---|---|
| `EBAY_CLIENT_ID` | developer.ebay.com → Application Keysets → Production **App ID** |
| `EBAY_CLIENT_SECRET` | the same keyset's **Cert ID** |
| `EBAY_RUNAME` | User Tokens → your eBay Redirect URL name (`...-PRD-...`) |

Then:

```bash
python -m reseller auth-url        # open the link, approve, copy the address you land on
python -m reseller auth-finish '<that address>'
python -m reseller policies        # shows your shipping/return/payment policy IDs
cp config.example.json config.json # fill in postal code and policy IDs
```

Instead of `config.json`, the postal code and policy IDs can be environment variables
(`EBAY_POSTAL_CODE`, `EBAY_SHIPPING_POLICY_ID`, `EBAY_RETURN_POLICY_ID`,
`EBAY_PAYMENT_POLICY_ID`), which survive between cloud sessions.

Sign-in is saved in `~/.config/russ-reselling/ebay-token.json`, outside the repository.

## Listing file

See `listings/example.json`. Shipping is calculated, so every listing needs its
packed weight in `package` (`weight_lb` and `weight_oz`). Box size in inches
(`length_in`, `width_in`, `depth_in`) is optional but makes the buyer's quote more
accurate. Useful helpers while writing one:

```bash
python -m reseller categories "nike running jacket"
python -m reseller aspects 57988
python -m reseller conditions 57988
```
