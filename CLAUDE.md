# Notes for Claude

- This repo is **public**. Never commit personal info, usage/consumption
  data, account numbers or chat transcripts.
- README.md holds the plan; once a section is marked settled, don't
  re-litigate it.
- Sibling repo `~/projects/heating-oil-prices` is the model for features,
  structure, workflows and the local preview recipe (see its CLAUDE.md).
- Only count offers that are fixed price with no enrollment, cancellation
  or monthly fee: exactly PA Power Switch's four checkboxes. Never exclude
  offers based on description text or other flags.
- Previewing the page locally: same recipe as heating-oil-prices'
  CLAUDE.md (`python3 -m http.server 8765 --bind 127.0.0.1`, snap Firefox
  headless screenshots under `~/snap-shots-tmp`). Real data may cover only
  a few days; to check the lines, preview a scratch copy with made-up
  history, never commit made-up data.
