#!/usr/bin/env python3
"""Replace broken Wikimedia Commons thumbnail URLs in OSM `image` tags with the
file's description page on Commons.

    image=https://upload.wikimedia.org/wikipedia/commons/thumb/e/e9/Foo.jpg/800px-Foo.jpg
 -> image=https://commons.wikimedia.org/wiki/File:Foo.jpg

If the element has no `wikimedia_commons=*` yet, the link is moved there instead,
and if `wikimedia_commons=*` already names the same file, image=* is just removed:

 -> wikimedia_commons=File:Foo.jpg   (and image=* is removed)

Elements whose thumbnail still works are not touched, so no version is bumped
without need.

Wikimedia only serves thumbnails in a fixed set of widths (and, for bitmaps, no wider
than the original); other hotlinked thumbnails return HTTP 400. The description page
also carries author and license information, which a bare thumbnail does not.

Only the `image` key is touched, only if its *whole* value is a single Commons
thumbnail URL, and only if that thumbnail no longer works. Everything else is left alone.

Load on external services is kept low:
  * Overpass: one query per run, restricted to an area, returning tags only.
  * Wikimedia: whether a thumbnail works is decided from its width, without fetching
    it; existence, renames and original size come from the API in batches of 50
    titles with `maxlag`, sequentially, only for this run's group.
  * OSM API: elements are fetched with multi-fetch calls, all edits go into one changeset,
    picked to lie as close together as possible so its bounding box stays small.

Runs as a dry run unless `--apply` is given.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import quote, unquote

import requests

REPO_URL = "https://github.com/habi/openstreetmap-wikimedia-thumbnail-correction-helper"


def commit_hash() -> str:
    """Short hash of the running version: from GitHub Actions, else from the checkout."""
    sha = os.environ.get("GITHUB_SHA")
    if not sha:
        try:
            sha = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=os.path.dirname(os.path.abspath(__file__)),
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            sha = "unknown"
    return sha[:7]


# Sent as HTTP User-Agent and used as created_by=* on changesets.
USER_AGENT = f"owtch@{commit_hash()} ({REPO_URL})"
OVERPASS_URL = os.environ.get("OVERPASS_URL", "https://overpass-api.de/api/interpreter")
OSM_API = os.environ.get("OSM_API", "https://api.openstreetmap.org/api/0.6")
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
TAGINFO_API = "https://taginfo.openstreetmap.org/api/4/key/values"
# Name Suggestion Index (https://github.com/osmlab/name-suggestion-index), current major version
NSI_URL = "https://cdn.jsdelivr.net/npm/name-suggestion-index@8/dist/json/nsi.min.json"

CHANGESET_COMMENT = (
    "Fix broken Wikimedia Commons thumbnail URLs in image=*: link the file description "
    "page on Commons, or move it to wikimedia_commons=* where that is not set yet"
)
DISCUSSION_URLS = "https://c.osm.org/t/148079;https://c.osm.org/t/150816"
DOCUMENTATION_URL = "https://wiki.openstreetmap.org/wiki/Automated_edits/Habi/Bots"

# The whole value must be exactly one Commons thumbnail URL. The file name is taken
# from the directory segment, not the last segment, as thumbnail names vary
# (800px-X.jpg, 800px-X.svg.png, page1-800px-X.pdf.jpg, ...).
THUMB_RE = re.compile(
    r"^https?://upload\.wikimedia\.org/wikipedia/commons/thumb/"
    r"(?P<h1>[0-9a-f])/(?P<h2>[0-9a-f]{2})/(?P<name>[^/?#]+)/(?P<thumb>[^/?#]+)$"
)
# Thumbnail widths Wikimedia serves to external requests, see
# https://www.mediawiki.org/wiki/Common_thumbnail_sizes (T414805)
STANDARD_WIDTHS = {20, 40, 60, 120, 250, 330, 500, 960, 1280, 1920, 3840}
WIDTH_RE = re.compile(r"(?:^|-)(\d+)px-")
# Same constraint in Overpass regex syntax (pre-filter only, THUMB_RE decides).
OVERPASS_REGEX = r"^https?://upload\\.wikimedia\\.org/wikipedia/commons/thumb/"


def log(*args):
    print(*args, file=sys.stderr, flush=True)


IN_ACTIONS = os.environ.get("GITHUB_ACTIONS") == "true"


def log_group(title: str, lines: list[str]):
    """Log a list, collapsible in the GitHub Actions log."""
    if IN_ACTIONS:
        log(f"::group::{title}")
    else:
        log(f"\n{title}")
    for line in lines:
        log(f"  {line}")
    if IN_ACTIONS:
        log("::endgroup::")


def osm_url(ref: str) -> str:
    return f"https://www.openstreetmap.org/{ref}"


def session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def request_with_retry(s: requests.Session, method: str, url: str, *, tries: int = 4, **kw):
    """Retry on rate limiting / overload / connection problems with exponential backoff."""
    delay = 30
    timeout = kw.pop("timeout", 360)
    for attempt in range(1, tries + 1):
        try:
            r = s.request(method, url, timeout=timeout, **kw)
        except (requests.ConnectionError, requests.Timeout) as e:
            if attempt == tries:
                raise
            log(f"  {type(e).__name__} for {url}, retrying in {delay}s")
            time.sleep(delay)
            delay *= 2
            continue
        if r.status_code not in (429, 502, 503, 504) or attempt == tries:
            r.raise_for_status()
            return r
        wait = int(r.headers.get("Retry-After", delay))
        log(f"  {r.status_code} from {url}, retrying in {wait}s")
        time.sleep(wait)
        delay *= 2


# --- URL handling -----------------------------------------------------------


@dataclass(frozen=True)
class Thumb:
    name: str  # Commons file name, with underscores
    width: int


def parse_thumb_url(url: str) -> Thumb | None:
    """Return file name and width of a Commons thumbnail URL, else None. A trailing
    query such as ?20140418104338 or ?uselang=fr is ignored."""
    m = THUMB_RE.match(re.sub(r"\?[^/?#;]*$", "", url.strip()))
    if not m:
        return None
    w = WIDTH_RE.search(unquote(m["thumb"]))
    if not w:
        return None
    name = unquote(m["name"])
    # Commons stores files under md5(name)[0]/md5(name)[0:2]. If that doesn't match,
    # we didn't decode the name correctly (or the URL is odd), so don't touch it.
    digest = hashlib.md5(name.encode("utf-8")).hexdigest()
    if m["h1"] != digest[0] or m["h2"] != digest[:2]:
        return None
    return Thumb(name, int(w[1]))


def is_broken(thumb: Thumb, info: dict) -> bool:
    """Whether Wikimedia refuses to serve this thumbnail. `info` is the file's imageinfo."""
    if thumb.width not in STANDARD_WIDTHS:
        return True
    # Bitmaps are not upscaled; asking for more than the original gives a 400.
    return info.get("mediatype") == "BITMAP" and thumb.width > info.get("width", thumb.width)


