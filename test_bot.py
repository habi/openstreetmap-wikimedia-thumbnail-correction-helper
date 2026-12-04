import xml.etree.ElementTree as ET

from bot import (
    Edit,
    Thumb,
    commons_page_url,
    is_broken,
    osm_change_xml,
    parse_thumb_url,
    same_file,
    tag_changes,
)

THUMB = (
    "https://upload.wikimedia.org/wikipedia/commons/thumb/e/e9/"
    "Strassenschild_Kirchbergerstrasse.jpg/800px-Strassenschild_Kirchbergerstrasse.jpg"
)


def test_example_from_readme():
    thumb = parse_thumb_url(THUMB)
    assert thumb == Thumb("Strassenschild_Kirchbergerstrasse.jpg", 800)
    name = thumb.name
    assert commons_page_url(name) == (
        "https://commons.wikimedia.org/wiki/File:Strassenschild_Kirchbergerstrasse.jpg"
    )


def test_percent_encoded_name_is_decoded():
    import hashlib

    name = "Zürich_Hauptbahnhof.jpg"
    h = hashlib.md5(name.encode()).hexdigest()
    url = (
        f"https://upload.wikimedia.org/wikipedia/commons/thumb/{h[0]}/{h[:2]}/"
        f"Z%C3%BCrich_Hauptbahnhof.jpg/1024px-Z%C3%BCrich_Hauptbahnhof.jpg"
    )
    assert parse_thumb_url(url) == Thumb(name, 1024)
    assert commons_page_url(name).endswith("File:Zürich_Hauptbahnhof.jpg")


def test_svg_and_long_name_thumbnails():
    import hashlib

    name = "Flag_of_Switzerland.svg"
    h = hashlib.md5(name.encode()).hexdigest()
    base = f"https://upload.wikimedia.org/wikipedia/commons/thumb/{h[0]}/{h[:2]}/{name}/"
    assert parse_thumb_url(base + "512px-Flag_of_Switzerland.svg.png") == Thumb(name, 512)
    assert parse_thumb_url(base + "800px-thumbnail.jpg") == Thumb(name, 800)
    assert parse_thumb_url(base + "page1-960px-thumbnail.jpg") == Thumb(name, 960)
    assert parse_thumb_url(base + "lossy-page1-120px-thumbnail.jpg") == Thumb(name, 120)
    assert parse_thumb_url(base + "500px--thumbnail.webm.jpg") == Thumb(name, 500)
    # no width -> can't tell whether it works -> don't touch
    assert parse_thumb_url(base + "thumbnail.jpg") is None


def test_rejects_everything_else():
    for value in [
        "",
        "https://commons.wikimedia.org/wiki/File:Strassenschild_Kirchbergerstrasse.jpg",
        # original file, not a thumbnail
        "https://upload.wikimedia.org/wikipedia/commons/e/e9/Strassenschild_Kirchbergerstrasse.jpg",
        # other wikis
        THUMB.replace("/commons/", "/de/"),
        # wrong hash directory
        THUMB.replace("/e/e9/", "/a/ab/"),
        # multiple values / trailing junk
        THUMB + ";" + THUMB,
        THUMB + "?a=1;" + THUMB,
        THUMB + "/extra",
        "https://example.org/wikipedia/commons/thumb/e/e9/X.jpg/800px-X.jpg",
    ]:
        assert parse_thumb_url(value) is None, value


def test_is_broken():
    jpg = {"mediatype": "BITMAP", "width": 4032}
    svg = {"mediatype": "DRAWING", "width": 900}
    # non-standard widths are refused
    for w in (800, 1024, 425, 640, 332):
        assert is_broken(Thumb("X.jpg", w), jpg)
    # standard widths work ...
    for w in (20, 120, 250, 330, 500, 960, 1280, 1920, 3840):
        assert not is_broken(Thumb("X.jpg", w), jpg)
    # ... unless a bitmap would have to be upscaled
    assert is_broken(Thumb("X.jpg", 1920), {"mediatype": "BITMAP", "width": 1600})
    assert not is_broken(Thumb("X.svg", 1920), svg)


def test_url_breaking_characters_are_escaped():
    assert commons_page_url("A?b#c.jpg") == "https://commons.wikimedia.org/wiki/File:A%3Fb%23c.jpg"
    assert commons_page_url("A b.jpg") == "https://commons.wikimedia.org/wiki/File:A_b.jpg"


NAME = "Strassenschild_Kirchbergerstrasse.jpg"
PAGE = "https://commons.wikimedia.org/wiki/File:Strassenschild_Kirchbergerstrasse.jpg"


