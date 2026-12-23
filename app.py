"""
Familien-Roadtrip 🚗👨‍👩‍👧‍👦
Findet familienfreundliche Pausen-Spots entlang einer Autoroute.

Datenquellen (alle live & kostenlos, ohne API-Key):
  • Nominatim / Photon  – Adresssuche (Geocoding)
  • OSRM               – Routenberechnung
  • Overpass API       – Orte aus OpenStreetMap (Spielplätze, Zoos, Bäder …)
  • Wikipedia REST     – Kurzbeschreibungen & Bilder, falls verlinkt
"""

from __future__ import annotations

import datetime as dt
import html
import math
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from zoneinfo import ZoneInfo

import folium
import numpy as np
import pandas as pd
import requests
import streamlit as st
from branca.element import MacroElement
from folium.plugins import MarkerCluster
from jinja2 import Template
from streamlit_folium import st_folium

# ──────────────────────────────────────────────────────────────────────────────
# Grundeinstellungen
# ──────────────────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Familien-Roadtrip · Pausen-Spots entlang der Route",
    page_icon="🚗",
    layout="wide",
)

HEADERS = {"User-Agent": "FamilienRoadtrip/1.0 (Streamlit family travel app)"}
TZ = ZoneInfo("Europe/Berlin")
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

# Kategorien: Overpass-Filter, Python-Matcher, Darstellung, Pausen-Priorität (0–10)
CATEGORIES: dict[str, dict] = {
    "theme_park": {
        "ages": (3, 16),  # passendes Kinderalter
        "label": "Freizeitpark", "emoji": "🎢", "color": "#E63946", "prio": 10,
        "filters": ['["tourism"="theme_park"]'],
        "match": lambda t: t.get("tourism") == "theme_park",
    },
    "zoo": {
        "ages": (0, 16),  # passendes Kinderalter
        "label": "Zoo & Tierpark", "emoji": "🦁", "color": "#F4A261", "prio": 9,
        "filters": ['["tourism"="zoo"]'],
        "match": lambda t: t.get("tourism") == "zoo",
    },
    "water": {
        "ages": (0, 16),  # passendes Kinderalter
        "label": "Schwimmbad & Badesee", "emoji": "🏊", "color": "#219EBC", "prio": 7,
        "filters": ['["leisure"="water_park"]', '["amenity"="public_bath"]',
                    '["leisure"="swimming_area"]'],
        "match": lambda t: t.get("leisure") in ("water_park", "swimming_area")
        or t.get("amenity") == "public_bath",
    },
    "indoor_play": {
        "ages": (1, 10),  # passendes Kinderalter
        "label": "Indoor-Spielplatz", "emoji": "🧸", "color": "#9B5DE5", "prio": 9,
        "filters": ['["leisure"="indoor_play"]'],
        "match": lambda t: t.get("leisure") == "indoor_play",
    },
    "climbing": {
        "ages": (6, 16),  # passendes Kinderalter
        "label": "Kletterwald & Hochseilgarten", "emoji": "🧗", "color": "#2A9D8F", "prio": 7,
        "filters": ['["sport"="climbing_adventure"]'],
        "match": lambda t: t.get("sport") == "climbing_adventure",
    },
    "minigolf": {
        "ages": (5, 16),  # passendes Kinderalter
        "label": "Minigolf", "emoji": "⛳", "color": "#80B918", "prio": 6,
        "filters": ['["leisure"="miniature_golf"]'],
        "match": lambda t: t.get("leisure") == "miniature_golf",
    },
    "playground": {
        "ages": (1, 12),  # passendes Kinderalter
        "label": "Spielplatz", "emoji": "🛝", "color": "#FF7A59", "prio": 8, "max_radius": 3000,
        "filters": ['["leisure"="playground"]'],
        "match": lambda t: t.get("leisure") == "playground",
    },
    "kids_restaurant": {
        "ages": (0, 10),  # passendes Kinderalter
        "label": "Restaurant mit Spielecke", "emoji": "🍝", "color": "#D62828", "prio": 8,
        "filters": ['["amenity"~"^(restaurant|cafe|fast_food)$"]["kids_area"~"yes|indoor|outdoor"]'],
        "match": lambda t: t.get("amenity") in ("restaurant", "cafe", "fast_food")
        and t.get("kids_area", "no") != "no",
    },
    "museum": {
        "ages": (5, 16),  # passendes Kinderalter
        "label": "Museum", "emoji": "🏛️", "color": "#6D597A", "prio": 4,
        "filters": ['["tourism"="museum"]'],
        "match": lambda t: t.get("tourism") == "museum",
    },
    "picnic": {
        "ages": (0, 16),  # passendes Kinderalter
        "label": "Picknickplatz", "emoji": "🧺", "color": "#52B788", "prio": 5, "max_radius": 3000,
        "filters": ['["tourism"="picnic_site"]'],
        "match": lambda t: t.get("tourism") == "picnic_site",
    },
    "services": {
        "ages": (0, 16),  # passendes Kinderalter
        "label": "Raststätte & Rastplatz", "emoji": "⛽", "color": "#457B9D", "prio": 5, "max_radius": 1500,
        "filters": ['["highway"="services"]', '["highway"="rest_area"]'],
        "match": lambda t: t.get("highway") in ("services", "rest_area"),
    },
    "changing": {
        "ages": (0, 3),  # passendes Kinderalter
        "label": "WC mit Wickeltisch", "emoji": "🚼", "color": "#8D99AE", "prio": 3, "max_radius": 3000,
        "filters": ['["amenity"="toilets"]["changing_table"="yes"]'],
        "match": lambda t: t.get("amenity") == "toilets" and t.get("changing_table") == "yes",
    },
}
# Reihenfolge, in der Elemente einer Kategorie zugeordnet werden (spezifisch → allgemein)
MATCH_ORDER = ["kids_restaurant", "changing", "theme_park", "zoo", "indoor_play", "climbing",
               "water", "minigolf", "playground", "museum", "picnic", "services"]
DEFAULT_CATS = list(CATEGORIES)  # das Kinderalter sortiert Unpassendes aus

# Eigene Suchbegriffe (➕): bekannte Wörter → OSM-Tags, zusätzlich immer Suche im Namen
CUSTOM_TAGS = {
    "eis": [("amenity", "ice_cream")],
    "eisdiele": [("amenity", "ice_cream")],
    "bäckerei": [("shop", "bakery")],
    "bauernhof": [("tourism", "farm"), ("shop", "farm")],
    "hofladen": [("shop", "farm")],
    "aussichtspunkt": [("tourism", "viewpoint")],
    "burg": [("historic", "castle")],
    "schloss": [("historic", "castle")],
    "wasserfall": [("waterway", "waterfall")],
    "höhle": [("natural", "cave_entrance")],
    "sommerrodelbahn": [("attraction", "summer_toboggan")],
    "bowling": [("leisure", "bowling_alley")],
    "eislaufen": [("leisure", "ice_rink")],
    "skatepark": [("sport", "skateboard")],
    "trampolin": [("sport", "trampoline")],
}
NAME_KEYS = ("amenity", "leisure", "tourism", "shop", "attraction", "historic", "sport", "natural")


