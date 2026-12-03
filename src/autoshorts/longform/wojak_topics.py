"""Wojak long-form cultural parody topic catalogs & procedural joke engine.

Modeled after viral SapX country meme parodies (16:9 landscape, 2.5-3.0 minutes,
25-35 countries, 4.0-4.5 seconds per country, mandatory 3.5s Parody Disclaimer).
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_JOKES_DIR = Path(__file__).parent / "data" / "wojak_jokes"


def _load_jokes(name: str) -> dict[str, dict[str, Any]]:
    """Load a per-country joke table from ``data/wojak_jokes/<name>.json``."""
    with (_JOKES_DIR / f"{name}.json").open(encoding="utf-8") as fh:
        data: dict[str, dict[str, Any]] = json.load(fh)
    return data


# ==============================================================================
# Mandatory Parody Video Constraints & Disclaimer
# ==============================================================================

MANDATORY_DISCLAIMER_HEADING: str = "⚠️ PARODY DISCLAIMER"
MANDATORY_DISCLAIMER_BODY: str = (
    "This video is a satirical comedy parody for entertainment purposes only. "
    "Regional stereotypes, cultural habits, and healthcare depictions are exaggerated "
    "satire. Nothing in this video should be taken seriously. Enjoy the memes!"
)
DISCLAIMER_DURATION_SECONDS: float = 3.5

# Pacing & Video Format Constraints
LANDSCAPE_WIDTH: int = 1920
LANDSCAPE_HEIGHT: int = 1080
ASPECT_RATIO: str = "16:9"

MIN_COUNTRIES_PER_VIDEO: int = 25
MAX_COUNTRIES_PER_VIDEO: int = 35
DEFAULT_COUNTRIES_PER_VIDEO: int = 33

MIN_COUNTRY_DURATION: float = 4.0
MAX_COUNTRY_DURATION: float = 4.5
DEFAULT_COUNTRY_DURATION: float = 4.5

MIN_TOTAL_DURATION: float = 150.0  # 2.5 minutes
MAX_TOTAL_DURATION: float = 180.0  # 3.0 minutes
MAX_PUNCHLINE_CHARS: int = 120  # Wojak Explainer on-screen punchline brevity limit


@dataclass(frozen=True)
class CountryMeta:
    """Metadata for country cards in Wojak longform videos."""

    name: str
    country_code: str
    heading: str
    demonym: str
    default_expression: str = "neutral"
    default_prop: str = "none"
    default_attire: str = "shirt"
    default_race: str = "fair"
    cultural_traits: tuple[str, ...] = field(default_factory=tuple)


# Catalog of 40 well-recognized countries with codes, headings, and character defaults
COUNTRY_CATALOG: dict[str, CountryMeta] = {
    "USA": CountryMeta(
        name="United States",
        country_code="US",
        heading="USA",
        demonym="American",
        default_expression="shocked",
        default_prop="bill",
        default_attire="jacket",
        default_race="fair",
        cultural_traits=("expensive bills", "lawsuits", "tipping", "giant cars", "fast food"),
    ),
    "UK": CountryMeta(
        name="United Kingdom",
        country_code="GB",
        heading="UK",
        demonym="British",
        default_expression="tired",
        default_prop="tea_cup",
        default_attire="jacket",
        default_race="fair",
        cultural_traits=("queueing", "weather complaints", "apologizing", "tea", "understatement"),
    ),
    "Sweden": CountryMeta(
        name="Sweden",
        country_code="SE",
        heading="Sweden",
        demonym="Swedish",
        default_expression="neutral",
        default_prop="coffee_cup",
        default_attire="shirt",
        default_race="pale",
        cultural_traits=("fika", "flatpack furniture", "personal space", "queues", "lagom"),
    ),
    "India": CountryMeta(
        name="India",
        country_code="IN",
        heading="India",
        demonym="Indian",
        default_expression="smug",
        default_prop="phone",
        default_attire="shirt",
        default_race="brown",
        cultural_traits=("bargaining", "jugaad", "parental pressure", "spices", "engineers"),
    ),
    "South Korea": CountryMeta(
        name="South Korea",
        country_code="KR",
        heading="South Korea",
        demonym="South Korean",
        default_expression="smug",
        default_prop="phone",
        default_attire="jacket",
        default_race="light",
        cultural_traits=("hagwons", "plastic surgery", "iced americano", "k-pop", "5g"),
    ),
    "Portugal": CountryMeta(
        name="Portugal",
        country_code="PT",
        heading="Portugal",
        demonym="Portuguese",
        default_expression="tired",
        default_prop="pastry",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=("pastel de nata", "bacalhau", "saudade", "trams", "patience"),
    ),
    "Italy": CountryMeta(
        name="Italy",
        country_code="IT",
        heading="Italy",
        demonym="Italian",
        default_expression="happy",
        default_prop="pasta_pot",
        default_attire="shirt",
        default_race="light",
        cultural_traits=("pasta rules", "hand gestures", "mama cooking", "espresso", "drama"),
    ),
    "Netherlands": CountryMeta(
        name="Netherlands",
        country_code="NL",
        heading="Netherlands",
        demonym="Dutch",
        default_expression="annoyed",
        default_prop="clipboard",
        default_attire="shirt",
        default_race="fair",
        cultural_traits=("bicycles", "paracetamol", "tikkie", "directness", "hagelslag"),
    ),
    "Germany": CountryMeta(
        name="Germany",
        country_code="DE",
        heading="Germany",
        demonym="German",
        default_expression="neutral",
        default_prop="clipboard",
        default_attire="jacket",
        default_race="fair",
        cultural_traits=("bureaucracy", "forms in triplicate", "autobahn", "lueften", "rules"),
    ),
    "Ireland": CountryMeta(
        name="Ireland",
        country_code="IE",
        heading="Ireland",
        demonym="Irish",
        default_expression="happy",
        default_prop="tea_cup",
        default_attire="shirt",
        default_race="pale",
        cultural_traits=("craic", "tayto crisps", "trolley waits", "rain", "pub banter"),
    ),
    "Canada": CountryMeta(
        name="Canada",
        country_code="CA",
        heading="Canada",
        demonym="Canadian",
        default_expression="tired",
        default_prop="coffee_cup",
        default_attire="jacket",
        default_race="fair",
        cultural_traits=(
            "apologies",
            "tim hortons",
            "subzero blizzards",
            "mri waitlists",
            "maple syrup",
        ),
    ),
    "France": CountryMeta(
        name="France",
        country_code="FR",
        heading="France",
        demonym="French",
        default_expression="annoyed",
        default_prop="sign",
        default_attire="coat",
        default_race="light",
        cultural_traits=("strikes", "baguettes", "philosophical debates", "cheese", "complaints"),
    ),
    "Turkey": CountryMeta(
        name="Turkey",
        country_code="TR",
        heading="Turkey",
        demonym="Turkish",
        default_expression="smug",
        default_prop="tea_cup",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=("hair transplants", "cay", "street cats", "bargaining", "hospitality"),
    ),
    "Japan": CountryMeta(
        name="Japan",
        country_code="JP",
        heading="Japan",
        demonym="Japanese",
        default_expression="shocked",
        default_prop="bag",
        default_attire="jacket",
        default_race="light",
        cultural_traits=(
            "polite bowing",
            "on-time trains",
            "vending machines",
            "overwork",
            "convenience stores",
        ),
    ),
    "Australia": CountryMeta(
        name="Australia",
        country_code="AU",
        heading="Australia",
        demonym="Australian",
        default_expression="neutral",
        default_prop="clipboard",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=("deadly wildlife", "spiders", "she'll be right", "vegemite", "beaches"),
    ),
    "Switzerland": CountryMeta(
        name="Switzerland",
        country_code="CH",
        heading="Switzerland",
        demonym="Swiss",
        default_expression="smug",
        default_prop="bill",
        default_attire="jacket",
        default_race="fair",
        cultural_traits=(
            "astronomical prices",
            "luxury watches",
            "punctuality",
            "quiet hours",
            "fondue",
        ),
    ),
    "Brazil": CountryMeta(
        name="Brazil",
        country_code="BR",
        heading="Brazil",
        demonym="Brazilian",
        default_expression="happy",
        default_prop="phone",
        default_attire="jersey",
        default_race="tan",
        cultural_traits=("football", "carnival", "samba in queues", "warmth", "optimism"),
    ),
    "Mexico": CountryMeta(
        name="Mexico",
        country_code="MX",
        heading="Mexico",
        demonym="Mexican",
        default_expression="happy",
        default_prop="pasta_pot",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=("la chancla", "spicy chili", "fiestas", "oxxo stores", "grandma remedies"),
    ),
    "Poland": CountryMeta(
        name="Poland",
        country_code="PL",
        heading="Poland",
        demonym="Polish",
        default_expression="annoyed",
        default_prop="bag",
        default_attire="coat",
        default_race="fair",
        cultural_traits=(
            "przeciag draft fears",
            "biedronka",
            "babcia hospitality",
            "potatoes",
            "complaining",
        ),
    ),
    "Spain": CountryMeta(
        name="Spain",
        country_code="ES",
        heading="Spain",
        demonym="Spanish",
        default_expression="tired",
        default_prop="coffee_cup",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=("siesta", "midnight dinners", "tapas", "mercadona", "loud conversations"),
    ),
    "Greece": CountryMeta(
        name="Greece",
        country_code="GR",
        heading="Greece",
        demonym="Greek",
        default_expression="happy",
        default_prop="coffee_cup",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=(
            "frappe",
            "family gatherings",
            "olive oil barrels",
            "ferry chaos",
            "philoxenia",
        ),
    ),
    "Singapore": CountryMeta(
        name="Singapore",
        country_code="SG",
        heading="Singapore",
        demonym="Singaporean",
        default_expression="neutral",
        default_prop="clipboard",
        default_attire="jacket",
        default_race="light",
        cultural_traits=(
            "strict fines",
            "spotless streets",
            "kiasu attitude",
            "hawker centres",
            "aircon",
        ),
    ),
    "Finland": CountryMeta(
        name="Finland",
        country_code="FI",
        heading="Finland",
        demonym="Finnish",
        default_expression="neutral",
        default_prop="none",
        default_attire="shirt",
        default_race="pale",
        cultural_traits=(
            "sauna silence",
            "lonkero",
            "extreme winter stamina",
            "personal space",
            "sisu",
        ),
    ),
    "Norway": CountryMeta(
        name="Norway",
        country_code="NO",
        heading="Norway",
        demonym="Norwegian",
        default_expression="annoyed",
        default_prop="clipboard",
        default_attire="coat",
        default_race="pale",
        cultural_traits=(
            "cross-country skiing",
            "expensive groceries",
            "oil fund",
            "brown cheese",
            "stoicism",
        ),
    ),
    "Egypt": CountryMeta(
        name="Egypt",
        country_code="EG",
        heading="Egypt",
        demonym="Egyptian",
        default_expression="smug",
        default_prop="tea_cup",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=(
            "microbus drifting",
            "balcony baskets",
            "bismillah remedies",
            "bargaining",
            "humor",
        ),
    ),
    "China": CountryMeta(
        name="China",
        country_code="CN",
        heading="China",
        demonym="Chinese",
        default_expression="neutral",
        default_prop="tea_cup",
        default_attire="shirt",
        default_race="light",
        cultural_traits=(
            "hot water cures all",
            "gaokao grind",
            "mobile payments",
            "speed",
            "hard work",
        ),
    ),
    "Argentina": CountryMeta(
        name="Argentina",
        country_code="AR",
        heading="Argentina",
        demonym="Argentine",
        default_expression="annoyed",
        default_prop="clipboard",
        default_attire="jersey",
        default_race="tan",
        cultural_traits=("asado", "messi debates", "inflation humor", "psychoanalysis", "mate tea"),
    ),
    "South Africa": CountryMeta(
        name="South Africa",
        country_code="ZA",
        heading="South Africa",
        demonym="South African",
        default_expression="smug",
        default_prop="phone",
        default_attire="shirt",
        default_race="dark",
        cultural_traits=("loadshedding", "braai", "now-now timing", "bakkies", "resilience"),
    ),
    "Austria": CountryMeta(
        name="Austria",
        country_code="AT",
        heading="Austria",
        demonym="Austrian",
        default_expression="smug",
        default_prop="pastry",
        default_attire="jacket",
        default_race="pale",
        cultural_traits=(
            "sachertorte",
            "wiener grant",
            "classical music",
            "cleanliness",
            "formalities",
        ),
    ),
    "Belgium": CountryMeta(
        name="Belgium",
        country_code="BE",
        heading="Belgium",
        demonym="Belgian",
        default_expression="annoyed",
        default_prop="sign",
        default_attire="jacket",
        default_race="fair",
        cultural_traits=(
            "flemish vs walloon",
            "fries with mayo",
            "waffles",
            "potholes",
            "compromises",
        ),
    ),
    "New Zealand": CountryMeta(
        name="New Zealand",
        country_code="NZ",
        heading="New Zealand",
        demonym="New Zealander",
        default_expression="happy",
        default_prop="ball",
        default_attire="jersey",
        default_race="tan",
        cultural_traits=("rugby", "barefoot in shops", "all blacks", "kiwi slang", "laidback"),
    ),
    "Philippines": CountryMeta(
        name="Philippines",
        country_code="PH",
        heading="Philippines",
        demonym="Filipino",
        default_expression="happy",
        default_prop="phone",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=("karaoke", "nurses abroad", "lechon", "mall culture", "warm smiles"),
    ),
    "Thailand": CountryMeta(
        name="Thailand",
        country_code="TH",
        heading="Thailand",
        demonym="Thai",
        default_expression="happy",
        default_prop="tea_cup",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=(
            "spicy street food",
            "7-eleven sanctuary",
            "mai pen rai",
            "luxury clinics",
            "smiles",
        ),
    ),
    "Vietnam": CountryMeta(
        name="Vietnam",
        country_code="VN",
        heading="Vietnam",
        demonym="Vietnamese",
        default_expression="happy",
        default_prop="pasta_pot",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=(
            "motorbikes everywhere",
            "iced coffee",
            "pho",
            "plastic sidewalk chairs",
            "bustle",
        ),
    ),
    "Romania": CountryMeta(
        name="Romania",
        country_code="RO",
        heading="Romania",
        demonym="Romanian",
        default_expression="smug",
        default_prop="coffee_cup",
        default_attire="jacket",
        default_race="fair",
        cultural_traits=(
            "informal envelopes",
            "dracula tourism",
            "fast internet",
            "hustle",
            "dacia cars",
        ),
    ),
    "Hungary": CountryMeta(
        name="Hungary",
        country_code="HU",
        heading="Hungary",
        demonym="Hungarian",
        default_expression="annoyed",
        default_prop="clipboard",
        default_attire="shirt",
        default_race="fair",
        cultural_traits=(
            "paprika",
            "thermal baths",
            "complex bureaucracy",
            "thermal springs",
            "sour cream",
        ),
    ),
    "Czech Republic": CountryMeta(
        name="Czech Republic",
        country_code="CZ",
        heading="Czech Republic",
        demonym="Czech",
        default_expression="neutral",
        default_prop="tea_cup",
        default_attire="shirt",
        default_race="fair",
        cultural_traits=(
            "cheap pilsner",
            "dark humor",
            "mushroom picking",
            "socks in sandals",
            "castles",
        ),
    ),
    "Denmark": CountryMeta(
        name="Denmark",
        country_code="DK",
        heading="Denmark",
        demonym="Danish",
        default_expression="smug",
        default_prop="pastry",
        default_attire="shirt",
        default_race="pale",
        cultural_traits=("hygge", "bicycles in sleet", "design", "pastries", "high taxes"),
    ),
    "Saudi Arabia": CountryMeta(
        name="Saudi Arabia",
        country_code="SA",
        heading="Saudi Arabia",
        demonym="Saudi",
        default_expression="smug",
        default_prop="phone",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=(
            "luxury supercars",
            "kabsa feasts",
            "desert drifting",
            "mega projects",
            "ac at max",
        ),
    ),
    "Colombia": CountryMeta(
        name="Colombia",
        country_code="CO",
        heading="Colombia",
        demonym="Colombian",
        default_expression="happy",
        default_prop="coffee_cup",
        default_attire="shirt",
        default_race="tan",
        cultural_traits=(
            "tinto coffee",
            "salsa dancing",
            "arepas",
            "polite greetings",
            "music everywhere",
        ),
    ),
}

# Aliases to resolve informal country references
COUNTRY_ALIASES: dict[str, str] = {
    "us": "USA",
    "usa": "USA",
    "united states": "USA",
    "america": "USA",
    "uk": "UK",
    "united kingdom": "UK",
    "britain": "UK",
    "england": "UK",
    "great britain": "UK",
    "south korea": "South Korea",
    "korea": "South Korea",
    "nz": "New Zealand",
    "new zealand": "New Zealand",
    "czechia": "Czech Republic",
    "czech republic": "Czech Republic",
    "uae": "Saudi Arabia",
}

# ==============================================================================
# Canonical Topics & Aliases
# ==============================================================================

CANONICAL_TOPICS = (
    "hospital",
    "public_transport",
    "school",
    "parents",
    "dating",
    "supermarkets",
    "winter",
    "driving",
)

TOPIC_TITLES: dict[str, str] = {
    "hospital": "Every Country's Hospital Be Like",
    "public_transport": "Every Country's Public Transport Be Like",
    "school": "Every Country's School Life Be Like",
    "parents": "Every Country's Parents Be Like",
    "dating": "Every Country's Dating Culture Be Like",
    "supermarkets": "Every Country's Supermarkets Be Like",
    "winter": "Every Country's Winter Be Like",
    "driving": "Every Country's Driving Be Like",
}

TOPIC_HASHTAGS: dict[str, list[str]] = {
    "hospital": [
        "#wojak",
        "#memes",
        "#everycountrybelike",
        "#hospitalmemes",
        "#healthcare",
        "#parody",
        "#funny",
    ],
    "public_transport": [
        "#wojak",
        "#memes",
        "#everycountrybelike",
        "#publictransport",
        "#trains",
        "#subway",
        "#funny",
    ],
    "school": [
        "#wojak",
        "#memes",
        "#everycountrybelike",
        "#schoolmemes",
        "#studentlife",
        "#nostalgia",
        "#funny",
    ],
    "parents": [
        "#wojak",
        "#memes",
        "#everycountrybelike",
        "#parentsmemes",
        "#relatable",
        "#family",
        "#funny",
    ],
    "dating": [
        "#wojak",
        "#memes",
        "#everycountrybelike",
        "#datingculture",
        "#romance",
        "#singlelife",
        "#funny",
    ],
    "supermarkets": [
        "#wojak",
        "#memes",
        "#everycountrybelike",
        "#supermarketmemes",
        "#groceryshopping",
        "#funny",
        "#parody",
    ],
    "winter": [
        "#wojak",
        "#memes",
        "#everycountrybelike",
        "#wintermemes",
        "#coldweather",
        "#snow",
        "#funny",
    ],
    "driving": [
        "#wojak",
        "#memes",
        "#everycountrybelike",
        "#drivingmemes",
        "#traffic",
        "#roadrage",
        "#funny",
    ],
}

TOPIC_ALIASES: dict[str, str] = {
    "hospital": "hospital",
    "hospitals": "hospital",
    "healthcare": "hospital",
    "doctor": "hospital",
    "doctors": "hospital",
    "every country's hospital be like": "hospital",
    "every country hospital": "hospital",
    "public transport": "public_transport",
    "public_transport": "public_transport",
    "transport": "public_transport",
    "transit": "public_transport",
    "metro": "public_transport",
    "subway": "public_transport",
    "trains": "public_transport",
    "every country's public transport be like": "public_transport",
    "school": "school",
    "schools": "school",
    "school life": "school",
    "school_life": "school",
    "education": "school",
    "high school": "school",
    "every country's school life be like": "school",
    "parents": "parents",
    "parenting": "parents",
    "asian parents": "parents",
    "strict parents": "parents",
    "every country's parents be like": "parents",
    "dating": "dating",
    "dating culture": "dating",
    "dating_culture": "dating",
    "romance": "dating",
    "relationships": "dating",
    "love": "dating",
    "every country's dating culture be like": "dating",
    "supermarkets": "supermarkets",
    "supermarket": "supermarkets",
    "grocery": "supermarkets",
    "groceries": "supermarkets",
    "grocery shopping": "supermarkets",
    "every country's supermarkets be like": "supermarkets",
    "winter": "winter",
    "snow": "winter",
    "cold": "winter",
    "freezing": "winter",
    "blizzard": "winter",
    "every country's winter be like": "winter",
    "driving": "driving",
    "traffic": "driving",
    "drivers": "driving",
    "cars": "driving",
    "road": "driving",
    "roads": "driving",
    "every country's driving be like": "driving",
}


def normalize_wojak_topic(raw_topic: str) -> str:
    """Normalize any user topic phrase into a recognized canonical topic key or clean slug."""
    clean = re.sub(r"[^a-zA-Z0-9\s_]", "", raw_topic or "").strip().lower()
    clean = re.sub(r"\s+", " ", clean)
    if clean in TOPIC_ALIASES:
        return TOPIC_ALIASES[clean]
    # Check if a canonical topic is contained inside the phrase
    for phrase, canonical in TOPIC_ALIASES.items():
        if phrase in clean:
            return canonical
    return re.sub(r"\s+", "_", clean) or "hospital"


# ==============================================================================
# Curated Joke Catalogs (35 Countries x 8 Canonical Topics = 280 Viral Jokes)
# ==============================================================================

_HOSPITAL_JOKES: dict[str, dict[str, Any]] = _load_jokes("hospital")

_PUBLIC_TRANSPORT_JOKES: dict[str, dict[str, Any]] = _load_jokes("public_transport")

_SCHOOL_JOKES: dict[str, dict[str, Any]] = _load_jokes("school")

_PARENTS_JOKES: dict[str, dict[str, Any]] = _load_jokes("parents")

_DATING_JOKES: dict[str, dict[str, Any]] = _load_jokes("dating")

_SUPERMARKETS_JOKES: dict[str, dict[str, Any]] = _load_jokes("supermarkets")

_WINTER_JOKES: dict[str, dict[str, Any]] = _load_jokes("winter")

_DRIVING_JOKES: dict[str, dict[str, Any]] = _load_jokes("driving")

_TOPIC_CATALOGS: dict[str, dict[str, dict[str, Any]]] = {
    "hospital": _HOSPITAL_JOKES,
    "public_transport": _PUBLIC_TRANSPORT_JOKES,
    "school": _SCHOOL_JOKES,
    "parents": _PARENTS_JOKES,
    "dating": _DATING_JOKES,
    "supermarkets": _SUPERMARKETS_JOKES,
    "winter": _WINTER_JOKES,
    "driving": _DRIVING_JOKES,
}


# ==============================================================================
# Procedural Joke Engine for Any Custom Topic
# ==============================================================================

_PROCEDURAL_TEMPLATES: dict[str, list[str]] = {
    "generic": [
        "{country_heading} approach to {topic_clean}: {trait_a} taken to the extreme, while everyone pretends {trait_b} is completely normal.",
        "In {country_heading}, {topic_clean} is not a routine, it is an Olympic event. Expect {trait_a} and zero apologies.",
        "Rule #1 in {country_heading}: never question the {trait_a}. Rule #2: always bring {prop} just in case.",
        "Locals in {country_heading} say their {topic_clean} is the best in the world. Visitors leave with {trait_a} and mild confusion.",
    ],
}


def get_country_meta(country_name_or_alias: str) -> CountryMeta:
    """Resolve a country name, code, or alias to canonical CountryMeta."""
    key = country_name_or_alias.strip()
    norm = key.lower()
    if norm in COUNTRY_ALIASES:
        key = COUNTRY_ALIASES[norm]
    if key in COUNTRY_CATALOG:
        return COUNTRY_CATALOG[key]
    # Fuzzy match by heading or demonym
    for cm in COUNTRY_CATALOG.values():
        if norm in (
            cm.name.lower(),
            cm.heading.lower(),
            cm.demonym.lower(),
            cm.country_code.lower(),
        ):
            return cm
    # Fallback synthetic metadata
    clean_head = re.sub(r"[^a-zA-Z0-9\s]", "", key).title() or "Country"
    code = clean_head[:2].upper()
    return CountryMeta(
        name=clean_head,
        country_code=code,
        heading=clean_head,
        demonym=f"{clean_head}ian",
        default_expression="neutral",
        default_prop="none",
        default_attire="shirt",
        default_race="fair",
        cultural_traits=("local pride", "national habits"),
    )


def list_canonical_topics() -> list[str]:
    """Return all supported canonical topics."""
    return list(CANONICAL_TOPICS)


def list_available_countries() -> list[str]:
    """Return list of countries available across catalogs."""
    return list(COUNTRY_CATALOG.keys())


def get_curated_topic_data(topic_key: str) -> dict[str, dict[str, Any]] | None:
    """Return curated jokes for a canonical topic key, or None if custom."""
    canonical = normalize_wojak_topic(topic_key)
    return _TOPIC_CATALOGS.get(canonical)


def generate_procedural_joke(topic: str, country: str, seed: int | None = None) -> dict[str, Any]:
    """Procedurally generate a Wojak meme joke for any country and topic."""
    cm = get_country_meta(country)
    clean_topic = topic.replace("_", " ").strip()
    rng = random.Random(
        seed
        if seed is not None
        else int(hashlib.md5(f"{topic}:{country}".encode()).hexdigest()[:8], 16)
    )

    trait_a = cm.cultural_traits[0] if cm.cultural_traits else "bureaucracy"

    templates = [
        f"In {cm.heading}, {clean_topic} means one thing: {trait_a} at max volume.",
        f"{cm.heading} rule for {clean_topic}: embrace {trait_a} and never question it.",
        f"Trying {clean_topic} in {cm.heading}? Bring patience, 4 forms, and love for {trait_a}.",
        f"{cm.heading} takes {clean_topic} seriously: 100% {trait_a}, zero apologies.",
    ]
    joke_text = rng.choice(templates)
    expressions = ["smug", "annoyed", "shocked", "happy", "tired", "neutral"]
    chosen_expr = (
        rng.choice(expressions) if cm.default_expression == "neutral" else cm.default_expression
    )

    return {
        "joke_text": joke_text,
        "setting": f"authentic {cm.heading} setting during {clean_topic}",
        "character": {
            "age": rng.randint(25, 52),
            "gender": rng.choice(["male", "female"]),
            "race": cm.default_race,
            "expression": chosen_expr,
            "prop": cm.default_prop,
            "attire": cm.default_attire,
        },
    }