def test_tag_changes_moves_to_wikimedia_commons_if_unset():
    expected = {"image": None, "wikimedia_commons": "File:Strassenschild Kirchbergerstrasse.jpg"}
    assert tag_changes({"image": THUMB}, NAME) == expected
    assert tag_changes({"image": THUMB, "wikimedia_commons": " "}, NAME) == expected


def test_tag_changes_keeps_existing_wikimedia_commons():
    tags = {"image": THUMB, "wikimedia_commons": "Category:Bern"}
    assert tag_changes(tags, NAME) == {"image": PAGE}
    tags = {"image": THUMB, "wikimedia_commons": "File:Other.jpg"}
    assert tag_changes(tags, NAME) == {"image": PAGE}


def test_tag_changes_drops_image_if_wikimedia_commons_names_same_file():
    for commons in [
        "File:Strassenschild Kirchbergerstrasse.jpg",
        "File:Strassenschild_Kirchbergerstrasse.jpg",
        "file:strassenschild Kirchbergerstrasse.jpg",
        "Strassenschild Kirchbergerstrasse.jpg",
        PAGE,
    ]:
        tags = {"image": THUMB, "wikimedia_commons": commons}
        assert tag_changes(tags, NAME) == {"image": None}, commons
    # file renamed on Commons, wikimedia_commons still has the old name
    tags = {"image": THUMB, "wikimedia_commons": "File:Old name.jpg"}
    assert tag_changes(tags, NAME, "Old_name.jpg") == {"image": None}


def test_same_file():
    assert same_file("File:A_b.jpg", "https://commons.wikimedia.org/wiki/File:A%20b.jpg")
    assert not same_file("File:A b.jpg", "File:A c.jpg")
    assert not same_file("File:A b.jpg", "File:A B.jpg")  # only the first letter is case-insensitive


def way(*tags):
    return ET.fromstring(
        '<way id="1" version="3" user="x" uid="1" timestamp="t" visible="true" changeset="9">'
        '<nd ref="1"/><nd ref="2"/>' + "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tags) + "</way>"
    )


def change(elem, changes):
    root = ET.fromstring(osm_change_xml([Edit(elem, THUMB, changes)], 42))
    w = root.find("modify/way")
    assert w.attrib == {"id": "1", "version": "3", "changeset": "42"}
    assert [n.get("ref") for n in w.findall("nd")] == ["1", "2"]
    return {t.get("k"): t.get("v") for t in w.findall("tag")}


def test_osm_change_fixes_image():
    elem = way(("highway", "residential"), ("image", THUMB), ("wikimedia_commons", "Category:Bern"))
    assert change(elem, {"image": PAGE}) == {
        "highway": "residential",
        "image": PAGE,
        "wikimedia_commons": "Category:Bern",
    }


def test_osm_change_moves_to_wikimedia_commons():
    elem = way(("highway", "residential"), ("image", THUMB))
    assert change(elem, tag_changes({"image": THUMB}, NAME)) == {
        "highway": "residential",
        "wikimedia_commons": "File:Strassenschild Kirchbergerstrasse.jpg",
    }


def test_osm_change_drops_redundant_image():
    elem = way(("image", THUMB), ("wikimedia_commons", "File:Strassenschild Kirchbergerstrasse.jpg"))
    assert change(elem, {"image": None}) == {
        "wikimedia_commons": "File:Strassenschild Kirchbergerstrasse.jpg"
    }


