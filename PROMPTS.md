# Prompts

This bot was written with [Claude Code](https://claude.com/claude-code). These are
the prompts it was built from, in order.

## 1

> This folder here should become a bot that runs on a GitHub action. The action sould edit `image` links that go to wikimedia commons like https://upload.wikimedia.org/wikipedia/commons/thumb/e/e9/Strassenschild_Kirchbergerstrasse.jpg/800px-Strassenschild_Kirchbergerstrasse.jpg (and *only* those). These `image` links should be corrected to https://commons.wikimedia.org/wiki/File:Strassenschild_Kirchbergerstrasse.jpg. It should work with minimal impact on both the Overpass API (to find the image links) and the Wikimedia API (to find the correct image).

## 2

> Links from Wikimedia are served only for certain widhts. Replace those that don't work anymore with the correct Wikimedia *description* site, not the direct thumbnail. This is also due to licensing issues with the Wikimedia pages.

## 3

> Thumbnail sizes are given on https://www.mediawiki.org/wiki/Common_thumbnail_sizes

## 4

> Make this here a git repository, and add the prompts to a markdown file in the repository.

## 5

> Keep the prompts file updated, so the history is *always* kept. Now upload the repository to Github, to a new repo (habi/osm-wikimedia-thumbnails-correction-bot)

(Asked whether public or private: **public**.)

## 6

> Please output what is done (or would be done) in the github action log, so it can be checked.

## 7

> After a suggestion in the forum I made a workflow in Mermaid in the repository (workflow.mmd). Can you *embed* this in the README if possible?

## 8

> Keeping a copy is cumbersome. I changed the workflow direction in the README, you can delete the original file, commit and push

## 9

> Implement an additional check. If the affected OSM element we're correcting does *not* have a `wikimedia_commons` key with a value, move the *corrected* Wikimedia Commons File link from `image` to `wikimedia_commons`. According to the OSM Wiki, the `wikimedia_commons` link can go to the description title. E.g. broken image (image=https://upload.wikimedia.org/wikipedia/commons/thumb/e/e9/Strassenschild_Kirchbergerstrasse.jpg/800px-Strassenschild_Kirchbergerstrasse.jpg) would be fixed to correct image (https://commons.wikimedia.org/wiki/File:Strassenschild_Kirchbergerstrasse.jpg), and if no commons-key would go to wikimedia_commons:File:Strassenschild_Kirchbergerstrasse.jpg

## 10

> Leave working image links for the moment. We're only increasing the element version if necessary.
> Spaces are good, as this is also the OSM Wiki example.
> If the corrected `image` link points to the same item as already given in `wikimedia_commons`, then you can simply remove the `image` tag.

## 11

> Rename the repository to openstreetmap-wikimedia-thumbnail-correction-helper. Change the `created_by` USER_AGENT to "owtch@COMMITHASH (GITHUBLINK)" where the COMMIT has points to the has of the current version and GITHBLINK is the updated URL.

## 12

> I've added the "Client secret" to the OSM_ACCESS_TOKEN, but the action fails, as you can see in [link to the Action's job log]. I've made the account https://www.openstreetmap.org/user/habi-bot-wikimediathumbnails and copied the client secret. What about the client ID?

(The original message contained a temporary signed link to the job log, replaced here.)

## 13

> An error has occurred
> The requested scope is invalid, unknown, or malformed.

## 14

> Link to the initial discussion on https://c.osm.org/t/148079 at the beginning of the README. In the initial post in this OSM Community Forum thread me (habi) noticed broken Wikimedia Commons Thumbnail links and joked that a simple 's/800px/960px/g' in the OSM database would solve the problem. But with the help of the bot we're working on here the problem was properly solved. Add this above the "Why" section.

## 15

> Can you make the changeset geographically as small as possible? E.g. when 200 elements are to be edited/uploaded, group them as closely as possible together.

## 16

> A test run over Germany found an edge case (see issue 1), in which the image is a logo, originally a SVG, but the image-value links to the PNG thumbnail. Can the Wikimedia Commons API provide if that file is a logo or not? A test should include if these OSM elements (with a SVG in the image-value) are in https://github.com/osmlab/name-suggestion-index, and flag these somehout in the GitHub Action log and *not* edit these elements for the moment.

## 17

> I want to take care of another edge case, specified in Issue 2. The element listed there would have it's image-value removed, but there's also an `image:0` value tagged on the element. This would be a good candidate for `image` tag removal (because of wikimedia_commons), and copying `image:0` to `image` afterwards. Can you also just note this edge case in the Action output (before the table that show the edits done, after the overview table) and simply skip them for the moment? But tell in the output what you would change (remove image since wikimedia_commons is the identical image, move image:something/image_something to image)?

## 18

> Can you include the same style of reporting for the commit before, concerning the SVG logos?

## 19

> I now set the repository secret to enable the bot. Change the frequency of workflow runs to every 3 hours.

## 20

> Can you find out if the wrong image links have been added recently (e.g. in the last year or so) without impacting the Overpass API or the OpenStreetMap API much? I'd like to inform users that added now non-working links about them in a changeset comment.

## 21

> Change the default to 100, and run the GitHub action every 4 hours

## 22

> Starting in the action log and summary where a comment would happen is great. The wording should absolutely not lay any blame on the editing person, but notify them of the change at Wikimedia Commons. Are there any links added that were already broken? Otherwise the cutoff of a year *before* the change took effect is a good date.

## 23

> Are there images that map to wikimedia_commons and are added recently?

## 24

> Can you assess how many links are broken in Germany?

## 25

> Can you assess how many world-wide?

## 26

> Drop the URL suffixes and make the bot check taginfo first, to make it as "cheap" as possible on OSM infrastructure.

## 27

> Please add `discussion_before_edit=https://c.osm.org/t/148079;https://c.osm.org/t/150816` and `osm_wiki_dodumentation_page=https://wiki.openstreetmap.org/wiki/Automated_edits/Habi/Bots` to the changeset tags of the bot, in addition to the already present `created_by`

## 28

> Change the defaults for scheduled runs to DE and 25, too
