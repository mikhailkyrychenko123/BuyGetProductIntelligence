"""Deterministic scenario matching against approved product catalogs."""

import re
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from functools import lru_cache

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

# Labels are editorial. Inventory determines which entries are actually visible.
SCENARIOS.update({
    "party-night": ("Get ready for a party", {}),
    "weekend-trip": ("Pack for a weekend trip", {}),
    "game-night": ("Set up a game night", {}),
    "workday-kit": ("Upgrade your workday", {}),
    "everyday-style": ("Complete an everyday outfit", {}),
})

THEMES = {
    "movie-night": ("cinema", "movie theater", "movie theatre", "regal cinemas", "amc theatres", "popcorn", "projector"),
    "pizza-night": ("pizza", "pizzeria", "pizza oven", "pizza stone"),
    "coffee-break": ("coffee", "espresso", "starbucks", "coffee mug"),
    "book-lover": ("bookshop", "bookstore", "barnes & noble", "reading light", "bookshelf", "e-reader"),
    "spa-day": ("spa", "massage", "bath bomb", "bathrobe"),
    "dinner-out": ("restaurant", "cheesecake factory", "outback steakhouse", "dining gift card"),
    "grocery-run": ("grocery", "kroger", "whole foods"),
    "gift-choice": ("retail therapy choice", "one4all", "choice gift", "happy gift"),
    "dry-party": ("alcohol-free", "non-alcoholic", "mocktail"),
    "shelf-upgrade": ("shelf", "shelving", "bookcase"),
    "weekend-renovation": ("wall panel", "dado rail", "wall moulding"),
    "milestone-gift": ("necklace", "pendant", "bracelet", "wristwatch"),
    "cozy-night": ("blanket", "warm socks", "hot chocolate", "candle", "tea light"),
    "new-home": ("wall panel", "shelf", "vase", "home depot", "doormat"),
    "party-night": ("party supplies", "balloon", "party lights", "party decorations", "party game"),
    "weekend-trip": ("travel bag", "packing cube", "carry-on", "toiletry bag", "backpack", "travel pillow"),
    "game-night": ("board game", "card game", "party game", "gaming headset"),
    "workday-kit": ("desk lamp", "laptop stand", "notebook", "desk organizer", "keyboard"),
    "everyday-style": ("beanie", "crew socks", "crossbody bag", "scarf", "baseball cap"),
}

PRODUCT_CONTEXT = {
    "movie-night": ("hoodie", "blanket", "sofa", "projector", "television"),
    "pizza-night": ("pizza", "oven", "kitchen", "cookware"),
    "party-night": ("dress", "party", "speaker", "decorations"),
    "everyday-style": ("hoodie", "shirt", "jacket", "jeans", "sneakers"),
    "cozy-night": ("hoodie", "pajamas", "blanket", "slippers"),
    "weekend-trip": ("jacket", "backpack", "travel", "luggage"),
}

EXTRA_THEMES = {
    "birthday-party": ("Birthday celebration", ("birthday card", "birthday candles", "birthday cake", "birthday banner")),
    "date-night": ("Date night", ("date night", "dinner gift card", "romantic dinner", "scented candle")),
    "anniversary": ("Anniversary gift", ("anniversary card", "anniversary gift", "flower bouquet", "pendant necklace")),
    "housewarming": ("Housewarming gift", ("housewarming", "serving board", "doormat", "indoor planter")),
    "wedding-guest": ("Wedding guest essentials", ("wedding guest", "clutch bag", "dress shoes", "wedding card")),
    "baby-shower": ("Baby shower", ("baby shower", "muslin swaddle", "baby blanket", "newborn gift")),
    "graduation": ("Graduation gift", ("graduation card", "graduation gift", "portfolio folder", "fountain pen")),
    "picnic": ("Picnic in the park", ("picnic basket", "picnic blanket", "cooler bag", "reusable cutlery")),
    "barbecue": ("Backyard barbecue", ("barbecue", "grill tongs", "grill thermometer", "bbq rub")),
    "brunch": ("Weekend brunch", ("brunch", "waffle maker", "pancake mix", "breakfast tray")),
    "baking-day": ("Baking day", ("baking tray", "rolling pin", "cake tin", "mixing bowl")),
    "tea-time": ("Tea time", ("teapot", "loose leaf tea", "tea infuser", "tea sampler")),
    "taco-night": ("Taco night", ("taco", "tortilla press", "salsa gift set", "taco seasoning")),
    "pasta-night": ("Pasta night", ("pasta maker", "pasta bowl", "pasta sauce", "pasta gift set")),
    "meal-prep": ("Weekly meal prep", ("meal prep", "food storage container", "lunch box", "kitchen scale")),
    "home-workout": ("Home workout", ("exercise mat", "resistance band", "dumbbell", "jump rope")),
    "yoga-session": ("Yoga session", ("yoga mat", "yoga block", "yoga strap", "meditation cushion")),
    "morning-run": ("Morning run", ("running belt", "running socks", "running shoes", "hydration vest")),
    "hiking-day": ("Day hike", ("hiking boots", "trekking poles", "hiking backpack", "trail socks")),
    "camping-trip": ("Camping weekend", ("camping tent", "camping lantern", "sleeping bag", "camping stove")),
    "beach-day": ("Beach day", ("beach towel", "beach umbrella", "beach bag", "swimwear")),
    "rainy-day": ("Rainy day kit", ("umbrella", "rain jacket", "rain boots", "waterproof backpack")),
    "winter-layers": ("Winter layering", ("thermal socks", "thermal base layer", "winter gloves", "wool scarf")),
    "road-trip": ("Road trip", ("car phone mount", "travel mug", "car organizer", "portable charger")),
    "back-to-school": ("Back to school", ("school backpack", "pencil case", "school supplies", "lunch bag")),
    "study-session": ("Study session", ("desk lamp", "flash cards", "study planner", "noise cancelling headphones")),
    "home-office": ("Home office refresh", ("monitor stand", "ergonomic mouse", "desk mat", "office chair")),
    "craft-night": ("Craft night", ("craft kit", "watercolor set", "knitting kit", "embroidery kit")),
    "garden-weekend": ("Weekend in the garden", ("gardening gloves", "watering can", "garden tool", "seed starter")),
    "pet-welcome": ("Welcome a new pet", ("pet bed", "dog leash", "cat toy", "pet bowl")),
    "photo-walk": ("Photo walk", ("camera strap", "camera bag", "lens cloth", "camera tripod")),
}