def clean_term(text: str) -> str:
    """Nur Buchstaben, Ziffern, Leerzeichen und Bindestrich (sicher für die Abfrage)."""
    return " ".join(re.sub(r"[^\w \-]", " ", text).split())[:40]


def register_custom(term: str) -> str:
    low = term.lower()
    tags = CUSTOM_TAGS.get(low, [])
    key = f"x:{low}"
    CATEGORIES[key] = {
        "ages": (0, 16), "label": term, "emoji": "✨", "color": "#B5179E", "prio": 6,
        "filters": [f'["{k}"="{v}"]' for k, v in tags]
        + [f'[~"^({"|".join(NAME_KEYS)})$"~"."]["name"~"{low}",i]'],
        "match": lambda t: any(t.get(k) == v for k, v in tags)
        or (low in t.get("name", "").lower() and any(k in t for k in NAME_KEYS)),
    }
    if key not in MATCH_ORDER:
        MATCH_ORDER.insert(0, key)
    return key

# ──────────────────────────────────────────────────────────────────────────────
# Styling
# ──────────────────────────────────────────────────────────────────────────────
st.markdown(
    """
<style>
.block-container {padding-top: 1.6rem; max-width: 1300px;}
.hero {
  background: linear-gradient(120deg, #FF7A59 0%, #FFB347 45%, #4CC9F0 100%);
  border-radius: 22px; padding: 28px 34px; color: white; margin-bottom: 18px;
  box-shadow: 0 10px 30px rgba(255,122,89,.25);
}
.hero h1 {color: white; margin: 0; font-size: 2.2rem; line-height: 1.2;}
.hero p {margin: 6px 0 0 0; font-size: 1.08rem; opacity: .95;}
.stat {background: white; border-radius: 16px; padding: 14px 18px;
  box-shadow: 0 2px 12px rgba(45,49,66,.08); border: 1px solid #FFE3D3;}
.stat .v {font-size: 1.6rem; font-weight: 700; color: #2D3142;}
.stat .l {font-size: .85rem; color: #7A7F93;}
.spot {display: flex; gap: 14px; background: white; border-radius: 16px; padding: 14px 16px;
  margin-bottom: 12px; box-shadow: 0 2px 10px rgba(45,49,66,.07); border-left: 6px solid var(--c);}
.spot .km {min-width: 84px; text-align: center; border-right: 1px dashed #E5E5EA; padding-right: 12px;}
.spot .km .n {font-size: 1.35rem; font-weight: 700; color: #2D3142;}
.spot .km .u {font-size: .75rem; color: #7A7F93;}
.spot .km .t {font-size: .8rem; color: #FF7A59; font-weight: 600; margin-top: 4px;}
.spot .body {flex: 1;}
.spot .title {font-size: 1.08rem; font-weight: 700; color: #2D3142;}
.spot .cat {display: inline-block; font-size: .75rem; padding: 2px 9px; border-radius: 99px;
  background: var(--c); color: white; margin-right: 6px; font-weight: 600;}
.spot .meta {font-size: .82rem; color: #7A7F93; margin: 3px 0 6px 0;}
.spot .chips span {display: inline-block; background: #FFF1E6; color: #5C4033; font-size: .78rem;
  padding: 3px 9px; border-radius: 99px; margin: 2px 4px 2px 0;}
.spot .desc {font-size: .86rem; color: #444; margin-top: 6px;}
.spot .links a {font-size: .82rem; margin-right: 12px; text-decoration: none; font-weight: 600;}
.spot img {width: 110px; height: 82px; object-fit: cover; border-radius: 10px;}
.pause {background: linear-gradient(90deg,#FFF1E6,#FFFFFF); border-radius: 16px; padding: 12px 16px;
  margin-bottom: 10px; border: 1px solid #FFD6C2;}
.pause .h {font-weight: 700; color: #FF7A59; font-size: .9rem;}
.drive {color: #7A7F93; font-size: .85rem; margin: 2px 0 10px 22px; border-left: 3px dotted #C9CCD6;
  padding-left: 12px;}
.summary {background: white; border-radius: 16px; padding: 14px 18px; margin-bottom: 10px;
  box-shadow: 0 2px 12px rgba(45,49,66,.08); border: 1px solid #FFE3D3;}
.summary .route {font-weight: 700; font-size: 1.05rem; color: #2D3142; margin-bottom: 6px;}
.summary .arrow {color: #FF7A59; margin: 0 6px;}
.summary .chips span {display: inline-block; background: #FFF1E6; color: #5C4033; font-size: .8rem;
  padding: 3px 10px; border-radius: 99px; margin: 3px 6px 3px 0;}
.footer {color: #9A9FB0; font-size: .78rem; margin-top: 30px; text-align: center;}
.stats {display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; margin-bottom: 8px;}
.legend span {display: inline-block; margin: 3px 6px 3px 0; padding: 4px 11px; border-radius: 99px;
  color: white; font-size: .85rem;}

/* ── Tablet ── */
@media (max-width: 900px) {
  .stats {grid-template-columns: repeat(3, 1fr);}
}
/* ── Handy ── */
@media (max-width: 640px) {
  .block-container {padding: 1rem .7rem 2rem .7rem;}
  .hero {padding: 18px 18px; border-radius: 16px; margin-bottom: 12px;}
  .hero h1 {font-size: 1.55rem;}
  .hero p {font-size: .92rem;}
  .stats {grid-template-columns: repeat(2, 1fr); gap: 8px;}
  .stats .stat:last-child {grid-column: span 2;}
  .stat {padding: 10px 12px; border-radius: 12px;}
  .stat .v {font-size: 1.25rem;}
  .stat .l {font-size: .75rem;}
  .spot {flex-direction: column; gap: 8px; padding: 12px; border-left-width: 5px;}
  .spot .km {display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; text-align: left;
    border-right: none; border-bottom: 1px dashed #E5E5EA; padding: 0 0 6px 0; min-width: 0;}
  .spot .km .n {font-size: 1.1rem;}
  .spot .km .n::after {content: " km";}
  .spot .km .n + .u {display: none;}
  .spot .km .t {margin-top: 0;}
  .spot img {order: -1; width: 100%; height: 140px;}
  .spot .title {font-size: 1rem;}
  .spot .links a {display: inline-block; padding: 6px 10px; margin: 4px 6px 0 0; background: #FFF1E6;
    border-radius: 99px;}
  .drive {margin-left: 10px;}
  .legend span {font-size: .75rem; padding: 3px 8px;}
  button[data-baseweb="tab"] {padding-left: .4rem; padding-right: .4rem; font-size: .85rem;}
}
</style>
""",
    unsafe_allow_html=True,
)

