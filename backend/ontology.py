"""Evidence for an opinionated map vocabulary; never silently changes the schema."""

import json
import re
from math import isfinite
from threading import Lock
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import store

CACHE = store.DATA_DIR / "ontology_evidence.json"
_cache_lock = Lock()
ENDPOINT = "https://query.wikidata.org/sparql"

EMOJI = dict(location="📍", building="🏠", room="🚪", boundary="▱", wall="🧱", floor="▤",
             furniture="🪑", cupboard="🗄️", chest_of_drawers="🗄️", wardrobe="🚪", bookcase="📚",
             desk="🖥️", table="🪵", rack="🗄️", plant_pot="🪴", surface="▰", shelf="▬",
             drawer="📥", clothes_rail="🧥", container="📦", object="🔹", item="🔹", device="🖥️",
             router="📡", network="🌐", workstation="💻", iot="🔌", lan_device="📶",
             hypervisor="🗄️", os="⚙️", vm="💻", lxc="📦", podman="📦", docker="📦",
             app="🧩", electrical="⚡", water="💧")

# Reviewed families, not fuzzy string similarity. Above alone does not imply contact,
# and the inverse pair 'has part'/'part of' must not be merged.
ALIASES = {
    "Vertical position": ("above", "vertically above", "over"),
    "Supported placement": ("on top of", "sitting on", "rests on", "supported by"),
    "Spatial occupancy": ("located in", "situated in", "located within"),
    "Connectivity": ("connects with", "connected to", "connected with"),
}


def histogram(rows, assignments=None):
    rows = sorted(rows, key=lambda row: (-row["count"], row["id"]))
    drops = [a["count"] - b["count"] for a, b in zip(rows, rows[1:])]
    # Earliest occurrence of the largest positive adjacent drop in absolute count.
    cut = drops.index(max(drops)) + 1 if drops and max(drops) > 0 else None
    groups = {}
    assignments = assignments or {}
    for row in rows:
        label = row["label"].strip().casefold()
        suggested = next((name for name, aliases in ALIASES.items() if label in aliases), None)
        key = assignments.get(row["id"], suggested)
        if key:
            groups.setdefault(key, []).append(row)
    return {"rows": rows, "cut": cut, "groups": [
        {"family": key, "representative": members[0], "members": members}
        for key, members in groups.items()
    ]}


def sparql(qid, mode, subclasses=()):
    if not re.fullmatch(r"Q[1-9][0-9]*", qid):
        raise ValueError("Expected a Wikidata QID")
    seed = f"wd:{qid}"
    if mode == "classes":
        body = f"?item wdt:P279 {seed} ; wikibase:sitelinks ?count ."
    elif mode == "neighbors":
        body = f"""
          {{ {seed} ?claim ?item . }} UNION {{ ?item ?claim {seed} . }}
          ?property wikibase:directClaim ?claim .
          ?item wikibase:sitelinks ?count .
          FILTER(?item != {seed})
        """
    elif mode == "properties":
        values = " ".join(f"wd:{item}" for item in [qid, *list(subclasses)[:100]]
                          if re.fullmatch(r"Q[1-9][0-9]*", item))
        body = f"""
          {{ SELECT ?item (COUNT(DISTINCT ?subject) AS ?count) WHERE {{
             hint:Query hint:optimizer "None" .
             VALUES ?subject {{ {values} }}
             ?subject ?claim ?value .
             FILTER(isIRI(?value) && STRSTARTS(STR(?value), "http://www.wikidata.org/entity/Q"))
             ?item wikibase:directClaim ?claim .
          }} GROUP BY ?item }}
        """
    else:
        raise ValueError("Unknown evidence mode")
    return f"""
      SELECT ?item ?itemLabel ?count WHERE {{
        {{ SELECT DISTINCT ?item ?count WHERE {{ {body} }}
          ORDER BY DESC(?count) ?item LIMIT 100 }}
        SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
      }} ORDER BY DESC(?count) ?item
    """


def cached(qid, mode):
    sparql(qid, mode)
    return store.load_json(CACHE, {}).get(f"{qid}:{mode}")


def assign_group(qid, mode, item, group):
    sparql(qid, mode)
    with _cache_lock:
        snapshots = store.load_json(CACHE, {})
        data = snapshots.get(f"{qid}:{mode}")
        if data is None or not any(row["id"] == item for row in data["rows"]):
            raise KeyError(item)
        assignments = data.setdefault("assignments", {})
        assignments[item] = group.strip()
        data.update(histogram(data["rows"], assignments))
        store.save_json(CACHE, snapshots)
        return data


def refresh(qid, mode):
    sparql(qid, mode)
    subclasses = []
    if mode == "properties":
        classes = cached(qid, "classes")
        if classes is None:
            classes = refresh(qid, "classes")
        subclasses = [row["id"] for row in classes["rows"]]
    query = sparql(qid, mode, subclasses)
    request = Request(f"{ENDPOINT}?{urlencode({'query': query, 'format': 'json'})}", headers={
        "Accept": "application/sparql-results+json",
        "User-Agent": "Atelier-Oikos/1.0 (local habitat ontology explorer)",
    })
    with urlopen(request, timeout=22) as response:
        bindings = json.load(response)["results"]["bindings"]
    rows = [{"id": b["item"]["value"].rsplit("/", 1)[-1], "label": b["itemLabel"]["value"],
             "count": int(b["count"]["value"])} for b in bindings]
    with _cache_lock:
        all_results = store.load_json(CACHE, {})
        key = f"{qid}:{mode}"
        assignments = all_results.get(key, {}).get("assignments", {})
        data = {"seed": qid, "mode": mode, "query": query, "assignments": assignments, **histogram(rows, assignments)}
        all_results[key] = data
        store.save_json(CACHE, all_results)
    return data


def coordinate_valid(value, limit):
    return type(value) in (int, float) and isfinite(value) and -limit <= value <= limit


def map_requirements(house):
    building = house.get("building") or {}
    bid = building.get("id", "bldg-main")
    gaps = []

    def add(node, field, label):
        gaps.append({"node_id": node, "field": field, "label": label})

    if not (coordinate_valid(building.get("latitude"), 90) and coordinate_valid(building.get("longitude"), 180)):
        add(bid, "coordinate", "Set the building’s latitude and longitude")
    heading = building.get("bearing")
    if building.get("shape") != "spherical" and not (
        type(heading) in (int, float) and isfinite(heading) and 0 <= heading < 360
    ):
        add(bid, "bearing", "Set the building’s clockwise bearing from true north")
    floors = {f["floor_id"] for f in house.get("floors") or []}
    for area in house.get("areas") or []:
        if area.get("floor_id") not in floors:
            add(f"area:{area['area_id']}", "floor_id", f"Assign {area['name']} to an existing floor")
        if store.room_floor_slot(area) is None:
            add(f"area:{area['area_id']}", "floor_surface", f"Confirm a floor surface for {area['name']}")
    gaps.extend(store.missing_furniture_slots(house))
    return gaps