def test_hilbert_index_keeps_neighbours_close():
    from bot import hilbert_index

    # visits every cell of a 16x16 grid exactly once, each step to an adjacent cell
    cells = [(-90 + (y + 0.5) * 180 / 16, -180 + (x + 0.5) * 360 / 16) for x in range(16) for y in range(16)]
    order = sorted(range(256), key=lambda i: hilbert_index(cells[i], order=4))
    assert sorted(hilbert_index(c, order=4) for c in cells) == list(range(256))
    for a, b in zip(order, order[1:]):
        assert abs(a // 16 - b // 16) + abs(a % 16 - b % 16) == 1
    bern, thun, geneva = (46.948, 7.447), (46.758, 7.628), (46.204, 6.143)
    assert abs(hilbert_index(bern) - hilbert_index(thun)) < abs(hilbert_index(bern) - hilbert_index(geneva))


def test_compact_group_picks_closest_points():
    from bot import bbox, bbox_size, compact_group

    bern = {("node", i): (46.94 + i * 0.001, 7.44 + i * 0.001) for i in range(10)}
    far = {
        ("node", 100): (46.20, 6.14),  # Geneva
        ("node", 101): (47.37, 8.54),  # Zürich
        ("node", 102): (46.00, 8.95),  # Lugano
    }
    points = {**far, **bern}
    group = compact_group(points, 10)
    assert sorted(group) == sorted(bern)
    assert compact_group(points, 3) != list(far)
    assert bbox_size(bbox(points[k] for k in compact_group(points, 3))) < 1e-4
    assert sorted(compact_group(points, 50)) == sorted(points)
    assert compact_group(points, 0) == []


ARAL = (
    "https://upload.wikimedia.org/wikipedia/commons/thumb/6/60/"
    "Aral_Logo.svg/220px-Aral_Logo.svg.png"
)


def test_svg_thumbnails_are_recognised():
    from bot import is_svg

    assert is_svg(parse_thumb_url(ARAL))
    assert not is_svg(parse_thumb_url(THUMB))


def test_svg_flag_reports_nsi_match():
    from bot import nsi_matches, svg_flag

    nsi = {
        ("brand:wikidata", "Q565734"): {
            "shop=convenience": "Aral (brands/shop/convenience)",
            "amenity=fuel": "Aral (brands/amenity/fuel)",
        }
    }
    tags = {"amenity": "fuel", "brand": "Aral", "brand:wikidata": "Q565734", "image": ARAL}
    assert nsi_matches(tags, nsi) == ["brand:wikidata=Q565734: Aral (brands/amenity/fuel)"]
    # same QID under another key is not a match
    assert nsi_matches({"operator:wikidata": "Q565734"}, nsi) == []
    # fallback: brand=* without brand:wikidata, within the same NSI category
    nsi[("brand", "amenity=fuel", "avia")] = {"amenity=fuel": "Avia (brands/amenity/fuel)"}
    avia = {"amenity": "fuel", "brand": "Avia", "name": "AVIA XPress"}
    assert nsi_matches(avia, nsi) == ["brand=Avia (no brand:wikidata): Avia (brands/amenity/fuel)"]
    assert nsi_matches({**avia, "amenity": "parking"}, nsi) == []

    flag = svg_flag("node/271921343", parse_thumb_url(ARAL), tags, nsi)
    assert flag.splitlines() == [
        "https://www.openstreetmap.org/node/271921343  File:Aral_Logo.svg  "
        "[file name says logo; in NSI as brand:wikidata=Q565734: Aral (brands/amenity/fuel)]",
        f"    - image={ARAL}",
        "    + wikimedia_commons=File:Aral Logo.svg  (moved from image)",
    ]
    first = lambda tags, nsi: svg_flag("node/1", parse_thumb_url(ARAL), tags, nsi).splitlines()[0]
    assert first({"image": ARAL}, nsi).endswith("not in NSI]")
    assert first({"image": ARAL}, None).endswith("NSI not checked]")
    # wikimedia_commons is the same file: image would just be removed
    same = svg_flag("node/1", parse_thumb_url(ARAL), {"image": ARAL, "wikimedia_commons": "File:Aral Logo.svg"}, None)
    assert same.splitlines()[1:] == [f"    - image={ARAL}  (same file as wikimedia_commons=File:Aral Logo.svg)"]
    # standard width: still works, nothing would change
    works = ARAL.replace("220px", "250px")
    assert "still works: no change" in svg_flag("node/1", parse_thumb_url(works), {"image": works}, None)


def test_other_images_plan():
    from bot import other_images_plan

    commons = "File:2017 Pociąg do nieba we Wrocławiu.jpg"
    tags = {
        "image": THUMB,
        "image:0": "https://photos.app.goo.gl/JH1wPKFonFEifxiA7",
        "wikimedia_commons": commons,
    }
    plan = other_images_plan("node/1779460255", tags, {"image": None})
    assert plan.splitlines() == [
        "https://www.openstreetmap.org/node/1779460255",
        f"    - image={THUMB}  (same file as wikimedia_commons={commons})",
        "    - image:0=https://photos.app.goo.gl/JH1wPKFonFEifxiA7",
        "    + image=https://photos.app.goo.gl/JH1wPKFonFEifxiA7  (moved from image:0)",
    ]
    # moved to wikimedia_commons, two further image tags
    tags = {"image": THUMB, "image:1": "b", "image_0": "a"}
    changes = {"image": None, "wikimedia_commons": "File:X.jpg"}
    assert other_images_plan("way/1", tags, changes).splitlines()[1:] == [
        f"    - image={THUMB}",
        "    + wikimedia_commons=File:X.jpg  (moved from image)",
        "    - image:1=b",
        "    + image=b  (moved from image:1)",
        "      image_0=a  (kept)",
    ]
    # image=* is kept (fixed), or no further image tags: nothing to flag
    assert other_images_plan("way/1", {**tags, "wikimedia_commons": "Category:X"}, {"image": "x"}) is None
    assert other_images_plan("way/1", {"image": THUMB}, changes) is None


class FakeResponse:
    status_code = 200

    def __init__(self, content):
        self.content = content.encode()

    def raise_for_status(self):
        pass


class FakeSession:
    def __init__(self, content):
        self.content = content

    def request(self, method, url, **kw):
        return FakeResponse(self.content)


def test_link_added_in_finds_first_version_with_current_value():
    from bot import link_added_in

    history = (
        "<osm>"
        '<node id="1" version="1" changeset="10" user="a" timestamp="2020-01-01T00:00:00Z"/>'
        f'<node id="1" version="2" changeset="20" user="b" timestamp="2025-12-25T00:00:00Z"><tag k="image" v="{THUMB}"/></node>'
        f'<node id="1" version="3" changeset="30" user="c" timestamp="2026-05-01T00:00:00Z"><tag k="image" v="{THUMB}"/><tag k="name" v="x"/></node>'
        "</osm>"
    )
    added = link_added_in(FakeSession(history), "node", 1, THUMB)
    assert (added.get("changeset"), added.get("user")) == ("20", "b")


def test_comment_text_explains_without_blame():
    from bot import Notice, comment_text

    n = Notice(176494545, "Pudu", "2025-12-27T10:00:00Z", ["node/419326591", "node/6521830338"])
    text = comment_text(n, 123)
    assert text.startswith("Hello Pudu,")
    assert "Wikimedia Commons" in text and "Since April 2026" in text
    assert "these links worked fine" in text
    assert "Nothing needs to be done on your side" in text
    assert "https://www.openstreetmap.org/changeset/123" in text
    for ref in n.refs:
        assert f"- https://www.openstreetmap.org/{ref}" in text
    for word in ("wrong", "mistake", "error", "incorrect", "should not", "shouldn't"):
        assert word not in text.lower()
    # added after the restriction: don't claim they worked
    late = Notice(1, "x", "2026-05-01T00:00:00Z", ["node/1"])
    assert "worked fine" not in comment_text(late)
    assert "the link on this element was updated" in comment_text(late)
    assert "the links on these elements were updated" in text
    assert "the bot's changeset" in comment_text(late)


def test_trailing_query_is_ignored():
    for suffix in ("?20140418104338", "?uselang=fr", "?download", "?"):
        assert parse_thumb_url(THUMB + suffix) == Thumb(NAME, 800), suffix


def test_looks_fixable():
    from bot import looks_fixable

    assert looks_fixable(THUMB)
    assert looks_fixable(THUMB + "?20140418104338")
    assert not looks_fixable(THUMB.replace("800px", "960px"))  # standard width, works
    assert not looks_fixable(ARAL)  # SVG, flagged instead
    assert not looks_fixable("https://thumb.wikimedia.org/wikipedia/commons/thumb/e/e9/X.jpg/800px-X.jpg")


def test_skip_reason():
    from bot import skip_reason

    a, b = THUMB, THUMB.replace("800px", "1024px")
    assert skip_reason(None, None) is None  # taginfo unreachable: query
    assert "no broken" in skip_reason(set(), None)
    assert skip_reason({a}, None) is None  # first run in this area
    clean = {"clean": True, "fixable": [a, b], "time": "2026-11-30T12:00:00Z"}
    assert "found nothing to edit" in skip_reason({a}, clean)  # fewer: skip
    assert skip_reason({a, "new"}, clean) is None  # a new broken link appeared: query
    assert skip_reason({a}, {**clean, "clean": False}) is None  # last run edited: query again


def test_request_with_retry_survives_connection_errors(monkeypatch):
    import requests

    import bot

    monkeypatch.setattr(bot.time, "sleep", lambda s: None)
    calls = []

    class Flaky:
        def request(self, method, url, **kw):
            calls.append(url)
            if len(calls) < 3:
                raise requests.ConnectionError("refused")
            return FakeResponse("ok")

    assert bot.request_with_retry(Flaky(), "GET", "https://x").content == b"ok"
    assert len(calls) == 3


def test_changeset_tags():
    from bot import changeset_tags

    tags = changeset_tags()
    assert tags["created_by"].startswith("owtch@")
    assert tags["discussion_before_edit"] == "https://c.osm.org/t/148079;https://c.osm.org/t/150816"
    assert tags["osm_wiki_documentation_page"] == "https://wiki.openstreetmap.org/wiki/Automated_edits/Habi/Bots"
    assert all(len(v) <= 255 for v in tags.values())