for key, (label, terms) in EXTRA_THEMES.items():
    SCENARIOS[key] = (label, {})
    THEMES[key] = terms

DEFAULT_OCCASIONS = (
    "movie-night", "pizza-night", "party-night", "coffee-break", "cozy-night", "weekend-trip",
    "gift-choice", "game-night", "dinner-out", "everyday-style", "new-home", "birthday-party",
    "book-lover", "spa-day",
)
MAX_OCCASIONS = 14


def folded(value):
    return " ".join(re.findall(r"[^\W_]+", (value or "").casefold()))


def scenario_terms(key, merchant, custom=None):
    if custom and key in custom:
        return custom[key][1]
    overrides = SCENARIOS[key][1].get(merchant, ())
    return tuple(dict.fromkeys((*overrides, *THEMES[key])))


def catalog_stamp(path):
    stamps = []
    for filename in (path, path.with_name(path.name + "-wal")):
        try:
            stat = filename.stat()
            stamps.append((stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            stamps.append((0, 0))
    return tuple(stamps)


@lru_cache(maxsize=48)
def available_scenarios(path, merchants, stamp, bucket, custom_entries=()):
    """Scan eligible inventory once per catalog revision or five-minute window."""
    custom = dict(custom_entries)
    keys = (*SCENARIOS, *custom)
    terms = {folded(term) for key in keys for merchant in merchants
             for term in scenario_terms(key, merchant, custom)}
    if not terms:
        return {}
    pattern = re.compile(r"(?<!\w)(?=(" + "|".join(map(re.escape, sorted(terms, key=lambda term: (-len(term), term))))
                         + r")(?!\w))")
    counts = defaultdict(lambda: defaultdict(int))
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        for merchant in merchants:
            by_term = defaultdict(set)
            for key in keys:
                for term in scenario_terms(key, merchant, custom):
                    by_term[folded(term)].add(key)
            network, mid = merchant.split(":", 1)
            rows = db.execute("""SELECT DISTINCT s.title,s.category FROM storefront s JOIN active_partners p
                ON p.network=s.network AND p.merchant_id=s.merchant_id AND p.advertiser_status='active'
                WHERE s.network=? AND s.merchant_id=? AND s.kind='product'
                AND lower(trim(s.availability)) NOT IN ('out-of-stock','out of stock','unavailable')
                AND (s.affiliate_url LIKE 'https://%' OR s.affiliate_url LIKE 'http://%')""", (network, mid))
            for title, category in rows:
                found = {match.group(1) for match in pattern.finditer(folded(title) + " " + folded(category))}
                if not found:
                    continue
                for key in {key for term in found for key in by_term[term]}:
                    if counts[key][merchant] < 20:
                        counts[key][merchant] += 1
    return {key: {merchant: count for merchant, count in available.items() if count}
            for key, available in counts.items() if any(available.values())}


def catalog_scenarios(path, merchants, title="", evidence=None, custom=None):
    custom = custom or {}
    available = available_scenarios(path, tuple(sorted(set(merchants))), catalog_stamp(path), int(time.time()) // 300,
                                    tuple(sorted(custom.items())))
    words = set(folded(title).split())
    evidence = evidence or {}
    def learned_score(key):
        impressions, saves = evidence.get(key, (0, 0))
        if impressions < 30 or saves < 5:
            return 0
        return min(2, 6 * min(impressions, saves) / (impressions + 20))

    ranked = sorted(available, key=lambda key: (
        -(3 * len(words.intersection(PRODUCT_CONTEXT.get(key, ()))) + learned_score(key)), -len(available[key]),
        -sum(available[key].values()), key,
    ))
    return [{"id": key, "label": (custom[key] if key in custom else SCENARIOS[key])[0]} for key in ranked], available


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