# ──────────────────────────────────────────────────────────────────────────────
# Datenabruf
# ──────────────────────────────────────────────────────────────────────────────


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def geocode(query: str):
    """Adresse → (lat, lon, Anzeigename). Nominatim, Fallback Photon."""
    try:
        r = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": query, "format": "json", "limit": 1, "accept-language": "de"},
            headers=HEADERS, timeout=15,
        )
        r.raise_for_status()
        data = r.json()
        if data:
            return float(data[0]["lat"]), float(data[0]["lon"]), data[0]["display_name"]
    except (requests.RequestException, ValueError):
        pass
    try:
        r = requests.get("https://photon.komoot.io/api/", params={"q": query, "limit": 1},
                         headers=HEADERS, timeout=15)
        r.raise_for_status()
        feats = r.json().get("features", [])
        if feats:
            lon, lat = feats[0]["geometry"]["coordinates"]
            p = feats[0]["properties"]
            name = ", ".join(x for x in [p.get("name"), p.get("city"), p.get("country")] if x)
            return float(lat), float(lon), name
    except (requests.RequestException, ValueError, KeyError):
        pass
    return None


@st.cache_data(ttl=3600, show_spinner=False)
def get_route(a: tuple, b: tuple):
    url = f"https://router.project-osrm.org/route/v1/driving/{a[1]},{a[0]};{b[1]},{b[0]}"
    r = requests.get(url, params={"overview": "full", "geometries": "geojson",
                                  "annotations": "distance,duration"},
                     headers=HEADERS, timeout=40)
    r.raise_for_status()
    data = r.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RuntimeError(data.get("message", "Keine Route gefunden"))
    route = data["routes"][0]
    coords = np.array(route["geometry"]["coordinates"], dtype=float)
    ann = route["legs"][0]["annotation"]
    return {
        "lat": coords[:, 1],
        "lon": coords[:, 0],
        "cum_d": np.concatenate([[0.0], np.cumsum(ann["distance"])]),
        "cum_t": np.concatenate([[0.0], np.cumsum(ann["duration"])]),
        "distance": float(route["distance"]),
        "duration": float(route["duration"]),
    }


def downsample_idx(cum_d: np.ndarray, step_m: float) -> np.ndarray:
    marks = np.arange(0, cum_d[-1], step_m)
    idx = np.unique(np.searchsorted(cum_d, marks))
    if idx[-1] != len(cum_d) - 1:
        idx = np.append(idx, len(cum_d) - 1)
    return idx


def overpass(query: str, offset: int = 0) -> list:
    last_err = "unbekannt"
    eps = OVERPASS_ENDPOINTS[offset % len(OVERPASS_ENDPOINTS):] + \
        OVERPASS_ENDPOINTS[:offset % len(OVERPASS_ENDPOINTS)]
    for attempt in range(3):
        for ep in eps:
            try:
                r = requests.post(ep, data={"data": query}, headers=HEADERS, timeout=120)
                if r.status_code == 200:
                    return r.json().get("elements", [])
                last_err = f"HTTP {r.status_code}"
            except (requests.RequestException, ValueError) as e:
                last_err = type(e).__name__
        time.sleep(2 + 3 * attempt)
    raise RuntimeError(f"Overpass nicht erreichbar ({last_err})")


_CACHE: dict = {}


@st.cache_resource(show_spinner=False)
def _chunk_cache() -> dict:
    return {}


def fetch_chunk(poly: tuple, radius: int, cats: tuple, offset: int = 0) -> list:
    """Ein Streckenabschnitt; Ergebnis 6 h zwischengespeichert (threadsicher, ohne st.*)."""
    key = (poly, radius, cats)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    polystr = ",".join(f"{la:.5f},{lo:.5f}" for la, lo in poly)
    parts = []
    for c in cats:
        r = min(radius, CATEGORIES[c].get("max_radius", radius))
        for f in CATEGORIES[c]["filters"]:
            parts.append(f"nwr{f}(around:{r},{polystr});")
    # Ortschaften mitladen, damit Google-Links den richtigen Ort finden
    parts.append(f'node["place"~"^(city|town|village|suburb|hamlet)$"]'
                 f"(around:{max(radius, 5000)},{polystr});")
    q = f"[out:json][timeout:100];({''.join(parts)});out center tags;"
    els = overpass(q, offset)
    _CACHE[key] = (time.time(), els)
    return els


def _wiki_summary(ref: str):
    try:
        lang, title = ref.split(":", 1) if ":" in ref else ("de", ref)
        if len(lang) > 3:
            lang, title = "de", ref
        url = (f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/"
               f"{urllib.parse.quote(title.replace(' ', '_'))}")
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return None
        d = r.json()
        return {
            "extract": d.get("extract", ""),
            "image": (d.get("thumbnail") or {}).get("source"),
            "url": (d.get("content_urls", {}).get("desktop", {}) or {}).get("page"),
        }
    except (requests.RequestException, ValueError):
        return None


@st.cache_data(ttl=7 * 24 * 3600, show_spinner=False)
def wiki_batch(refs: tuple) -> dict:
    with ThreadPoolExecutor(max_workers=8) as ex:
        return dict(zip(refs, ex.map(_wiki_summary, refs)))


# ──────────────────────────────────────────────────────────────────────────────
# Geometrie: Spots auf die Route projizieren
# ──────────────────────────────────────────────────────────────────────────────


def project_to_route(plat, plon, rlat, rlon, rcd, rct):
    """Liefert für jeden Punkt: Abstand zur Route (m), Routen-km & Fahrzeit (s) bis dorthin."""
    R = 6371000.0
    la1, la2 = np.radians(rlat[:-1]), np.radians(rlat[1:])
    lo1, lo2 = np.radians(rlon[:-1]), np.radians(rlon[1:])
    cosl = np.cos((la1 + la2) / 2)
    ax, ay = lo1 * cosl * R, la1 * R
    dx, dy = (lo2 - lo1) * cosl * R, (la2 - la1) * R
    L2 = np.where(dx * dx + dy * dy == 0, 1e-9, dx * dx + dy * dy)

    plat, plon = np.radians(np.asarray(plat)), np.radians(np.asarray(plon))
    dist, along, tt = [], [], []
    for s in range(0, len(plat), 150):
        px = plon[s:s + 150, None] * cosl[None, :] * R
        py = plat[s:s + 150, None] * R
        t = np.clip(((px - ax) * dx + (py - ay) * dy) / L2, 0, 1)
        d2 = (px - (ax + t * dx)) ** 2 + (py - (ay + t * dy)) ** 2
        i = np.argmin(d2, axis=1)
        ti = t[np.arange(len(i)), i]
        dist.append(np.sqrt(d2[np.arange(len(i)), i]))
        along.append(rcd[i] + ti * (rcd[i + 1] - rcd[i]))
        tt.append(rct[i] + ti * (rct[i + 1] - rct[i]))
    return np.concatenate(dist), np.concatenate(along), np.concatenate(tt)


# ──────────────────────────────────────────────────────────────────────────────
# Aufbereitung der Tags → „Was wird geboten?"
# ──────────────────────────────────────────────────────────────────────────────