def commons_page_url(filename: str) -> str:
    """https://commons.wikimedia.org/wiki/File:<name>, escaping only what breaks a URL."""
    name = filename.replace(" ", "_")
    name = "".join(quote(c) if c in '%?#"<>[]{}|\\^`' else c for c in name)
    return f"https://commons.wikimedia.org/wiki/File:{name}"


# --- Overpass ---------------------------------------------------------------


def overpass_query(area: str) -> str:
    if area and area.lower() != "world":
        scope = f'area["ISO3166-1"="{area}"][admin_level=2]->.a;\n'
        selector = f'nwr(area.a)["image"~"{OVERPASS_REGEX}"];'
    else:
        scope = ""
        selector = f'nwr["image"~"{OVERPASS_REGEX}"];'
    return f"[out:json][timeout:600];\n{scope}{selector}\nout tags center;"


def find_candidates(s: requests.Session, area: str) -> list[dict]:
    query = overpass_query(area)
    log(f"Overpass query:\n{query}")
    r = request_with_retry(s, "POST", OVERPASS_URL, data={"data": query}, timeout=660)
    elements = r.json()["elements"]
    log(f"Overpass returned {len(elements)} elements")
    return elements


# --- SVG / logo check --------------------------------------------------------
#
# Thumbnails of SVG files are often logos (e.g. image=…/Aral_Logo.svg/220px-Aral_Logo.svg.png
# on an Aral fuel station). They are not edited for now, only flagged in the log, with
# whether the element's brand/operator/… is in the Name Suggestion Index.


def is_svg(thumb: Thumb) -> bool:
    return thumb.name.lower().endswith(".svg")


def load_nsi(s: requests.Session) -> dict[tuple[str, ...], dict[str, str]] | None:
    """Index of the NSI, {key: {category tag: "Name (NSI category)"}}, with keys
    (tag, wikidata id) for all *:wikidata tags, and
    ("brand", key=value of the category, lower-case brand) as a fallback for elements
    that have brand=* but no brand:wikidata=*."""
    try:
        r = request_with_retry(s, "GET", NSI_URL, timeout=120)
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        log(f"Could not load the Name Suggestion Index: {e}")
        return None
    log(f"Loaded Name Suggestion Index {data.get('_meta', {}).get('version', '?')}")
    index = {}
    for path, category in data["nsi"].items():
        main_tag = "=".join(path.split("/")[1:3])  # brands/amenity/fuel -> amenity=fuel
        for item in category.get("items", []):
            label = f"{item.get('displayName', item.get('id'))} ({path})"
            tags = item.get("tags", {})
            for k, v in tags.items():
                if k.endswith("wikidata"):
                    index.setdefault((k, v), {}).setdefault(main_tag, label)
            if path.startswith("brands/") and tags.get("brand"):
                index.setdefault(("brand", main_tag, tags["brand"].lower()), {main_tag: label})
    return index


