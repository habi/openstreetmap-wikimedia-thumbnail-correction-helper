# openstreetmap-wikimedia-thumbnail-correction-helper

Discussion: [OSM Community Forum, thread 148079](https://c.osm.org/t/148079)

An OpenStreetMap bot that fixes **broken** Wikimedia Commons thumbnail links in
`image=*`:

```
image=https://upload.wikimedia.org/wikipedia/commons/thumb/e/e9/Strassenschild_Kirchbergerstrasse.jpg/800px-Strassenschild_Kirchbergerstrasse.jpg
```

- If the element has no
  [`wikimedia_commons=*`](https://wiki.openstreetmap.org/wiki/Key:wikimedia_commons),
  the link is moved there (as the file title, with spaces like the OSM wiki examples)
  and `image=*` is removed:
  ```
  wikimedia_commons=File:Strassenschild Kirchbergerstrasse.jpg
  ```
- If `wikimedia_commons=*` already names the same file, `image=*` is redundant and is
  removed.
- If `wikimedia_commons=*` names something else (usually a `Category:`), `image=*` is
  replaced with the file's description page on Commons:
  ```
  image=https://commons.wikimedia.org/wiki/File:Strassenschild_Kirchbergerstrasse.jpg
  ```

Elements whose thumbnail still works are not touched, so no element version is
increased without need.

## Background

This bot started in the [OSM Community Forum](https://c.osm.org/t/148079): habi
noticed broken Wikimedia Commons thumbnail links in OSM and joked that a simple
`s/800px/960px/g` over the OSM database would solve the problem. That would only
have swapped one hotlinked thumbnail for another, and broken links in other widths
or on images narrower than 960 px. This bot solves it properly: it only touches
links that are really broken, and points them to the file's description page,
where the author and license are given.

## Why

Wikimedia now only serves hotlinked thumbnails in the
[standard widths](https://www.mediawiki.org/wiki/Common_thumbnail_sizes)
(20, 40, 60, 120, 250, 330, 500, 960, 1280, 1920, 3840 px,
[T414805](https://phabricator.wikimedia.org/T414805)). Everything else returns
HTTP 400, so thousands of `image=*` tags are dead links. The description page
always works, and it shows the author and license, which a bare thumbnail does not.

## Workflow

```mermaid
graph LR
    nwr[OSM element with Wikimedia Commons *file* link] --> check[Is the `image` link working?]
    check -- No --> correct[Find correct Wikimedia Commons page] --> commons
    check -- Yes --> commons[Does the element have a `wikimedia_commons` value?] -- No --> move[Move direct `image`-link to `wikimedia_commons`-value] --> Done
    commons -- Yes --> Done
```

## What it touches

Only `image=*` values that are **exactly one** URL of the form
`https://upload.wikimedia.org/wikipedia/commons/thumb/<h>/<hh>/<File>/<…><width>px-<…>`, where

- the `<h>/<hh>` directory matches the MD5 of the decoded file name (so the name was parsed correctly),
- the file still exists on Commons (renamed files are followed to their current name),
- the thumbnail is broken: its width is not a standard width, or it is wider than
  the original bitmap.

A trailing query such as `?20140418104338` or `?uselang=fr` is ignored; the whole
value is replaced anyway.

It leaves alone working thumbnails, original-file links (`/commons/<h>/<hh>/…`),
other wikis (`/wikipedia/de/…`), multiple values (`;`), other keys (`image:*`, …)
and anything it can't parse. An existing `wikimedia_commons=*` is never changed;
the key is only added when it is missing or empty.

### Further `image:*` tags

If `image=*` would be removed (moved to `wikimedia_commons=*`, or the same file is
already there) but the element also has further image tags such as `image:0=*` or
`image_1=*`
([#2](https://github.com/habi/openstreetmap-wikimedia-thumbnail-correction-helper/issues/2)),
it is **not edited** for now. The log and the run summary (between the overview
and the table of edits) show what would be done: remove `image=*`, and move the
first further image tag to `image=*`, e.g.

```diff
- image=https://upload.wikimedia.org/…/531px-2017_Poci%C4%85g_do_nieba_we_Wroc%C5%82awiu.jpg  (same file as wikimedia_commons=File:2017 Pociąg do nieba we Wrocławiu.jpg)
- image:0=https://photos.app.goo.gl/JH1wPKFonFEifxiA7
+ image=https://photos.app.goo.gl/JH1wPKFonFEifxiA7  (moved from image:0)
```

### SVG thumbnails (logos)

Thumbnails of SVG files are often logos, e.g.
`image=…/Aral_Logo.svg/220px-Aral_Logo.svg.png` on an Aral fuel station
([#1](https://github.com/habi/openstreetmap-wikimedia-thumbnail-correction-helper/issues/1)).
For now these are **not edited**, only flagged in the log, as a warning on the run,
and in the run summary (between the overview and the table of edits), with the
diff that would be applied, e.g.

```diff
# https://www.openstreetmap.org/node/271921343  File:Aral_Logo.svg  [file name says logo; in NSI as brand:wikidata=Q565734: Aral (brands/shop/convenience)]
- image=https://upload.wikimedia.org/wikipedia/commons/thumb/6/60/Aral_Logo.svg/220px-Aral_Logo.svg.png
+ wikimedia_commons=File:Aral Logo.svg  (moved from image)
```

Each flagged element shows whether the file name says "logo" and whether the
element is in the [Name Suggestion Index](https://github.com/osmlab/name-suggestion-index)
(NSI): by its `brand:wikidata`, `operator:wikidata`, … or, without those, by `brand=*`
within the matching NSI category (e.g. `amenity=fuel`). The NSI data is loaded once
per run, from the jsDelivr CDN, and only if there are SVG thumbnails.

Commons itself has no "is a logo" flag. Hints are the file type (SVG), categories
such as *SVG logos of Aral AG*, the restriction *trademarked*, or the structured-data
statement *depicts: logo*.

## Notifying mappers (not active yet)

Wikimedia started refusing non-standard thumbnail widths on 2026-04-23
([T414805](https://phabricator.wikimedia.org/T414805)). Mappers who added a
now-broken link up to a year before that (since 2025-04-23) should get a friendly
comment on the changeset where they added it, explaining the change at Wikimedia
Commons; it does not suggest they did anything wrong. For now the comments are
**only shown** in the log and the run summary, not posted.

To find out who added a link with little load, the bot uses the last-modified date
of each element it edits (already part of the OSM API response); only for elements
changed since 2025-04-23 it fetches the element's history (one request) to find
the version that added the current `image=*` value. In Switzerland, about 1 % of
the broken links were added in that window, and none after 2026-04-23.

## Keeping load low

- **taginfo first**: every run starts by asking
  [taginfo](https://taginfo.openstreetmap.org) (a daily snapshot of all tag values,
  a few small requests) for all Commons thumbnail values in `image=*`. If none of
  them is broken, or if the last run in this area found nothing to edit and taginfo
  lists no new broken link since, the run stops there, without any request to
  Overpass, the OSM API or Commons. The last run's result is kept in the Actions
  cache (`state.json`).
- **Overpass**: one query per run, limited to a country (`AREA`, default `CH`),
  `out tags center;` only (tags plus one point per element, no full geometry).
  Retries with backoff on 429/5xx. Runs every 4 hours.
- **Wikimedia**: whether a thumbnail works comes from its width, so no thumbnail is
  ever downloaded. The Action API is queried 50 files per request, one request at a
  time with a 1 s pause, `maxlag=5`, and a descriptive User-Agent, and only for
  the files of the group edited in this run (see below).
- **OSM API**: multi-fetch (`/nodes?nodes=…`) of only the elements that will be
  edited, one changeset per run, at most `MAX_EDITS` (default 100) edits.

## Small changesets

Each run's edits are picked to lie as close together as possible, so every
changeset covers a small area and is easy to review (e.g. 200 edits within
1.5 km × 1.3 km in Bern, instead of spread over all of Switzerland). The width in
the URL already shows which thumbnails are broken, so the grouping happens before
any request to Commons: the broken links are ordered along a
[Hilbert curve](https://en.wikipedia.org/wiki/Hilbert_curve), and of all runs of
`MAX_EDITS` consecutive links, the one with the smallest bounding box is taken
(or the nearest neighbours of its center, if those are closer together).
Thumbnails in standard widths are only checked inside that box. The next run
takes the next group. The log and the run summary show the area, with a map link.

## Changeset tags

Every changeset carries

```
created_by=owtch@<commit> (https://github.com/habi/openstreetmap-wikimedia-thumbnail-correction-helper)
bot=yes
discussion_before_edit=https://c.osm.org/t/148079;https://c.osm.org/t/150816
osm_wiki_documentation_page=https://wiki.openstreetmap.org/wiki/Automated_edits/Habi/Bots
```

plus `comment=*`, and `description=*` if `CHANGESET_DESCRIPTION_URL` is set.

## Running locally

```sh
pip install -r requirements.txt
python bot.py --area CH --max-edits 50 --report report.json --state state.json   # dry run
OSM_ACCESS_TOKEN=… python bot.py --area CH --apply           # upload
pytest -q
```

## GitHub Action

`.github/workflows/fix-commons-thumbnails.yml` runs the tests and then the bot every
4 hours (at minute 17), and can also be started manually (*Actions → Run workflow*).

Every run can be checked afterwards:

- **Log** of the *Run bot* step: every element looked at, grouped (collapsible) into
  *would edit* / *edited in changeset N* (with old → new value), *left alone,
  thumbnail still works*, *skipped, file not on Commons*, *skipped, changed in
  OSM meanwhile*, *not edited, SVG thumbnail, possibly a logo* (with NSI match) and
  *not edited, further image:\* tags* (with what would be changed),
  each with a link to the element, followed by a one-line summary.
- **Summary page** of the run: counts, the changeset link, and a table of all
  edits with links to the element, the broken thumbnail and the new Commons page.
- **Artifact** `report.json`: the edits as machine-readable JSON.

Setup:

1. Create a dedicated OSM bot account (e.g. `yourname_bot`). Logged in as that
   account, register an
   [OAuth 2 application](https://www.openstreetmap.org/oauth2/applications/new)
   with redirect URI `urn:ietf:wg:oauth:2.0:oob` and the permission *Modify the
   map* (nothing else is needed). Then exchange its client ID and secret for an
   **access token** and store that as the repository secret **`OSM_ACCESS_TOKEN`**
   (the client secret itself does not work):
   ```sh
   python get_token.py | gh secret set OSM_ACCESS_TOKEN
   ```
   The script asks for the client ID and secret, prints a link to open while logged
   in as the bot account, and takes the code shown after *Authorize*. The token
   does not expire. Upload runs check the token before doing anything else.
2. Optional repository variables: `AREA` (ISO 3166-1 code or `world`), `MAX_EDITS`,
   `CHANGESET_DESCRIPTION_URL` (link to the bot's OSM wiki page, added to each
   changeset).
3. Scheduled runs are **dry runs** until you set **`BOT_ENABLED=true`**, as a
   repository variable (visible in the settings) or secret. Manual runs upload only if *apply* is ticked.

> ⚠️ Before enabling uploads, follow the OSM
> [Automated Edits code of conduct](https://wiki.openstreetmap.org/wiki/Automated_Edits_code_of_conduct):
> document the bot on the OSM wiki, discuss it with the affected community (e.g. the
> Swiss community on community.openstreetmap.org), and use a separate bot account.