def cats_for_age(cats: list, kid_lo: int, kid_hi: int) -> tuple[list, list]:
    """Teilt Kategorien in passend / unpassend fürs Kinderalter."""
    ok, hidden = [], []
    for c in cats:
        lo, hi = CATEGORIES[c]["ages"]
        (ok if lo <= kid_hi and hi >= kid_lo else hidden).append(c)
    return ok, hidden


def _age(v) -> float | None:
    try:
        return float(str(v).split(";")[0].strip().rstrip("+"))
    except (TypeError, ValueError):
        return None


def spot_fits_age(min_age, max_age, kid_lo: int, kid_hi: int) -> bool:
    """Spots mit eigener Altersangabe in OSM (z. B. Spielplatz 6–14) prüfen."""
    lo, hi = _age(min_age), _age(max_age)
    if lo is not None and lo > kid_hi:
        return False
    if hi is not None and hi < kid_lo:
        return False
    return True


def classify(tags: dict, cats: list) -> str | None:
    for c in MATCH_ORDER:
        if c in cats and CATEGORIES[c]["match"](tags):
            return c
    return None


def describe(tags: dict, cat: str) -> tuple[list[str], str]:
    chips = []
    fee = tags.get("fee")
    if fee == "no":
        chips.append("💚 kostenlos")
    elif fee == "yes":
        chips.append("💶 Eintritt")
    oh = tags.get("opening_hours")
    if oh:
        chips.append("🕒 " + (oh if len(oh) < 60 else oh[:57] + "…"))
    if tags.get("indoor") == "yes" or tags.get("covered") == "yes" or cat == "indoor_play":
        chips.append("☔ wetterfest")
    if tags.get("kids_area", "no") != "no":
        chips.append("🧸 Kinderspielecke")
    if tags.get("changing_table") == "yes" or tags.get("toilets:changing_table") == "yes":
        chips.append("🚼 Wickeltisch")
    if tags.get("toilets") == "yes":
        chips.append("🚻 WC")
    if tags.get("wheelchair") == "yes":
        chips.append("♿ barrierefrei / kinderwagentauglich")
    if tags.get("min_age") or tags.get("max_age"):
        chips.append(f"👶 Alter {tags.get('min_age', '0')}–{tags.get('max_age', '…')}")
    if tags.get("playground") and cat == "services":
        chips.append("🛝 Spielplatz")
    if tags.get("shelter") == "yes":
        chips.append("⛱️ Unterstand")
    if tags.get("bbq") == "yes" or tags.get("fireplace") == "yes":
        chips.append("🔥 Grillstelle")
    if tags.get("drinking_water") == "yes":
        chips.append("🚰 Trinkwasser")
    if tags.get("cuisine"):
        chips.append("🍽️ " + tags["cuisine"].replace(";", ", ").replace("_", " "))
    if tags.get("swimming_pool") or tags.get("sport") == "swimming":
        chips.append("🏊 Becken")
    if tags.get("amenity") == "fuel" or tags.get("fuel") == "yes":
        chips.append("⛽ Tankstelle")
    if tags.get("access") in ("private", "customers"):
        chips.append("🔒 " + ("nur Gäste" if tags["access"] == "customers" else "privat"))
    desc = tags.get("description:de") or tags.get("description") or ""
    return chips, desc


def address(tags: dict) -> str:
    city = tags.get("addr:city") or tags.get("addr:place") or tags.get("addr:suburb") or ""
    street = " ".join(x for x in [tags.get("addr:street"), tags.get("addr:housenumber")] if x)
    return ", ".join(x for x in [street, city] if x)


def fmt_dur(seconds: float) -> str:
    m = int(round(seconds / 60))
    return f"{m // 60}:{m % 60:02d} h" if m >= 60 else f"{m} min"


def nearest_town(lat, lon, places) -> str:
    if not places:
        return ""
    k = math.cos(math.radians(lat))
    best = min(places, key=lambda p: (p[0] - lat) ** 2 + ((p[1] - lon) * k) ** 2)
    far = math.hypot(best[0] - lat, (best[1] - lon) * k) * 111
    return best[2] if far <= 5 else ""


def build_spots(elements, cats, route, only_named):
    rows, seen = [], set()
    places = [(el["lat"], el["lon"], el["tags"]["name"]) for el in elements
              if el["type"] == "node" and "place" in el.get("tags", {}) and "name" in el["tags"]]
    for el in elements:
        key = (el["type"], el["id"])
        if key in seen:
            continue
        seen.add(key)
        tags = el.get("tags", {})
        cat = classify(tags, cats)
        if not cat:
            continue
        name = tags.get("name:de") or tags.get("name")
        if not name:
            if only_named and cat not in ("services", "changing"):
                continue
            name = f"{CATEGORIES[cat]['label']} (ohne Namen)"
        lat = el.get("lat") or el.get("center", {}).get("lat")
        lon = el.get("lon") or el.get("center", {}).get("lon")
        if lat is None:
            continue
        chips, desc = describe(tags, cat)
        addr = address(tags)
        if not (tags.get("addr:city") or tags.get("addr:place")):
            town = nearest_town(lat, lon, places)
            if town and town not in addr:
                addr = ", ".join(x for x in [addr, town] if x)
        rows.append({
            "osm": f"{el['type']}/{el['id']}", "name": name, "kat": cat,
            "lat": lat, "lon": lon, "chips": chips, "desc": desc,
            "addr": addr,
            "website": tags.get("website") or tags.get("contact:website") or tags.get("url"),
            "phone": tags.get("phone") or tags.get("contact:phone"),
            "wikipedia": tags.get("wikipedia"),
            "min_age": tags.get("min_age"), "max_age": tags.get("max_age"),
        })
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)

    idx = downsample_idx(route["cum_d"], 250)
    d, a, t = project_to_route(df.lat.values, df.lon.values, route["lat"][idx], route["lon"][idx],
                               route["cum_d"][idx], route["cum_t"][idx])
    df["off_km"] = d / 1000
    df["route_km"] = a / 1000
    df["drive_s"] = t
    # geschätzter Umweg hin & zurück (Luftlinie × Straßenfaktor 1,3 × 2)
    df["detour_km"] = df.off_km * 2 * 1.3
    df["score"] = (
        df.kat.map(lambda c: CATEGORIES[c]["prio"]) * 1.0
        + df.chips.map(len) * 0.4
        + df.website.notna() * 0.8
        + df.wikipedia.notna() * 1.5
        + (~df.name.str.contains("ohne Namen")) * 1.0
        - df.detour_km * 0.35
    )
    return df.sort_values("route_km").reset_index(drop=True)


def plan_pauses(df: pd.DataFrame, total_s: float, every_min: int, max_detour: float):
    pauses, used = [], set()
    if df.empty:
        return pauses
    every = every_min * 60
    k = 1
    while k * every < total_s - 20 * 60:
        target = k * every
        win = df[(df.drive_s > target - 35 * 60) & (df.drive_s < target + 15 * 60)
                 & (df.detour_km <= max_detour) & (~df.osm.isin(used))
                 & (~df.kat.isin(["changing"]))]
        if not win.empty:
            sc = win.score - (win.drive_s - target).abs() / 600
            best = win.loc[sc.idxmax()]
            used.add(best.osm)
            pauses.append(best)
        k += 1
    return pauses


