# Bellhaven → CRM sync: writeup

**Matching approach.** I scrape all 35 communities: the directory pages, reached by following "Next",
plus one community linked only from the homepage. Each community is scored against each CRM account
after normalizing addresses (St/Street, NW/Northwest, Suite/Ste, 5-digit zips): street 40, zip 20,
city/state 10, name similarity 30. A match needs 55. The address does most of the work, so rebrands
still match (Riverbend Manor → Bellhaven of Chagrin Falls, 73) while look-alike names elsewhere don't
(Amberly Manor in Colorado, 30). On this data the weakest true match scores 60 and the strongest
non-match 49. When several accounts share an address, the copy with billing history (then the most
correct data) is kept. Every proposal shows its score, signals, a one-sentence reason and the exact
API calls, and nothing writes until it is approved. The first run proposed 31 changes: 4 re-parents,
3 CHOW, 11 updates, 4 new locations, 7 duplicates and 2 "not on the website" flags.

**Where we interpreted the SOP**
- *Sandusky is linked to the existing Millstone account, not recreated:* Millstone already has an
  account at that address, so creating another would make a duplicate.
- *AR without revenue goes to Needs Review:* the literal SOP would re-parent it, but open AR on an
  account that was never billed is a data error billing should check first.

**Verification.** _Paste the summary of `python verify.py` here after approving._

**How I used AI tools.** _To be written._

**What I'd build next.** One shared database for the daily schedule and the review app, with a Slack
summary. Phone and contact sync (17 of 31 matched accounts list a different phone than the website).
Bulk approval for high-confidence renames. Undo, built from the logged "before" values.