def nsi_matches(tags: dict[str, str], nsi: dict[tuple[str, ...], dict[str, str]]) -> list[str]:
    """NSI entries matching any of the element's *:wikidata tags (same key and value),
    else its brand=* within the same NSI category (e.g. amenity=fuel). Entries in the
    category of the element (e.g. brands/amenity/fuel for amenity=fuel) are preferred."""
    element_tags = {f"{k}={v}" for k, v in tags.items()}

    def best(labels: dict[str, str]) -> str:
        return next((label for tag, label in labels.items() if tag in element_tags), next(iter(labels.values())))

    found = [
        f"{k}={v}: {best(nsi[(k, v)])}"
        for k, v in sorted(tags.items())
        if k.endswith("wikidata") and (k, v) in nsi
    ]
    if not found and tags.get("brand"):
        for tag in sorted(element_tags):
            key = ("brand", tag, tags["brand"].lower())
            if key in nsi:
                found.append(f"brand={tags['brand']} (no brand:wikidata): {best(nsi[key])}")
    return found


def svg_flag(ref: str, thumb: Thumb, tags: dict[str, str], nsi: dict | None) -> str:
    """Report for an element with an SVG thumbnail, which is not edited: logo and NSI
    hints, and what would be changed (from the URL alone, not checked on Commons)."""
    hints = []
    if "logo" in thumb.name.lower():
        hints.append("file name says logo")
    if nsi is None:
        hints.append("NSI not checked")
    else:
        hints += [f"in NSI as {m}" for m in nsi_matches(tags, nsi)] or ["not in NSI"]
    lines = [f"{osm_url(ref)}  File:{thumb.name}  [{'; '.join(hints)}]"]
    if thumb.width in STANDARD_WIDTHS:  # SVGs scale to any size, so this one works
        lines.append(f"      image={tags['image']}  (standard width, still works: no change)")
    else:
        lines += diff_lines(tags, tag_changes(tags, thumb.name))
    return "\n".join(lines)


# --- Grouping ----------------------------------------------------------------

Pos = tuple[float, float]  # lat, lon


def element_pos(e: dict) -> Pos | None:
    """Position of an Overpass element (`out center` gives ways/relations a center)."""
    if "lat" in e:
        return e["lat"], e["lon"]
    if "center" in e:
        return e["center"]["lat"], e["center"]["lon"]
    return None


def bbox(points) -> tuple[float, float, float, float]:
    lats, lons = zip(*points)
    return min(lats), min(lons), max(lats), max(lons)


def bbox_size(box) -> float:
    """Squared diagonal of a bounding box, in (roughly) degrees of latitude."""
    s, w, n, e = box
    return (n - s) ** 2 + ((e - w) * math.cos(math.radians((n + s) / 2))) ** 2


def bbox_km(box) -> str:
    s, w, n, e = box
    return f"{(e - w) * 111.32 * math.cos(math.radians((n + s) / 2)):.1f} km x {(n - s) * 110.57:.1f} km"


def hilbert_index(pos: Pos, order: int = 16) -> int:
    """Position along a Hilbert curve over the globe; nearby points get nearby indices."""
    n = 1 << order
    x = min(int((pos[1] + 180) / 360 * n), n - 1)
    y = min(int((pos[0] + 90) / 180 * n), n - 1)
    d, s = 0, n >> 1
    while s:
        rx, ry = int(x & s > 0), int(y & s > 0)
        d += s * s * ((3 * rx) ^ ry)
        if not ry:
            if rx:
                x, y = n - 1 - x, n - 1 - y
            x, y = y, x
        s >>= 1
    return d


def compact_group(points: dict, k: int) -> list:
    """Pick `k` of the `points` ({key: (lat, lon)}) with a bounding box as small as possible.

    Candidates are every run of k consecutive points along a Hilbert curve, and the k
    nearest neighbours of the best run's center; the smallest bounding box wins."""
    keys = sorted(points, key=lambda key: (hilbert_index(points[key]), key))
    if len(keys) <= k:
        return keys
    if k <= 0:
        return []
    best = min(
        (keys[i : i + k] for i in range(len(keys) - k + 1)),
        key=lambda run: bbox_size(bbox(points[key] for key in run)),
    )
    s, w, n, e = bbox(points[key] for key in best)
    lat, lon, scale = (n + s) / 2, (e + w) / 2, math.cos(math.radians((n + s) / 2))
    nearest = sorted(
        keys, key=lambda key: (points[key][0] - lat) ** 2 + ((points[key][1] - lon) * scale) ** 2
    )[:k]
    return min((best, nearest), key=lambda g: bbox_size(bbox(points[key] for key in g)))


# --- taginfo pre-check ---------------------------------------------------------
#
# taginfo has a daily snapshot of all image=* values. Asking it first (a few small
# requests, no load on Overpass or the OSM API) tells whether there is anything to
# do at all, and whether new broken links appeared since the last run.


def looks_fixable(value: str) -> bool:
    """A broken (non-standard width) thumbnail of a non-SVG file, from the URL alone."""
    t = parse_thumb_url(value)
    return bool(t) and not is_svg(t) and t.width not in STANDARD_WIDTHS


def taginfo_fixable(s: requests.Session) -> set[str] | None:
    """All image=* values in OSM that look like fixable broken thumbnails, or None if
    taginfo can't be reached."""
    values, page = [], 1
    try:
        while True:
            params = {"key": "image", "query": "commons/thumb", "rp": 999, "page": page,
                      "sortname": "value", "sortorder": "asc"}
            data = request_with_retry(s, "GET", TAGINFO_API, params=params, timeout=60).json()
            values += [v["value"] for v in data["data"]]
            if not data["data"] or len(values) >= data["total"]:
                break
            page += 1
            time.sleep(1)
    except (requests.RequestException, ValueError, KeyError) as e:
        log(f"Could not ask taginfo ({e}), querying Overpass anyway")
        return None
    fixable = {v for v in values if looks_fixable(v)}
    log(
        f"taginfo (data until {data.get('data_until', '?')[:10]}): {len(values)} Commons thumbnail "
        f"values in image=*, {len(fixable)} of them broken and fixable"
    )
    return fixable


