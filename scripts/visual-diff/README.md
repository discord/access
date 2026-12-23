# Visual diff

`npm run visual-diff` renders every page in `src/App.tsx` on the current branch and on its merge
base with `origin/main`, then reports what changed. tsc and vitest don't render pages, so this is
how to check a change that could alter what users see without clicking through every page by
hand. Use it for:

- frontend dependency upgrades (MUI, MUI X, React, React Router, Emotion),
- layout, theme, or shared-component changes that touch many pages at once, and
- responsive changes, by rendering at phone and tablet widths as well as desktop.

The diff is opt-in and local, not a CI check; CI runs only the capture, at phone and tablet widths
(see [In CI](#in-ci)). Nothing it produces is checked in: both sides render on your machine in the
same run, so there are no stored baselines and operating-system font differences don't matter.

```bash
npm run visual-diff                        # diff against the merge base with origin/main
npm run visual-diff -- --base upstream/main  # diff against a different ref's merge base
npm run visual-diff -- --open              # serve the HTML report when done
npm run visual-diff -- --widths all        # render at 375, 768, and 1440px instead of 1440 only
npm run visual-diff -- --capture --widths 375,768  # save this branch's screenshots, no diff
npm run visual-diff -- --serve             # browse this branch on the seeded data by hand
```

It prints the pages whose screenshots changed, the pages that are new on the branch, and the
errors that appear only on the branch: uncaught exceptions, `console.error` output (React and MUI
warnings included; the frontend is built in development mode so they aren't stripped), failed
`/api/*` requests, pages that render the not-found or error page, and layout problems (see
[Layout checks](#layout-checks)). It exits 1 only when the
branch has new errors. A screenshot diff alone exits 0, since it may be the point of the change.
The Playwright HTML report under `.visual-diff/report/` shows the expected, actual, and diff
images for each changed page; `.visual-diff/summary.json` has the full error text and
`.visual-diff/logs/` has every build, backend, and Playwright log.

## Widths, captures, and serving

Pages render at 1440px unless `--widths` asks for more: `375` (a phone) and `768` (a tablet) emulate
a touch screen, so the app's `(pointer: coarse)` styles apply as they would on a device. Each width
is a Playwright project, and records and screenshots are named `<width>/<page>`.

`--capture` renders the current branch only and saves every screenshot to
`.visual-diff/screenshots/<width>/<page>.png`, for attaching to a pull request or reviewing a
layout at a glance. With no base to compare against, console errors and failed API calls (main
already logs some on most pages) are counted and listed in `summary.json` without failing the run;
it exits 1 when a page fails to render (an uncaught exception, the error or not-found page, a page
still loading after 20 seconds, a case whose interaction failed, or a route with no case) or has a
layout problem. A page whose test fails outright, as when it runs past the 60-second timeout, gets
one more attempt: the capture lists the pages that rendered only then, and fails on a page that
fails both.

`--serve` seeds and serves the current branch the same way and leaves it running until Ctrl-C, so
you can click through it, or open it in a browser's device toolbar, signed in as the seeded Access
admin.

## Layout checks

After each screenshot, `layout.ts` measures the page for what makes it hard to use at its width
and records each problem as a `layout:` error:

- the page, the main column, or a dialog is wider than the viewport;
- below the `md` breakpoint (900px), a table scrolls sideways; and
- on a touch screen (375 and 768), an icon button, button, toggle button, or list row is under
  44px, the size the theme gives those controls there. The Autocomplete's clear and open buttons
  are exempt, since they sit inside the field. Other controls, such as checkboxes, chip delete
  icons, pagination buttons, and the rows-per-page select, aren't measured.

As with other errors, a diff fails only on problems the base doesn't have, and a capture fails on
any. Only what a case shows is measured: a folded section's contents aren't, until a case opens
it.

## In CI

The Screenshots workflow (`.github/workflows/screenshots.yml`) runs
`npm run visual-diff -- --capture --widths 375,768` on every pull request and push to `main`, and
uploads the screenshots, `summary.json` and the logs as the `screenshots` artifact for 14 days. It
fails as the capture does: on a page that doesn't render or has a layout problem. For a page that
needed a second attempt, `logs/head-playwright.log` in the artifact names the first attempt's error,
and `test-results-head/` keeps that attempt's Playwright trace, with its console output, network
requests, and screenshots up to the failure; open it with `npx playwright show-trace`. Both the seed
and the cases come from the branch, so a new route with no case, or a model change that `seed.py`
doesn't keep up with, fails it too.

## How it works

- **The base runs in a temporary `git worktree`** of `git merge-base HEAD <base>`, installed with
  `npm ci --ignore-scripts` so the base's `prepare` can't rewrite the shared `core.hooksPath`. The current branch
  is built from the working tree as it stands, uncommitted changes included. Both builds go to
  temporary directories, so the checkout's `build/` is untouched.
- **Each side gets its own SQLite database, backend, and static server on free ports.** The
  backends run in a virtualenv built from that side's `uv.lock` without dev dependencies, from a
  scratch directory, with a minimal environment, so neither the checkout's `.env` nor plugins
  installed in its `.venv` leak in. A dev server already running on 3000 or 6060 is left alone.
- **Both sides are seeded by `seed.py` from the current branch** with fixed ids (derived from
  names; `fixtures.json` lists the ones the spec links to) and timestamps offset from midnight UTC
  of the run. The browser clock is frozen
  relative to the same point, so relative dates ("in 5 days") match. Nothing calls Okta.
- **One spec, `pages.spec.ts` from the current branch, renders both sides.** The base run writes
  the screenshots and the branch run compares against them. A route the branch adds renders the
  not-found page on the base, so no expectation is written and the page reports as new rather than
  changed. The same goes for a case whose interaction (opening a dialog, expanding a row) can't run
  on the base because the control it uses is new.
- **The base's install and build are cached by commit**, and virtualenvs by lockfile, under
  `${XDG_CACHE_HOME:-~/.cache}/access-visual-diff`. The first run against a new merge base takes
  about 35 seconds on a laptop with warm npm and uv caches; later runs take about 25. The first
  run on a machine also downloads Playwright's Chromium.
- Ctrl-C stops every process it started and removes the worktree and temporary files.

## Screenshot noise

Up to 100 differing pixels per page count as noise: two launches of the same headless Chromium
still antialias a few glyphs a shade differently, by up to about 50 pixels on a page. A change to
spacing or layout moves far more than that, but a color change confined to a single word can land
near the limit (a grey "None" turning black moved about 150), so look closely at pages that
change only slightly.

## Keeping it current

- **New or renamed route:** add a case to `PAGES` in `pages.spec.ts`. If the page needs data the
  seed doesn't have, add the rows to `seed.py` and, if the spec links to them, their ids to
  `fixtures.json`. A run fails while a `<Route>` in `src/App.tsx` has no case.
- **A state worth seeing that a page only reaches by interaction** (a dialog, an expanded row, an
  open menu): add a case with an `open` step that brings the loaded page there. Set `fullPage`
  for a state that lives in the page rather than over it, and `widths` for one that exists only at
  some widths, such as a row that expands only below the `md` breakpoint.
- **Model change to a column the seed sets:** update `seed.py`. Both sides are seeded by the
  branch's copy, so it can only use columns that exist on both the branch and its merge base;
  a removed or renamed column breaks seeding of whichever side lacks it.
- **New model:** the merge base doesn't have it until the change lands, so look it up with
  `getattr(api.models, ...)` and seed its rows only when it is present, as the service principal
  rows are.
- **New loading indicator:** the spec waits for `[role="progressbar"]` and `.MuiSkeleton-root`
  to disappear. A loader that matches neither lets screenshots capture a half-loaded page; widen
  the selector in `waitForData`.