# ──────────────────────────────────────────────────────────────────────────────
# Darstellung
# ──────────────────────────────────────────────────────────────────────────────


def place_query(name, addr="") -> str | None:
    """Suchtext für Google (Name + Adresse/Ortschaft); None bei Orten ohne Namen."""
    if not isinstance(name, str) or "ohne Namen" in name:
        return None
    return f"{name}, {addr}" if isinstance(addr, str) and addr else name


def nav_link(name, lat, lon, addr="") -> str:
    """Navigation direkt zum benannten Ort. Ohne Name oder Ortsangabe zu den Koordinaten,
    damit Google nicht zu einem gleichnamigen Ort anderswo führt."""
    q = place_query(name, addr) if addr else None
    dest = urllib.parse.quote(q) if q else f"{lat:.6f},{lon:.6f}"
    return f"https://www.google.com/maps/dir/?api=1&destination={dest}"


def place_link(name, lat, lon, addr="") -> str:
    """Google-Maps-Ortsseite (Fotos, Bewertungen, Öffnungszeiten), gesucht rund um den Standort."""
    q = place_query(name, addr)
    if not q:
        return f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}"
    return (f"https://www.google.com/maps/search/{urllib.parse.quote(q)}"
            f"/@{lat:.6f},{lon:.6f},17z")


def gm_links(name, lat, lon, addr="", sep=" · ") -> str:
    return (f'<a href="{html.escape(place_link(name, lat, lon, addr))}" target="_blank">'
            f'⭐ Bilder &amp; Bewertungen</a>{sep}'
            f'<a href="{html.escape(nav_link(name, lat, lon, addr))}" target="_blank">🧭 Route</a>')


def spot_card(r, eta: dt.datetime | None, wiki: dict | None) -> str:
    c = CATEGORIES[r.kat]
    e = html.escape
    chips = "".join(f"<span>{e(x)}</span>" for x in r.chips)
    desc = r.desc
    img = ""
    links = [gm_links(r["name"], r.lat, r.lon, r.addr, sep="")]
    if wiki:
        desc = desc or wiki.get("extract", "")
        if wiki.get("image"):
            img = f'<img src="{e(wiki["image"])}" alt="">'
        if wiki.get("url"):
            links.append(f'<a href="{e(wiki["url"])}" target="_blank">📖 Wikipedia</a>')
    if isinstance(r.website, str) and r.website.startswith("http"):
        links.append(f'<a href="{e(r.website)}" target="_blank">🌐 Website</a>')
    if isinstance(r.phone, str):
        links.append(f'<a href="tel:{e(r.phone)}">📞 {e(r.phone)}</a>')
    links.append(f'<a href="https://www.openstreetmap.org/{r.osm}" target="_blank">🗺️ OSM</a>')
    if desc and len(desc) > 320:
        desc = desc[:317] + "…"
    eta_html = f'<div class="t">≈ {eta:%H:%M}</div>' if eta else ""
    off = (f"{r.off_km * 1000:.0f} m" if r.off_km < 1 else f"{r.off_km:.1f} km")
    card = f"""
<div class="spot" style="--c:{c['color']}">
  <div class="km"><div class="n">{r.route_km:.0f}</div><div class="u">km ab Start</div>
    <div class="u">{fmt_dur(r.drive_s)} Fahrt</div>{eta_html}</div>
  <div class="body">
    <div class="title">{c['emoji']} {e(r['name'])}</div>
    <div class="meta"><span class="cat">{c['label']}</span>
      {off} neben der Route · ≈ {r.detour_km:.1f} km Umweg{(' · ' + e(r.addr)) if r.addr else ''} </div>
    <div class="chips">{chips}</div>
    {f'<div class="desc">{e(desc)}</div>' if desc else ''}
    <div class="links" style="margin-top:6px">{''.join(links)}</div>
  </div>
  {img}
</div>"""
    # Markdown würde eingerückte Zeilen/Leerzeilen als Code werten → flach machen
    return "".join(line.strip() for line in card.splitlines() if line.strip())