def load_state(path: str | None) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except (TypeError, OSError, ValueError):
        return {}


def save_state(path: str | None, state: dict):
    if path:
        with open(path, "w") as f:
            json.dump(state, f)


def skip_reason(fixable: set[str] | None, last: dict | None) -> str | None:
    """Why the Overpass query can be skipped this run, or None if it is needed."""
    if fixable is None:
        return None
    if not fixable:
        return "taginfo lists no broken Commons thumbnail links anywhere"
    if last and last.get("clean") and fixable <= set(last.get("fixable", [])):
        return (
            f"the last run in this area ({last.get('time', '?')[:16]}) found nothing to edit, "
            "and taginfo lists no new broken links since"
        )
    return None


# --- Commons ----------------------------------------------------------------


def lookup_commons_files(s: requests.Session, names: list[str]) -> dict[str, tuple[str, dict]]:
    """For up to 50 file names, return {name: (current name, imageinfo)}, following
    redirects of renamed files. Files that don't exist are left out."""
    assert len(names) <= 50
    params = {
        "action": "query",
        "format": "json",
        "formatversion": "2",
        "redirects": "1",
        "prop": "imageinfo",
        "iiprop": "size|mediatype",
        "maxlag": "5",
        "titles": "|".join("File:" + n for n in names),
    }
    while True:
        r = request_with_retry(s, "GET", COMMONS_API, params=params, timeout=60)
        data = r.json()
        if data.get("error", {}).get("code") != "maxlag":
            break
        wait = int(r.headers.get("Retry-After", 5))
        log(f"  Commons lagged, waiting {wait}s")
        time.sleep(wait)
    q = data["query"]
    # Follow the chain: requested -> normalized -> redirected -> page
    normalized = {x["from"]: x["to"] for x in q.get("normalized", [])}
    redirects = {x["from"]: x["to"] for x in q.get("redirects", [])}
    pages = {
        p["title"]: (p.get("imageinfo") or [{}])[0]
        for p in q.get("pages", [])
        if not p.get("missing") and not p.get("invalid") and p.get("ns") == 6
    }
    result = {}
    for name in names:
        t = "File:" + name
        t = normalized.get(t, t)
        t = redirects.get(t, t)
        if t in pages:
            result[name] = (t[len("File:") :].replace(" ", "_"), pages[t])
    return result


# --- OSM API ----------------------------------------------------------------


@dataclass
class Edit:
    elem: ET.Element
    old: str  # the broken image=* value
    changes: dict[str, str | None]  # new tag values, None = remove the tag

    def describe(self) -> list[str]:
        return [f"{k} removed" if v is None else f"{k}={v}" for k, v in self.changes.items()]

    @property
    def ref(self) -> str:
        return f"{self.elem.tag}/{self.elem.get('id')}"


def same_file(a: str, b: str) -> bool:
    """Whether two Commons file references (title, File: title or URL) name the same file."""

    def norm(ref: str) -> str:
        ref = unquote(ref.strip()).replace("_", " ")
        ref = re.sub(r"^https?://commons\.(m\.)?wikimedia\.org/wiki/", "", ref)
        ref = re.sub(r"^(File|Image):", "", ref, flags=re.IGNORECASE).strip()
        return ref[:1].upper() + ref[1:]  # MediaWiki ignores the case of the first letter

    return norm(a) == norm(b)


def tag_changes(tags: dict[str, str], filename: str, *aliases: str) -> dict[str, str | None]:
    """Fix a broken image=* link to the Commons file `filename` (also known as
    `aliases`, e.g. its name before a rename):

    * wikimedia_commons=* not set: move the link there, as File:<title> with spaces
      like the OSM wiki examples;
    * wikimedia_commons=* names the same file: image=* is redundant, remove it;
    * wikimedia_commons=* names something else: link the description page in image=*.
    """
    commons = tags.get("wikimedia_commons", "").strip()
    if not commons:
        return {"image": None, "wikimedia_commons": "File:" + filename.replace("_", " ")}
    if any(same_file(commons, name) for name in (filename, *aliases)):
        return {"image": None}
    return {"image": commons_page_url(filename)}


def other_image_keys(tags: dict[str, str]) -> list[str]:
    """Further image tags on the element, e.g. image:0=*, image:1=*, image_1=*."""
    return sorted(k for k, v in tags.items() if k.startswith(("image:", "image_")) and v.strip())


