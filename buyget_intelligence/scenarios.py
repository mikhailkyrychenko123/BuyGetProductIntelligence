"""Deterministic scenario matching against approved product catalogs."""

import re

US_GIFTS = "rakuten:44432"
CA_GIFTS = "rakuten:54021"
CATALOG_FEATURES = {
    "rakuten:54182": ("shelf", ""),
    "rakuten:54276": ("wall panel", ""),
    "rakuten:54390": ("watch", ""),
}
SCENARIOS = {
    "movie-night": ("Plan a movie night", {US_GIFTS: ("cinema", "regal", "amc")}),
    "pizza-night": ("Find something for pizza night", {US_GIFTS: ("pizza",), CA_GIFTS: ("pizza",)}),
    "coffee-break": ("Build a coffee-break gift", {US_GIFTS: ("coffee", "starbucks")}),
    "book-lover": ("Find a gift for a book lover", {US_GIFTS: ("book", "barnes")}),
    "spa-day": ("Plan a spa-day gift", {US_GIFTS: ("spa", "massage")}),
    "dinner-out": ("Find a gift for dinner out", {US_GIFTS: ("restaurant", "cheesecake", "outback"), CA_GIFTS: ("restaurant",)}),
    "grocery-run": ("Help with the grocery run", {US_GIFTS: ("grocery", "kroger", "whole foods")}),
    "gift-choice": ("Let them choose their own gift", {US_GIFTS: ("retail therapy choice", "one4all", "choice gift", "happy gift", "choice egift")}),
    "dry-party": ("Host an alcohol-free evening", {"rakuten:54013": ("gaba",)}),
    "shelf-upgrade": ("Give the wall a shelf upgrade", {"rakuten:54182": ("shelf",), "rakuten:54276": ("shelf",)}),
    "weekend-renovation": ("Plan a weekend wall makeover", {"rakuten:54276": ("wall panel", "dado rail")}),
    "milestone-gift": ("Celebrate a milestone with jewelry", {"rakuten:54389": ("necklace",), "rakuten:54390": ("necklace", "watch")}),
    "cozy-night": ("Build a cozy night-in gift", {
        US_GIFTS: ("cinema", "pizza", "coffee"), CA_GIFTS: ("pizza",),
        "rakuten:54013": ("gaba",), "rakuten:54389": ("mug", "tea light"),
    }),
    "new-home": ("Put together a new-home gift", {
        US_GIFTS: ("lowe",), CA_GIFTS: ("home depot",), "rakuten:54182": ("shelf",),
        "rakuten:54276": ("wall panel",), "rakuten:54390": ("vase",),
    }),
}


def gift_group(title):
    """Only normalize card-format suffixes; keep different products separate."""
    cleaned = re.sub(r"\bGiftcards\s*\.\s*(?:com|ca)\s*$", "", title, flags=re.I).strip(" -")
    cleaned = re.sub(r"\.\s+(com|ca)\b", r".\1", cleaned, flags=re.I)
    return re.sub(r"\s+(?:e\s*gift(?:\s+card)?|digital\s+gift\s+card|gift\s+card)\s*$", "", cleaned, flags=re.I).strip() or cleaned


def redemption_details(market, title, brand, description):
    named_brands = re.search(r"(?:one or more of these brands|participating merchants):\s*(.+?)(?:\.(?:\s+[A-Z]|$)|$)",
                             description, flags=re.I)
    retailers = [name.strip() for name in named_brands[1].split(",") if name.strip()] if named_brands else []
    source = ""
    if market == "United States" and title.casefold() == "retail therapy choice":
        source = "https://wakefern.giftcards.com/product/oneall-retail-therapy-gift-card"
    return {"market": market, "brand": brand, "description": description[:400], "retailers": retailers[:20],
            "terms_url": source}