def make_map(route, df, pauses, start, end):
    idx = downsample_idx(route["cum_d"], 120)
    line = list(zip(route["lat"][idx], route["lon"][idx]))
    la0, la1 = float(route["lat"].min()), float(route["lat"].max())
    lo0, lo1 = float(route["lon"].min()), float(route["lon"].max())
    lon_span, lat_span = max(lo1 - lo0, 0.01), max(la1 - la0, 0.01)
    zoom = int(min(math.log2(360 * 800 / 256 / lon_span),
                   math.log2(170 * 560 / 256 / lat_span)))
    m = folium.Map(location=[(la0 + la1) / 2, (lo0 + lo1) / 2], zoom_start=max(3, min(zoom, 14)),
                   tiles="OpenStreetMap", control_scale=True)
    folium.PolyLine(line, color="#FFFFFF", weight=9, opacity=0.9).add_to(m)
    folium.PolyLine(line, color="#FF7A59", weight=5, opacity=0.95).add_to(m)

    def pin(emoji, bg, size=34, border="#fff"):
        return folium.DivIcon(
            icon_size=(size, size), icon_anchor=(size // 2, size // 2),
            html=(f'<div style="width:{size}px;height:{size}px;border-radius:50%;background:{bg};'
                  f'border:3px solid {border};display:flex;align-items:center;justify-content:center;'
                  f'font-size:{int(size * .5)}px;box-shadow:0 2px 6px rgba(0,0,0,.35)">{emoji}</div>'))

    folium.Marker(start[:2], icon=pin("🏠", "#2D3142", 40), tooltip="Start: " + start[2]).add_to(m)
    folium.Marker(end[:2], icon=pin("🏁", "#2D3142", 40), tooltip="Ziel: " + end[2]).add_to(m)

    pause_ids = {p.osm for p in pauses}
    if not df.empty:
        cluster = MarkerCluster(options={"disableClusteringAtZoom": 12, "maxClusterRadius": 45}).add_to(m)
        for r in df.nlargest(700, "score").itertuples():
            if r.osm in pause_ids:
                continue
            c = CATEGORIES[r.kat]
            popup = (f"<b>{c['emoji']} {html.escape(r.name)}</b><br>{c['label']}<br>"
                     f"km {r.route_km:.0f} · {fmt_dur(r.drive_s)} · ≈{r.detour_km:.1f} km Umweg<br>"
                     + "<br>".join(html.escape(x) for x in r.chips[:5])
                     + "<br>" + gm_links(r.name, r.lat, r.lon, r.addr, sep="<br>"))
            folium.Marker([r.lat, r.lon], icon=pin(c["emoji"], "white", 30, c["color"]),
                          tooltip=f"{c['emoji']} {r.name} · km {r.route_km:.0f}",
                          popup=folium.Popup(popup, max_width=260)).add_to(cluster)
    for i, p in enumerate(pauses, 1):
        c = CATEGORIES[p.kat]
        folium.Marker([p.lat, p.lon], icon=pin(f"<b style='color:white'>{i}</b>", "#FF7A59", 38),
                      tooltip=f"Pause {i}: {c['emoji']} {p['name']}",
                      popup=folium.Popup(
                          f"<b>Pause {i}</b><br>{c['emoji']} {html.escape(p['name'])}<br>"
                          f"km {p.route_km:.0f} · nach {fmt_dur(p.drive_s)}<br>"
                          + gm_links(p["name"], p.lat, p.lon, p.addr, sep="<br>"),
                          max_width=260), z_index_offset=1000).add_to(m)
    # Handy: Ein-Finger-Wischen scrollt die Seite, Karte mit zwei Fingern bewegen/zoomen
    js = ("(function w(n){if(!window.L||!L.Browser.mobile||n>100)return;"
          "var mp=null;for(var k in window){try{if(window[k] instanceof L.Map){mp=window[k];break;}}"
          "catch(e){}}if(!mp)return setTimeout(function(){w(n+1);},150);"
          "if(mp._famTouch)return;mp._famTouch=1;mp.dragging.disable();var c=mp.getContainer();"
          "c.addEventListener('touchstart',function(e){if(e.touches.length>1)mp.dragging.enable();});"
          "c.addEventListener('touchend',function(e){if(e.touches.length===0)mp.dragging.disable();});"
          "})(0);")
    touch = MacroElement()
    touch._template = Template("{% macro script(this, kwargs) %}" + js + "{% endmacro %}")
    m.add_child(touch)
    return m, [(la0 + la1) / 2, (lo0 + lo1) / 2], max(3, min(zoom, 14))


# ──────────────────────────────────────────────────────────────────────────────
# Oberfläche
# ──────────────────────────────────────────────────────────────────────────────
st.markdown(
    """<div class="hero"><h1>🚗 Familien-Roadtrip</h1>
<p>Ziel eingeben – und alle familienfreundlichen Pausen-Spots entlang der Strecke entdecken:
Spielplätze, Tierparks, Freizeitparks, Badeseen &amp; mehr. Live aus OpenStreetMap.</p></div>""",
    unsafe_allow_html=True,
)

now = dt.datetime.now(TZ)
P = st.session_state.setdefault("params", dict(
    start="", end="", date=now.date(), time=dt.time(8, 0), kids=(1, 8), radius=5,
    pause_every=120, cats=list(DEFAULT_CATS), only_named=True, pause_len=30, custom=[]))
for term in P["custom"]:
    register_custom(term)

# Nach dem Speichern bleiben alle Eingaben sichtbar, aber gesperrt (auch während der Suche)
locked = st.session_state.get("locked", False)
searching = st.session_state.get("searching", False)

if msg := st.session_state.pop("error", None):
    st.error(msg)

with st.form("trip", enter_to_submit=False):
    c1, c2 = st.columns(2)
    start_q = c1.text_input("🏠 Start", value=P["start"], disabled=locked,
                            placeholder="z. B. München Hbf oder Hauptstraße 1, Köln")
    end_q = c2.text_input("🏁 Reiseziel", value=P["end"], disabled=locked,
                          placeholder="z. B. Gardasee, Italien")
    c3, c4, c7 = st.columns([1, 1, 2.4])
    dep_date = c3.date_input("📅 Abfahrt", value=P["date"], format="DD.MM.YYYY", disabled=locked)
    dep_time = c4.time_input("🕗 Uhrzeit", value=P["time"], step=900, disabled=locked)
    kid_lo, kid_hi = c7.slider(
        "👧🧒 Alter der Kinder (jüngstes bis ältestes)", 0, 16, P["kids"], format="%d J.",
        disabled=locked,
        help="0 = Baby. Passt die Auswahl an: z. B. Wickeltische nur bei Kindern bis 3, "
             "Minigolf ab 5, Kletterwald ab 6 Jahren.")
    c5, c6 = st.columns(2)
    radius_km = c5.slider("↔️ Max. Entfernung von der Route", 1, 15, P["radius"], format="%d km",
                          disabled=locked)
    pause_every = c6.slider("⏸️ Pause etwa alle", 45, 240, P["pause_every"], step=15,
                            format="%d min", disabled=locked)
    with st.expander("🎛️ Was soll angezeigt werden?", expanded=False):
        cats = st.pills(
            "Kategorien antippen (Unpassendes fürs Kinderalter wird automatisch weggelassen)",
            options=list(CATEGORIES), selection_mode="multi", default=P["cats"], disabled=locked,
            format_func=lambda k: f"{CATEGORIES[k]['emoji']} {CATEGORIES[k]['label']}",
        ) or []
        x1, x2 = st.columns([4, 1], vertical_alignment="bottom")
        new_term = x1.text_input("Eigenes hinzufügen", disabled=locked,
                                 key=f"term-{len(P['custom'])}",
                                 placeholder="z. B. Eisdiele, Bauernhof, Barfußpfad")
        add = x2.form_submit_button("➕ Hinzufügen", width="stretch", disabled=locked)
        o1, o2 = st.columns(2)
        only_named = o1.toggle("Nur Orte mit Namen (übersichtlicher)", value=P["only_named"],
                               disabled=locked)
        pause_len = o2.slider("Dauer je Pause", 10, 120, P["pause_len"], step=5,
                              format="%d min", disabled=locked)
    label = ("⏳ Suche läuft …" if searching else
             "✏️ Eingaben bearbeiten" if locked else "💾 Speichern & Spots finden")
    clicked = st.form_submit_button(label, type="secondary" if locked else "primary",
                                    width="stretch", disabled=searching)

values = dict(start=start_q.strip(), end=end_q.strip(), date=dep_date, time=dep_time,
              kids=(kid_lo, kid_hi), radius=radius_km, pause_every=pause_every,
              cats=list(cats), only_named=only_named, pause_len=pause_len)

if not locked and add:
    term = clean_term(new_term)
    if len(term) >= 3:
        P.update(values)
        key = register_custom(term)
        if term.lower() not in [t.lower() for t in P["custom"]]:
            P["custom"].append(term)
        if key not in P["cats"]:
            P["cats"].append(key)
        st.rerun()
    st.warning("Bitte mindestens 3 Buchstaben eingeben.")

if clicked:
    if locked:
        st.session_state.locked = False
        st.rerun()
    P.update(values)
    if not P["start"] or not P["end"]:
        st.warning("Bitte Start und Reiseziel eingeben.")
        st.stop()
    if not cats_for_age(P["cats"], *P["kids"])[0]:
        st.warning("Für dieses Alter passt keine der gewählten Kategorien – bitte mehr auswählen.")
        st.stop()
    st.session_state.update(locked=True, searching=True, result=None)
    st.rerun()


def abort(message: str):
    """Suche abbrechen: Eingaben wieder freigeben und Fehler anzeigen."""
    st.session_state.update(locked=False, searching=False, error=message)
    st.rerun()


if searching:
    kid_lo, kid_hi = P["kids"]
    cats, age_hidden = cats_for_age(P["cats"], kid_lo, kid_hi)
    radius_km = P["radius"]
    with st.status("Plane eure Reise …", expanded=True) as status:
        st.write("📍 Suche Start und Ziel …")
        a = geocode(P["start"])
        b = geocode(P["end"])
        if not a or not b:
            abort(f"Konnte „{P['start'] if not a else P['end']}“ nicht finden. Bitte genauer angeben.")
        st.write("🛣️ Berechne die Route …")
        try:
            route = get_route(a[:2], b[:2])
        except Exception as ex:  # noqa: BLE001
            abort(f"Routenberechnung fehlgeschlagen: {ex}")

        st.write(f"🎈 Suche Spots entlang von {route['distance'] / 1000:.0f} km …")
        idx = downsample_idx(route["cum_d"], 2000)
        pts = list(zip(np.round(route["lat"][idx], 5), np.round(route["lon"][idx], 5)))
        chunk = 60  # ≈ 120 km pro Abfrage
        chunks = [tuple(pts[i:i + chunk + 1]) for i in range(0, max(len(pts) - 1, 1), chunk)]
        chunks = [c for c in chunks if len(c) >= 2]
        bar = st.progress(0.0, text=f"0 von {len(chunks)} Abschnitten")
        elements, failed = [], 0
        _CACHE.update(_chunk_cache())
        with ThreadPoolExecutor(max_workers=3) as ex:
            futs = [ex.submit(fetch_chunk, ch, int(radius_km * 1000), tuple(sorted(cats)), n)
                    for n, ch in enumerate(chunks)]
            for n, fu in enumerate(as_completed(futs), 1):
                try:
                    elements += fu.result()
                except RuntimeError:
                    failed += 1
                bar.progress(n / len(chunks), text=f"{n} von {len(chunks)} Abschnitten")
        _chunk_cache().update(_CACHE)
        bar.empty()

        df = build_spots(elements, cats, route, P["only_named"])
        if not df.empty:
            fits = pd.Series([spot_fits_age(a_, b_, kid_lo, kid_hi)
                              for a_, b_ in zip(df.min_age, df.max_age)], index=df.index)
            df = df[(df.off_km <= radius_km + 0.3) & fits].reset_index(drop=True)
        wiki = {}
        if not df.empty and df.wikipedia.notna().any():
            st.write("📖 Lade Beschreibungen & Bilder …")
            refs = tuple(df[df.wikipedia.notna()].nlargest(60, "score").wikipedia.unique())
            wiki = wiki_batch(refs)
        status.update(label="Fertig – gute Fahrt! 🎉", state="complete", expanded=False)

    st.session_state.result = dict(
        a=a, b=b, route=route, df=df, wiki=wiki, failed=failed, n_chunks=len(chunks),
        departure=dt.datetime.combine(P["date"], P["time"], tzinfo=TZ),
        pause_every=P["pause_every"], pause_len=P["pause_len"], radius=radius_km,
        kids=(kid_lo, kid_hi), age_hidden=age_hidden,
    )
    st.session_state.searching = False
    st.rerun()

res = st.session_state.get("result")
if not res:
    st.info("👆 Gib Start und Reiseziel ein. Die App berechnet die Route und sucht live in "
            "OpenStreetMap nach Spielplätzen, Zoos, Freizeitparks, Bädern, Raststätten mit "
            "Spielplatz und vielem mehr – inklusive Pausenplan.")
    st.markdown('<div class="footer">Daten © OpenStreetMap-Mitwirkende (ODbL) · Routing: OSRM · '
                'Suche: Nominatim · Beschreibungen: Wikipedia</div>', unsafe_allow_html=True)
    st.stop()

route, df, wiki = res["route"], res["df"], res["wiki"]
departure = res["departure"]
if res["failed"]:
    st.warning(f"{res['failed']} von {res['n_chunks']} Streckenabschnitten konnten gerade nicht "
               "geladen werden (Overpass-Server ausgelastet). Einfach nochmal suchen.")

pauses = plan_pauses(df, route["duration"], res["pause_every"], max_detour=res["radius"] * 2.6)
n_p = len(pauses)
arrival = departure + dt.timedelta(seconds=route["duration"] + n_p * res["pause_len"] * 60)

days = (arrival.date() - departure.date()).days
stats = [
    (f"{route['distance'] / 1000:,.0f} km".replace(",", "."), "Strecke"),
    (fmt_dur(route["duration"]), "reine Fahrzeit"),
    (f"{len(df)}", "familienfreundliche Spots"),
    (f"{n_p}", f"Pausen à {res['pause_len']} min"),
    (f"{arrival:%H:%M}" + (f" (+{days})" if days else ""), "Ankunft ca."),
]
st.markdown('<div class="stats">' + "".join(
    f'<div class="stat"><div class="v">{v}</div><div class="l">{l}</div></div>' for v, l in stats)
    + "</div>", unsafe_allow_html=True)


k_lo, k_hi = res.get("kids", (0, 16))
if k_hi == 0:
    age_txt = "ein Baby"
elif k_lo == k_hi:
    age_txt = f"Kinder mit {k_lo} Jahr" + ("en" if k_lo != 1 else "")
else:
    age_txt = f"Kinder von {k_lo}–{k_hi} Jahren"
note = f"👧🧒 Ausgewählt für **{age_txt}**."
if res.get("age_hidden"):
    note += " Ausgeblendet, weil fürs Alter unpassend: " + ", ".join(
        f"{CATEGORIES[c]['emoji']} {CATEGORIES[c]['label']}" for c in res.get("age_hidden", [])) + "."
st.caption(note)


def eta_for(drive_s: float) -> dt.datetime:
    """Ankunftszeit inkl. der geplanten Pausen davor."""
    before = sum(1 for p in pauses if p.drive_s < drive_s - 1)
    return departure + dt.timedelta(seconds=drive_s + before * res["pause_len"] * 60)


tab_map, tab_plan, tab_list, tab_export = st.tabs(
    ["🗺️ Karte", "⏸️ Pausenplan", "📋 Alle Spots", "📥 Export"])

with tab_map:
    st.caption(f"🏠 {res['a'][2]}  →  🏁 {res['b'][2]}")
    fmap, center, zoom = make_map(route, df, pauses, res["a"], res["b"])
    st_folium(fmap, center=center, zoom=zoom, height=540, use_container_width=True,
              returned_objects=[], key=f"map-{res['a'][2]}-{res['b'][2]}")
    if not df.empty:
        counts = df.kat.value_counts()
        st.markdown('<div class="legend">' + "".join(
            f'<span style="background:{CATEGORIES[k]["color"]}">'
            f'{CATEGORIES[k]["emoji"]} {CATEGORIES[k]["label"]}: {v}</span>'
            for k, v in counts.items()) + "</div>", unsafe_allow_html=True)

with tab_plan:
    st.markdown(f"**Vorschlag:** etwa alle {res['pause_every']} Minuten eine Pause an einem "
                "möglichst spannenden Ort mit wenig Umweg. Die Uhrzeiten enthalten die Pausen.")
    last_s, last_km = 0.0, 0.0
    st.markdown(f'<div class="pause"><div class="h">🏠 Abfahrt {departure:%H:%M} Uhr</div>'
                f'{html.escape(res["a"][2])}</div>', unsafe_allow_html=True)
    if not pauses:
        st.info("Für diese Strecke wurde keine Pause nötig oder kein passender Spot gefunden.")
    for i, p in enumerate(pauses, 1):
        st.markdown(f'<div class="drive">🚗 {p.route_km - last_km:.0f} km · '
                    f'{fmt_dur(p.drive_s - last_s)} Fahrt</div>', unsafe_allow_html=True)
        e = eta_for(p.drive_s)
        st.markdown(f'<div class="pause"><div class="h">⏸️ Pause {i} · an ca. {e:%H:%M} – '
                    f'weiter ca. {e + dt.timedelta(minutes=res["pause_len"]):%H:%M}</div></div>',
                    unsafe_allow_html=True)
        st.markdown(spot_card(p, e, wiki.get(p.wikipedia)), unsafe_allow_html=True)
        # Alternativen in der Nähe
        alt = df[(df.drive_s - p.drive_s).abs() < 20 * 60][lambda x: x.osm != p.osm]
        if not alt.empty:
            with st.expander(f"Alternativen rund um Pause {i} ({len(alt)})"):
                for r in alt.nlargest(6, "score").sort_values("route_km").itertuples():
                    c = CATEGORIES[r.kat]
                    st.markdown(f"{c['emoji']} **{r.name}** · {c['label']} · km {r.route_km:.0f} · "
                                f"≈ {r.detour_km:.1f} km Umweg · "
                                f"[⭐ Bilder & Bewertungen]({place_link(r.name, r.lat, r.lon, r.addr)})"
                                f" · [🧭 Route]({nav_link(r.name, r.lat, r.lon, r.addr)})")
        last_s, last_km = p.drive_s, p.route_km
    st.markdown(f'<div class="drive">🚗 {route["distance"] / 1000 - last_km:.0f} km · '
                f'{fmt_dur(route["duration"] - last_s)} Fahrt</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="pause"><div class="h">🏁 Ankunft ca. {arrival:%H:%M} Uhr</div>'
                f'{html.escape(res["b"][2])}</div>', unsafe_allow_html=True)

@st.fragment
def spot_list():
    if df.empty:
        st.info("Keine Spots gefunden. Vergrößere die Entfernung zur Route oder wähle mehr Kategorien.")
    else:
        found = sorted(df.kat.unique(), key=MATCH_ORDER.index)
        show_cats = st.pills(
            "Kategorien filtern (antippen zum Ein-/Ausblenden)", options=found,
            selection_mode="multi", default=found, key=f"flt-{len(df)}-{'-'.join(found)}",
            format_func=lambda k: f"{CATEGORIES[k]['emoji']} {CATEGORIES[k]['label']}") or []
        sort = st.segmented_control(
            "Sortierung", ["Entlang der Route", "Empfehlung", "Wenigster Umweg"],
            default="Entlang der Route") or "Entlang der Route"
        more = st.expander("🔧 Weitere Filter: Umweg, Streckenabschnitt, Suche")
        f2, f4 = more.columns(2)
        max_det = f2.slider("Max. Umweg", 0.5, float(max(1.0, math.ceil(df.detour_km.max()))),
                            float(max(1.0, math.ceil(df.detour_km.max()))), step=0.5,
                            format="%.1f km")
        query = f4.text_input("Suche", placeholder="Name, Ort …")
        total_km = int(math.ceil(route["distance"] / 1000))
        km_lo, km_hi = more.slider(
            "Streckenabschnitt (km)",
            0, total_km, (0, total_km))
        flt = df[df.kat.isin(show_cats) & (df.detour_km <= max_det)
                 & df.route_km.between(km_lo, km_hi)]
        if query:
            ql = query.lower()
            flt = flt[flt.name.str.lower().str.contains(ql, regex=False)
                      | flt.addr.str.lower().str.contains(ql, regex=False)]
        flt = {"Entlang der Route": flt.sort_values("route_km"),
               "Empfehlung": flt.sort_values("score", ascending=False),
               "Wenigster Umweg": flt.sort_values("detour_km")}[sort]
        per_page = 25
        pages = max(1, math.ceil(len(flt) / per_page))
        pc1, pc2 = st.columns([3, 1])
        pc1.markdown(f"**{len(flt)} Spots** gefunden")
        page = pc2.number_input("Seite", 1, pages, 1, label_visibility="collapsed") if pages > 1 else 1
        for _, r in flt.iloc[(page - 1) * per_page: page * per_page].iterrows():
            st.markdown(spot_card(r, eta_for(r.drive_s), wiki.get(r.wikipedia)),
                        unsafe_allow_html=True)
        if pages > 1:
            st.caption(f"Seite {page} von {pages}")


with tab_list:
    spot_list()

with tab_export:
    if df.empty:
        st.info("Nichts zu exportieren.")
    else:
        out = df.assign(
            Kategorie=df.kat.map(lambda c: CATEGORIES[c]["label"]),
            Ausstattung=df.chips.map(" | ".join),
            Google=[place_link(n, a, b, ad) for n, a, b, ad in zip(df.name, df.lat, df.lon, df.addr)],
            Navigation=[nav_link(n, a, b, ad) for n, a, b, ad in zip(df.name, df.lat, df.lon, df.addr)],
            Fahrzeit=df.drive_s.map(fmt_dur),
        )[["name", "Kategorie", "route_km", "Fahrzeit", "off_km", "detour_km", "addr",
           "Ausstattung", "website", "Google", "Navigation", "lat", "lon"]].rename(columns={
               "name": "Name", "route_km": "km ab Start", "off_km": "Abstand zur Route (km)",
               "detour_km": "Umweg ca. (km)", "addr": "Adresse", "website": "Website"})
        st.dataframe(out.round(1), width="stretch", hide_index=True, height=420,
                     column_config={"Navigation": st.column_config.LinkColumn(display_text="🧭 Route"),
                                    "Google": st.column_config.LinkColumn(
                                        "Google Maps", display_text="⭐ Bewertungen"),
                                    "Website": st.column_config.LinkColumn()})
        st.download_button("⬇️ Als CSV herunterladen (z. B. für Excel)",
                           out.to_csv(index=False, sep=";").encode("utf-8-sig"),
                           file_name="familien-spots.csv", mime="text/csv")

st.markdown('<div class="footer">Daten live: © OpenStreetMap-Mitwirkende (ODbL) · Routing: OSRM · '
            'Suche: Nominatim · Beschreibungen: Wikipedia · Fahrzeiten ohne Stau, '
            'Öffnungszeiten bitte vor Ort prüfen.</div>', unsafe_allow_html=True)