def diff_lines(tags: dict[str, str], changes: dict[str, str | None]) -> list[str]:
    """What `changes` would do to an element, as indented -/+ lines; if image=* is
    removed, the first further image:*/image_* tag would move to image=* (see #2)."""
    if changes.get("image") is not None:
        return [f"    - image={tags['image']}", f"    + image={changes['image']}"]
    if "wikimedia_commons" in changes:
        lines = [
            f"    - image={tags['image']}",
            f"    + wikimedia_commons={changes['wikimedia_commons']}  (moved from image)",
        ]
    else:
        lines = [f"    - image={tags['image']}  (same file as wikimedia_commons={tags['wikimedia_commons']})"]
    others = other_image_keys(tags)
    if others:
        first = others[0]
        lines += [f"    - {first}={tags[first]}", f"    + image={tags[first]}  (moved from {first})"]
        lines += [f"      {k}={tags[k]}  (kept)" for k in others[1:]]
    return lines


def other_images_plan(ref: str, tags: dict[str, str], changes: dict[str, str | None]) -> str | None:
    """If image=* would be removed although the element has further image:*/image_*
    tags, describe what would be done (not done for now, see #2), else None."""
    if changes.get("image", "") is not None or not other_image_keys(tags):
        return None
    return "\n".join([osm_url(ref), *diff_lines(tags, changes)])


# --- Notifying mappers --------------------------------------------------------
#
# Mappers who added a now-broken link recently get (for now: would get) a friendly
# comment on the changeset where they added it. Wikimedia started refusing
# non-standard thumbnail widths on 2026-04-23 (T414805); links added up to a year
# before that are considered recent.

RESTRICTION_DATE = "2026-04-23"
NOTIFY_SINCE = "2025-04-23"
README_URL = REPO_URL + "#readme"


@dataclass
class Notice:
    changeset: int
    user: str
    added: str  # timestamp of the version that added the link
    refs: list[str] = field(default_factory=list)


def link_added_in(s: requests.Session, kind: str, id_: int, image: str) -> ET.Element | None:
    """The version of the element in which image=* got its current value."""
    r = request_with_retry(s, "GET", f"{OSM_API}/{kind}/{id_}/history", timeout=60)
    first = None
    for version in reversed(list(ET.fromstring(r.content))):
        if not any(t.get("k") == "image" and t.get("v") == image for t in version.findall("tag")):
            break
        first = version
    return first


def comment_text(notice: Notice, bot_changeset: int | None = None) -> str:
    """Changeset comment for a mapper who added links that are now broken. Explains
    the change at Wikimedia; does not suggest the mapper did anything wrong."""
    elements = "\n".join(f"- {osm_url(ref)}" for ref in notice.refs)
    where = (
        f"https://www.openstreetmap.org/changeset/{bot_changeset}"
        if bot_changeset
        else "the bot's changeset"
    )
    one = len(notice.refs) == 1
    before = (
        f" When you added {'it, this link' if one else 'them, these links'} worked fine."
        if notice.added[:10] < RESTRICTION_DATE
        else ""
    )
    return (
        f"Hello {notice.user},\n\n"
        "thank you for adding photos to OpenStreetMap! This is a short note about a change at "
        "Wikimedia Commons that affects image links you added in this changeset.\n\n"
        "Since April 2026, Wikimedia Commons only serves thumbnails "
        "(upload.wikimedia.org/…/thumb/…) in a few standard widths; links to other widths "
        f"no longer show the picture.{before} Nothing needs to be done on your side.\n\n"
        f"To keep the {'photo' if one else 'photos'} visible, the "
        f"{'link on this element was' if one else 'links on these elements were'} updated in {where}, "
        "to the file's page on Commons (or moved to wikimedia_commons=*), which also shows the "
        "author and license:\n"
        f"{elements}\n\n"
        "For future edits, a link to the Commons file page, or wikimedia_commons=File:…, keeps "
        f"working. More background: {README_URL}\n\n"
        "This is an automated note; feel free to reply here if you have questions."
    )


def fetch_osm_elements(s: requests.Session, kind: str, ids: list[int]) -> list[ET.Element]:
    out = []
    for i in range(0, len(ids), 100):
        chunk = ids[i : i + 100]
        r = s.get(f"{OSM_API}/{kind}s", params={f"{kind}s": ",".join(map(str, chunk))}, timeout=120)
        if r.status_code == 404 and len(chunk) > 1:
            # One of them vanished; fall back to fetching individually.
            for one in chunk:
                out += fetch_osm_elements(s, kind, [one])
            continue
        if r.status_code in (404, 410):
            continue
        r.raise_for_status()
        out += [e for e in ET.fromstring(r.content) if e.tag == kind and e.get("visible") != "false"]
    return out


@dataclass
class Report:
    """What happened to every element the bot looked at, for the log and job summary."""

    edits: list[Edit]
    working: list[str]  # still served, left alone
    not_found: list[str]  # file deleted on Commons
    changed: list[str]  # image=* changed since the Overpass snapshot
    unchecked: int  # not looked at because of --max-edits
    svg: list[str] = field(default_factory=list)  # SVG thumbnails (often logos), not edited
    other_images: list[str] = field(default_factory=list)  # would need image:0 -> image, see #2
    notices: dict[int, Notice] = field(default_factory=dict)  # changeset -> mapper to notify
    bbox: tuple[float, float, float, float] | None = None  # of the edits


def plan_edits(s: requests.Session, candidates: list[dict], max_edits: int) -> Report:
    report = Report([], [], [], [], 0)
    thumbs = {}  # (type, id) -> (url, Thumb, position)
    for c in candidates:
        url = c.get("tags", {}).get("image", "")
        thumb, pos = parse_thumb_url(url), element_pos(c)
        if thumb and pos:
            thumbs[(c["type"], c["id"])] = (url, thumb, pos)
    log(f"{len(thumbs)} elements have a parseable Commons thumbnail URL")

    # Leave SVG thumbnails (often logos) alone for now; just flag them.
    svg = sorted(k for k, (_, t, _) in thumbs.items() if is_svg(t))
    if svg:
        nsi = load_nsi(s)
        tags = {(c["type"], c["id"]): c.get("tags", {}) for c in candidates}
        for k in svg:
            report.svg.append(svg_flag(f"{k[0]}/{k[1]}", thumbs.pop(k)[1], tags[k], nsi))

    # The width alone shows most broken links, so the edits can be grouped before asking
    # Commons: take the max_edits of them lying closest together, for a small changeset.
    pool = {k: pos for k, (_, t, pos) in thumbs.items() if t.width not in STANDARD_WIDTHS}
    group = compact_group(pool or {k: pos for k, (_, _, pos) in thumbs.items()}, max_edits)
    # Standard widths can be broken too (wider than the original): check those in the area.
    to_check = list(group)
    if group:
        s_, w_, n_, e_ = bbox(thumbs[k][2] for k in group)
        to_check += sorted(
            k
            for k, (_, t, (lat, lon)) in thumbs.items()
            if k not in set(group) and t.width in STANDARD_WIDTHS and s_ <= lat <= n_ and w_ <= lon <= e_
        )

    # Ask Commons 50 files at a time whether they exist, their current name and size.
    names = sorted({thumbs[k][1].name for k in to_check})
    files = {}
    for i in range(0, len(names), 50):
        if i:
            time.sleep(1)
        files.update(lookup_commons_files(s, names[i : i + 50]))

    broken = {}  # (type, id) -> (url, current file name, file name in the URL)
    checked = 0
    for key in to_check:
        if len(broken) >= max_edits:
            break
        checked += 1
        url, thumb, _ = thumbs[key]
        ref = f"{key[0]}/{key[1]}"
        if thumb.name not in files:
            report.not_found.append(f"{osm_url(ref)}  File:{thumb.name} does not exist on Commons")
            continue
        current_name, info = files[thumb.name]
        if is_broken(thumb, info):
            broken[key] = (url, current_name, thumb.name)
        else:
            report.working.append(f"{osm_url(ref)}  {thumb.width}px still served: {url}")
    report.unchecked = len(thumbs) - checked
    if broken:
        box = bbox(thumbs[k][2] for k in broken)
        log(
            f"{len(broken)} broken thumbnails picked (limit {max_edits}), within "
            f"{bbox_km(box)} (bbox {','.join(f'{c:.5f}' for c in box)})"
        )
    else:
        log("No broken thumbnails found")

    # Re-read the live data: Overpass may lag behind the main database.
    elements = []
    for kind in ("node", "way", "relation"):
        ids = sorted(i for k, i in broken if k == kind)
        if ids:
            elements += fetch_osm_elements(s, kind, ids)

    found = set()
    for elem in elements:
        key = (elem.tag, int(elem.get("id")))
        found.add(key)
        old, filename, old_name = broken[key]
        tags = {t.get("k"): t.get("v") for t in elem.findall("tag")}
        if tags.get("image") != old:
            report.changed.append(f"{osm_url(elem.tag + '/' + elem.get('id'))}  image=* changed since the Overpass snapshot")
            continue
        changes = tag_changes(tags, filename, old_name)
        ref = f"{elem.tag}/{elem.get('id')}"
        plan = other_images_plan(ref, tags, changes)
        if plan:
            report.other_images.append(plan)
            continue
        report.edits.append(Edit(elem, old, changes))
        # Who added the link? Only elements changed since NOTIFY_SINCE can have it from
        # then, so the history (one request) is only fetched for those.
        if elem.get("timestamp", "") >= NOTIFY_SINCE:
            time.sleep(0.5)
            added = link_added_in(s, elem.tag, int(elem.get("id")), old)
            if added is not None and added.get("timestamp", "") >= NOTIFY_SINCE:
                cs = int(added.get("changeset"))
                notice = report.notices.setdefault(
                    cs, Notice(cs, added.get("user", "?"), added.get("timestamp"))
                )
                notice.refs.append(ref)
    for key in sorted(set(broken) - found):
        report.changed.append(f"{osm_url(f'{key[0]}/{key[1]}')}  deleted since the Overpass snapshot")
    if report.edits:
        report.bbox = bbox(thumbs[(e.elem.tag, int(e.elem.get("id")))][2] for e in report.edits)
    return report


def edit_lines(edits: list[Edit]) -> list[str]:
    return [
        f"{osm_url(e.ref)}\n    - image={e.old}" + "".join(f"\n    + {d}" for d in e.describe())
        for e in edits
    ]


def write_job_summary(report: Report, area: str, applied: bool, changeset: int | None):
    """Markdown overview on the GitHub Actions run page, with links to check every edit."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    out = [f"## Commons thumbnail fix: area `{area}`, {'uploaded' if applied else 'dry run'}\n"]
    if changeset:
        out.append(f"Changeset: https://www.openstreetmap.org/changeset/{changeset}\n")
    if report.bbox:
        s, w, n, e = report.bbox
        out.append(
            f"Edits lie within {bbox_km(report.bbox)} "
            f"([map](https://www.openstreetmap.org/?minlon={w}&minlat={s}&maxlon={e}&maxlat={n}&box=yes)).\n"
        )
    if report.edits and not applied:
        out.append("**Dry run, nothing was uploaded.**\n")
    out += [
        "| | elements |",
        "|---|---:|",
        f"| {'edited' if applied else 'to edit'} (broken thumbnail) | {len(report.edits)} |",
        f"| left alone, thumbnail still works | {len(report.working)} |",
        f"| skipped, file not on Commons | {len(report.not_found)} |",
        f"| skipped, changed in OSM meanwhile | {len(report.changed)} |",
        f"| not edited, SVG thumbnail (possibly a logo) | {len(report.svg)} |",
        f"| not edited, has further `image:*` tags | {len(report.other_images)} |",
        f"| changesets to comment on (link added since {NOTIFY_SINCE}) | {len(report.notices)} |",
        f"| not checked this run (limit reached) | {report.unchecked} |",
        "",
    ]
    issues = "https://github.com/habi/openstreetmap-wikimedia-thumbnail-correction-helper/issues"

    def diff_section(title: str, why: str, plans: list[str]):
        if not plans:
            return
        out.extend([f"### {title} ({len(plans)})", "", why, "This is what would be changed:", "", "```diff"])
        # +/- at the start of the line, so GitHub colours them
        out.extend(line[4:] if line.startswith("    ") else f"# {line}" for plan in plans for line in plan.splitlines())
        out.extend(["```", ""])

    diff_section(
        "Not edited: SVG thumbnails, possibly logos",
        f"Thumbnails of SVG files are often logos; skipped for now ([#1]({issues}/1)). "
        "In brackets: hints, and whether the element is in the Name Suggestion Index.",
        report.svg,
    )
    diff_section(
        "Not edited: further `image:*` tags",
        f"`image` would be removed, but the element has more image tags; skipped for now ([#2]({issues}/2)).",
        report.other_images,
    )
    if report.notices:
        out += [
            f"### Changeset comments that would be posted ({len(report.notices)})",
            "",
            f"These links were added since {NOTIFY_SINCE}, a year before Wikimedia restricted "
            f"thumbnail widths ({RESTRICTION_DATE}). Not posted yet, only shown here.",
            "",
        ]
        for n in report.notices.values():
            out += [
                f"<details><summary>changeset <a href=\"https://www.openstreetmap.org/changeset/{n.changeset}\">"
                f"{n.changeset}</a> by {n.user}, {n.added[:10]}, {len(n.refs)} element(s)</summary>",
                "",
                "```text",
                comment_text(n, changeset),
                "```",
                "</details>",
                "",
            ]
    if report.edits:
        out += ["### " + ("Edits" if applied else "Edits that would be made"), ""]
        out += ["| element | width | old `image` (broken) | new tags |", "|---|---:|---|---|"]
        for e in report.edits:
            t = parse_thumb_url(e.old)
            new = "<br>".join(f"`{d}`" for d in e.describe())
            out.append(f"| [{e.ref}]({osm_url(e.ref)}) | {t.width}px | [thumbnail]({e.old}) | {new} |")
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def osm_change_xml(edits: list[Edit], changeset_id: int) -> bytes:
    root = ET.Element("osmChange", version="0.6", generator=USER_AGENT)
    modify = ET.SubElement(root, "modify")
    for e in edits:
        elem = e.elem
        for attr in ("user", "uid", "timestamp", "visible"):
            elem.attrib.pop(attr, None)
        elem.set("changeset", str(changeset_id))
        for k, v in e.changes.items():
            tag = elem.find(f"tag[@k='{k}']")
            if v is None:
                if tag is not None:
                    elem.remove(tag)
            elif tag is None:
                ET.SubElement(elem, "tag", k=k, v=v)
            else:
                tag.set("v", v)
        modify.append(elem)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def check_token(s: requests.Session, token: str) -> bool:
    """Fail early (before querying Overpass) if the token is unusable, and log the account."""
    r = s.get(f"{OSM_API}/user/details.json", headers={"Authorization": f"Bearer {token}"}, timeout=30)
    if r.status_code == 401:
        log(
            "OSM_ACCESS_TOKEN was rejected (401). It must be an OAuth 2 *access token*, "
            "not the application's client secret; see get_token.py."
        )
        return False
    if r.ok:
        log(f"Editing as OSM user {r.json()['user']['display_name']}")
    elif r.status_code == 403:
        # Valid token, just without the read_prefs scope to look up the account name.
        log("OSM_ACCESS_TOKEN accepted")
    else:
        log(f"Could not check OSM_ACCESS_TOKEN ({r.status_code}), continuing")
    return True


def changeset_tags() -> dict[str, str]:
    tags = {
        "comment": CHANGESET_COMMENT,
        "created_by": USER_AGENT,
        "bot": "yes",
        "discussion_before_edit": DISCUSSION_URLS,
        "osm_wiki_documentation_page": DOCUMENTATION_URL,
    }
    if os.environ.get("CHANGESET_DESCRIPTION_URL"):
        tags["description"] = os.environ["CHANGESET_DESCRIPTION_URL"]
    return tags


def upload(s: requests.Session, edits: list[Edit], token: str) -> int:
    s.headers["Authorization"] = f"Bearer {token}"
    xml_headers = {"Content-Type": "text/xml; charset=utf-8"}

    cs = ET.Element("osm")
    changeset = ET.SubElement(cs, "changeset")
    for k, v in changeset_tags().items():
        ET.SubElement(changeset, "tag", k=k, v=v)
    r = s.put(f"{OSM_API}/changeset/create", data=ET.tostring(cs), headers=xml_headers, timeout=60)
    r.raise_for_status()
    cs_id = int(r.text)
    log(f"Opened changeset {cs_id}")
    try:
        r = s.post(
            f"{OSM_API}/changeset/{cs_id}/upload",
            data=osm_change_xml(edits, cs_id),
            headers=xml_headers,
            timeout=300,
        )
        if not r.ok:
            log(f"Upload failed: {r.status_code} {r.text}")
            r.raise_for_status()
    finally:
        s.put(f"{OSM_API}/changeset/{cs_id}/close", timeout=60)
        log(f"Closed changeset {cs_id}")
    return cs_id


# --- main -------------------------------------------------------------------


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--apply", action="store_true", help="actually upload the edits to OSM")
    p.add_argument(
        "--area",
        default=os.environ.get("AREA", "CH"),
        help='ISO3166-1 country code to restrict the Overpass query to (default CH, "world" = worldwide)',
    )
    p.add_argument("--max-edits", type=int, default=int(os.environ.get("MAX_EDITS", 100)))
    p.add_argument("--report", help="write planned edits as JSON to this file")
    p.add_argument("--state", help="file to remember the last run's result in, to skip needless queries")
    args = p.parse_args(argv)

    token = os.environ.get("OSM_ACCESS_TOKEN")
    if args.apply and not token:
        log("--apply needs OSM_ACCESS_TOKEN")
        return 2

    s = session()
    # Also checked on dry runs (if set), so a new token can be tested without editing.
    if token and not check_token(s, token):
        return 2

    state = load_state(args.state)
    fixable = taginfo_fixable(s)
    reason = skip_reason(fixable, state.get(args.area))
    if reason:
        log(f"Nothing to do, no Overpass query: {reason}.")
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                f.write(f"## Commons thumbnail fix: area `{args.area}`\n\nNothing to do, no Overpass query: {reason}.\n")
        return 0

    report = plan_edits(s, find_candidates(s, args.area), args.max_edits)
    state[args.area] = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "clean": not report.edits,
        "fixable": sorted(fixable or []),
    }
    save_state(args.state, state)
    edits = report.edits

    log_group(f"Left alone, thumbnail still works ({len(report.working)})", report.working)
    log_group(f"Skipped, file not on Commons ({len(report.not_found)})", report.not_found)
    log_group(f"Skipped, changed in OSM meanwhile ({len(report.changed)})", report.changed)
    log_group(f"Not edited, SVG thumbnail, possibly a logo ({len(report.svg)})", report.svg)
    log_group(
        f"Not edited, image=* would be removed but further image:* tags exist ({len(report.other_images)})",
        report.other_images,
    )
    if IN_ACTIONS and report.svg:
        log(f"::warning::{len(report.svg)} SVG thumbnails (possibly logos) were not edited, see the log")
    if args.report:
        with open(args.report, "w") as f:
            json.dump([{"element": e.ref, "old_image": e.old, "changes": e.changes} for e in edits], f, indent=2, ensure_ascii=False)

    cs_id = None
    if edits and args.apply:
        cs_id = upload(s, edits, token)
        log_group(f"Edited in changeset {cs_id} ({len(edits)})", edit_lines(edits))
    else:
        log_group(f"Would edit, dry run ({len(edits)})", edit_lines(edits))

    log_group(
        f"Would comment on changesets, links added since {NOTIFY_SINCE} ({len(report.notices)})",
        [
            f"https://www.openstreetmap.org/changeset/{n.changeset}  by {n.user}, {n.added[:10]}\n"
            + "\n".join(f"    {line}" for line in comment_text(n, cs_id).splitlines())
            for n in report.notices.values()
        ],
    )
    log(
        f"\nSummary for area {args.area}: "
        f"{len(edits)} {'edited' if cs_id else 'to edit'}, "
        f"{len(report.working)} still working, {len(report.not_found)} file missing, "
        f"{len(report.changed)} changed meanwhile, {len(report.svg)} SVG not edited, {len(report.other_images)} with further image:* not edited, {report.unchecked} not checked (limit reached), {len(report.notices)} changeset comments due."
    )
    if cs_id:
        log(f"Changeset: https://www.openstreetmap.org/changeset/{cs_id}")
    elif edits:
        log("Dry run, nothing uploaded. Use --apply to upload.")
    write_job_summary(report, args.area, bool(cs_id), cs_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
