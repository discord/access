/*
 * Visits every route in src/App.tsx, takes a screenshot, and records what went wrong while it
 * rendered and what makes it hard to use at its width (see layout.ts), once per width `run.js`
 * asks for (see WIDTHS in playwright.config.ts). `run.js` runs this one spec against the merge
 * base (writing the screenshots) and then against the current branch (comparing against them), so
 * a route or state the branch adds shows up as a new page rather than a failure. With `--capture`
 * it runs once, against the current branch, and saves the screenshots instead of comparing them.
 *
 * Each test writes a JSON record to VISUAL_DIFF_RESULTS_DIR; `run.js` diffs the two sides'
 * records to find errors that only the current branch has.
 */
import fs from 'node:fs';
import path from 'node:path';
import {expect, test, type Page, type Request} from '@playwright/test';

import {layoutProblems} from './layout';

const fixtures = JSON.parse(fs.readFileSync(path.join(import.meta.dirname, 'fixtures.json'), 'utf8'));
const {users, apps, groups, tags, servicePrincipals} = fixtures;

const side = process.env.VISUAL_DIFF_SIDE ?? 'head';
const resultsDir =
  process.env.VISUAL_DIFF_RESULTS_DIR ?? path.join(import.meta.dirname, '../../.visual-diff/results', side);
// Set by `run.js --capture`: save each screenshot here, under its width, instead of comparing it.
const captureDir = process.env.VISUAL_DIFF_CAPTURE_DIR;
// The seed's timestamps are offsets from the anchor; freezing the browser clock at a fixed offset
// from the same anchor makes every relative date ("3 days ago") identical on both sides. seed.py's
// CLOCK_OFFSET matches the 12 hours here.
const frozenNow = new Date(
  new Date(process.env.VISUAL_DIFF_ANCHOR ?? '2026-01-01T00:00:00Z').getTime() + 12 * 3600_000,
);

/** A project name in playwright.config.ts: the viewport width in CSS pixels. */
type Width = '375' | '768' | '1440';

interface PageCase {
  /** The `<Route path>` this case renders; used to check that every route is covered. */
  route: string;
  url: string;
  /** Screenshot and record name; defaults to a slug of `url`'s route. */
  name?: string;
  /** The catch-all route, where the not-found page is the expected render. */
  expectNotFound?: boolean;
  /** Brings the loaded page into the state to capture: opens a dialog or expands a row, say. */
  open?: (page: Page) => Promise<void>;
  /**
   * Whether to capture the whole page rather than the viewport. Defaults to true unless `open` is
   * set, since a dialog or drawer is fixed to the viewport; set it for a state that lives in the
   * page, such as an expanded row.
   */
  fullPage?: boolean;
  /** The widths the state exists at, when not all of them. */
  widths?: Width[];
}

/** Opens the dialog behind a button and waits for it. */
const openDialog = (button: string) => async (page: Page) => {
  await page.getByRole('button', {name: button, exact: true}).first().click();
  await expect(page.getByRole('dialog')).toBeVisible();
};

/** Opens the add dialog behind a button and picks the first match for each query in its search. */
const pickInDialog = (button: string, queries: string[]) => async (page: Page) => {
  await openDialog(button)(page);
  const search = page.getByRole('dialog').getByRole('combobox', {name: /^Search for/});
  for (const query of queries) {
    await search.fill(query);
    await page.getByRole('option').first().click();
  }
};

/** The widths below `md`, where the navigation is a drawer opened from the app bar. */
const PHONE_AND_TABLET: Width[] = ['375', '768'];

/** Opens the navigation drawer from the app bar and waits for it to slide in. */
const openNav = async (page: Page) => {
  await page.getByRole('button', {name: 'open drawer'}).click();
  await expect(page.locator('.MuiDrawer-modal .MuiDrawer-paper')).toBeInViewport({ratio: 1});
};

/** Opens the navigation drawer and, in it, the Access Requests section. */
const openNavSection = async (page: Page) => {
  await openNav(page);
  const section = page.getByRole('button').filter({hasText: /^Access Requests$/});
  await section.click();
  await expect(section).toHaveAttribute('aria-expanded', 'true');
};

/** Searches from the app bar and waits for every category's results to load. */
const searchFor = (query: string) => async (page: Page) => {
  await page
    .getByRole('button', {name: /^Search/})
    .filter({visible: true})
    .click();
  const dialog = page.getByRole('dialog', {name: 'Search'});
  await dialog.getByRole('textbox').fill(query);
  await expect(dialog.getByText('Groups', {exact: true})).toBeVisible();
  await expect(dialog.getByRole('progressbar')).toHaveCount(0);
};

/**
 * Expands the first row named like `row` in one of the lists that replace tables below `md`, and
 * waits for it to finish opening.
 */
const expandRow = (list: string, row: string) => async (page: Page) => {
  const button = page
    .getByRole('list', {name: list})
    .getByRole('button', {name: new RegExp(row)})
    .first();
  await button.click();
  await expect(button).toHaveAttribute('aria-expanded', 'true');
  const body = page.locator(`[id="${await button.getAttribute('aria-controls')}"]`);
  await expect(body).toHaveClass(/MuiCollapse-entered/);
};

/** Expands Jamie Martinez's row in a group page's member list. */
const expandMember = expandRow('members', 'Jamie Martinez');

/**
 * Asks to remove Jamie Martinez's direct membership: from the expanded row below `md`, from the
 * table's Direct chip above it.
 */
const askToRemoveDirect = async (page: Page) => {
  const list = page.getByRole('list', {name: 'members'});
  if (await list.isVisible()) {
    await expandMember(page);
    await list.getByRole('button', {name: 'Remove', exact: true}).first().click();
  } else {
    const row = page.getByRole('row', {name: /Jamie Martinez/});
    await row.locator('.MuiChip-root', {hasText: 'Direct'}).locator('.MuiChip-deleteIcon').click();
  }
  const question = page.getByRole('group', {name: /direct membership/});
  await expect(question).toBeVisible();
  await question.scrollIntoViewIfNeeded();
};

/**
 * Asks to take the tag off Prod-Kubernetes-Admins: from its expanded row below `md`, from the
 * groups table's remove button above it.
 */
const askToRemoveTag = async (page: Page) => {
  const list = page.getByRole('list', {name: 'groups with tag'});
  if (await list.isVisible()) {
    await expandRow('groups with tag', 'Prod-Kubernetes-Admins')(page);
    await list.getByRole('button', {name: 'Remove tag'}).click();
  } else {
    await page
      .getByRole('row', {name: /Prod-Kubernetes-Admins/})
      .getByRole('button', {name: 'remove tag'})
      .click();
  }
  const question = page.getByRole('group', {name: /Remove tag prod-access/});
  await expect(question).toBeVisible();
  await question.scrollIntoViewIfNeeded();
};

/**
 * Marks for renewal a membership of Prod-Kubernetes-Admins, whose tag limits renewals to 30 days and
 * requires a reason: from its row below `md`, where the folded details then open to ask for the
 * reason, from the grid above it.
 */
const renewConstrainedRow = async (page: Page) => {
  await openDialog('Bulk Review')(page);
  const dialog = page.getByRole('dialog');
  const rows = dialog.getByRole('list', {name: 'access to review'});
  const row = (await rows.isVisible())
    ? rows.getByRole('group', {name: /membership of Prod-Kubernetes-Admins/})
    : dialog.getByRole('row').filter({hasText: 'Prod-Kubernetes-Admins'}).filter({hasText: 'Member'});
  await row.first().getByRole('button', {name: 'yes'}).click();
  await expect(dialog.getByText(/limited to 30 days/)).toBeVisible();
  if (await rows.isVisible()) {
    const details = dialog.getByRole('button', {expanded: true});
    await expect(details).toBeVisible();
    const body = page.locator(`[id="${await details.getAttribute('aria-controls')}"]`);
    await expect(body).toHaveClass(/MuiCollapse-entered/);
  }
};

/** Opens every app group from the app page's Expand button and waits for them to finish opening. */
const expandAppGroups = async (page: Page) => {
  await page.getByRole('button', {name: 'Expand', exact: true}).click();
  await expect(page.getByRole('button', {name: 'Collapse', exact: true})).toBeVisible();
  await expect(page.locator('.MuiAccordion-root .MuiCollapse-root:not(.MuiCollapse-entered)')).toHaveCount(0);
};

/** One case per seeded request, keyed by state in fixtures.json, for a request detail route. */
const requestCases = (route: string, ids: Record<string, string>): PageCase[] =>
  Object.entries(ids).map(([state, id]) => ({
    route: `/${route}/:id`,
    url: `/${route}/${id}`,
    name: `${route}-id-${state}`,
  }));

const PAGES: PageCase[] = [
  {route: '/', url: '/', name: 'home'},
  {route: '/', url: '/', name: 'home-nav-drawer', open: openNav, widths: PHONE_AND_TABLET},
  {route: '/', url: '/', name: 'home-nav-drawer-section', open: openNavSection, widths: PHONE_AND_TABLET},
  {route: '/', url: '/', name: 'home-quick-switcher', open: searchFor('eng')},
  {route: '/users', url: '/users'},
  {route: '/users/:id', url: '/users/@me', name: 'users-me'},
  {route: '/users/:id', url: `/users/${users.priya}`},
  {
    route: '/users/:id',
    url: `/users/${users.priya}`,
    name: 'users-id-group-expanded',
    open: expandRow('groups', 'Vault-Readers'),
    fullPage: true,
    widths: PHONE_AND_TABLET,
  },
  {route: '/users/:id/audit', url: `/users/${users.priya}/audit`},
  {route: '/groups', url: '/groups'},
  {route: '/groups/:id', url: `/groups/${groups.platformSecurity}`},
  {
    route: '/groups/:id',
    url: `/groups/${groups.platformSecurity}`,
    name: 'groups-id-add-members',
    open: openDialog('Add Members'),
  },
  {
    route: '/groups/:id',
    url: `/groups/${groups.platformSecurity}`,
    name: 'groups-id-add-members-picked',
    open: pickInDialog('Add Members', ['Brandon', 'Diana', 'Gregory']),
  },
  {
    route: '/groups/:id',
    url: `/groups/${groups.platformSecurity}`,
    name: 'groups-id-member-expanded',
    open: expandMember,
    fullPage: true,
    widths: PHONE_AND_TABLET,
  },
  {
    route: '/groups/:id',
    url: `/groups/${groups.platformSecurity}`,
    name: 'groups-id-remove-confirm',
    open: askToRemoveDirect,
  },
  {route: '/groups/:id', url: `/groups/${groups.kubecostViewers}`, name: 'groups-id-app-group'},
  {route: '/groups/:id/audit', url: `/groups/${groups.platformSecurity}/audit`},
  {
    route: '/groups/:id/audit',
    url: `/groups/${groups.platformSecurity}/audit`,
    name: 'groups-id-audit-expanded',
    open: expandRow('audit', 'Jamie Martinez'),
    fullPage: true,
    widths: PHONE_AND_TABLET,
  },
  {route: '/roles', url: '/roles'},
  {route: '/roles/:id', url: `/roles/${groups.sre}`},
  {
    route: '/roles/:id',
    url: `/roles/${groups.sre}`,
    name: 'roles-id-group-expanded',
    open: expandRow('groups owned by role membership', 'Prod-Kubernetes-Admins'),
    fullPage: true,
    widths: PHONE_AND_TABLET,
  },
  {
    route: '/roles/:id',
    url: `/roles/${groups.sre}`,
    name: 'roles-id-add-groups-picked',
    open: pickInDialog('Add Groups', ['Vault', 'Grafana']),
  },
  {route: '/roles/:id/audit', url: `/roles/${groups.sre}/audit`},
  {route: '/apps', url: '/apps'},
  {route: '/apps/:id', url: `/apps/${apps.kubecost}`},
  {
    route: '/apps/:id',
    url: `/apps/${apps.kubecost}`,
    name: 'apps-id-expanded',
    open: expandAppGroups,
    fullPage: true,
    // Not at 375: there the groups' member tables are still wider than the screen, which the layout
    // check reports.
    widths: ['768', '1440'],
  },
  {route: '/requests', url: '/requests'},
  ...requestCases('requests', fixtures.accessRequests),
  {route: '/expiring-groups', url: '/expiring-groups'},
  {
    route: '/expiring-groups',
    url: '/expiring-groups?owner_id=@me',
    name: 'expiring-groups-bulk-renewal',
    open: openDialog('Bulk Review'),
  },
  {
    route: '/expiring-groups',
    url: '/expiring-groups?owner_id=@me',
    name: 'expiring-groups-bulk-renewal-constraint',
    open: renewConstrainedRow,
  },
  {route: '/expiring-roles', url: '/expiring-roles'},
  {
    route: '/expiring-roles',
    url: '/expiring-roles?role_owner_id=@me',
    name: 'expiring-roles-role-owner',
    widths: PHONE_AND_TABLET,
  },
  {route: '/tags', url: '/tags'},
  {route: '/tags/:id', url: `/tags/${tags.prodAccess}`},
  {route: '/tags/:id', url: `/tags/${tags.prodAccess}`, name: 'tags-id-remove-confirm', open: askToRemoveTag},
  {route: '/service-principals', url: '/service-principals'},
  {route: '/service-principals/:id', url: `/service-principals/${servicePrincipals.deploy}`},
  {route: '/role-requests', url: '/role-requests'},
  ...requestCases('role-requests', fixtures.roleRequests),
  {route: '/group-requests', url: '/group-requests'},
  ...requestCases('group-requests', fixtures.groupRequests),
  {route: '/app-requests', url: '/app-requests'},
  ...requestCases('app-requests', fixtures.appRequests),
  {route: '/deletion-requests', url: '/deletion-requests'},
  ...requestCases('deletion-requests', fixtures.deletionRequests),
  {route: '*', url: '/visual-diff-unknown-page', name: 'not-found', expectNotFound: true},
];

/** Names a case by its route pattern, so a screenshot keeps its name when seed ids change. */
function caseName(c: PageCase): string {
  return c.name ?? c.route.replace(/^\//, '').replace(/:/g, '').replace(/\//g, '-');
}

const MAX_SCREENSHOT_HEIGHT = 10_000;

type ScreenshotOutcome = 'same' | 'changed' | 'new' | 'captured' | 'skipped';

interface PageRecord {
  /** `<width>/<case name>`, or a name of its own for a check that isn't a page. */
  name: string;
  url: string;
  errors: string[];
  screenshot: ScreenshotOutcome;
}

function writeRecord(record: PageRecord): void {
  const file = path.join(resultsDir, `${record.name}.json`);
  fs.mkdirSync(path.dirname(file), {recursive: true});
  fs.writeFileSync(file, JSON.stringify(record, null, 2));
}

/** Collects uncaught errors, console.error output, and failed API calls for one page. */
function watchForErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(`uncaught: ${error.message}`));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(`console.error: ${message.text()}`);
  });
  const apiPath = (url: string) => {
    const parsed = new URL(url);
    return parsed.pathname.startsWith('/api/') ? parsed.pathname + parsed.search : null;
  };
  page.on('response', (response) => {
    const p = apiPath(response.url());
    if (p && response.status() >= 400) errors.push(`api: ${response.request().method()} ${p} -> ${response.status()}`);
  });
  page.on('requestfailed', (request) => {
    const p = apiPath(request.url());
    // React's development-mode double mount cancels and reissues queries; a cancelled request
    // is not a failure.
    if (p && request.failure()?.errorText !== 'net::ERR_ABORTED')
      errors.push(`api: ${request.method()} ${p} failed (${request.failure()?.errorText})`);
  });
  return errors;
}

/**
 * Turns off CSS transitions and animations before the app mounts. A transition that has merely
 * finished can leave an element on its own compositor layer, which antialiases text a shade
 * differently from one run to the next.
 */
function disableMotion(): void {
  document.addEventListener('DOMContentLoaded', () => {
    const style = document.createElement('style');
    style.textContent =
      '*, *::before, *::after { transition: none !important; animation: none !important; caret-color: transparent !important; }';
    document.head.appendChild(style);
  });
}

/**
 * Grows the viewport to fit the page. The app scrolls inside its <main> element rather than the
 * document, so a full-page screenshot alone would stop at the first screenful.
 */
async function fitViewportToContent(page: Page): Promise<void> {
  const width = page.viewportSize()?.width ?? 1440;
  for (let i = 0; i < 2; i++) {
    const height = await page.evaluate(() =>
      Math.max(document.documentElement.scrollHeight, document.querySelector('main')?.scrollHeight ?? 0),
    );
    await page.setViewportSize({width, height: Math.min(height, MAX_SCREENSHOT_HEIGHT)});
  }
}

/** The requests a page has open, and when the last one to end did; see watchNetwork. */
interface NetworkWatch {
  open: Set<Request>;
  lastEnded: number;
}

/** Starts tracking the page's requests for waitForQuietNetwork; call it before the first goto. */
function watchNetwork(page: Page): NetworkWatch {
  const watch: NetworkWatch = {open: new Set(), lastEnded: Date.now()};
  page.on('request', (request) => watch.open.add(request));
  const end = (request: Request) => {
    watch.open.delete(request);
    watch.lastEnded = Date.now();
  };
  page.on('requestfinished', end);
  page.on('requestfailed', end);
  return watch;
}

/**
 * Waits until the page has had no request open for half a second, and throws after 20 seconds,
 * naming the requests still open. It stands in for Playwright's `networkidle` (as of 1.65), which
 * can be withdrawn for good once it has fired: if requests then start and all end before the
 * page's load event, that event withdraws it, and only a later request would fire it again. On CI
 * the app can take over half a second to start fetching, so `networkidle` fires first, and on a
 * page whose requests all end before its load event a wait for it never returns.
 */
async function waitForQuietNetwork(watch: NetworkWatch): Promise<void> {
  const deadline = Date.now() + 20_000;
  while (watch.open.size > 0 || Date.now() - watch.lastEnded < 500) {
    if (Date.now() > deadline) {
      const open = [...watch.open].map((request) => request.url()).join(', ');
      throw new Error(`requests still open: ${open || 'none, but new ones kept starting'}`);
    }
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

/** Waits until the page has no requests in flight and no spinner, skeleton, or progress bar. */
async function waitForData(page: Page, network: NetworkWatch): Promise<void> {
  await waitForQuietNetwork(network);
  await expect(page.locator('[role="progressbar"], .MuiSkeleton-root')).toHaveCount(0, {timeout: 20_000});
  await waitForQuietNetwork(network);
  await page.evaluate(() => document.fonts.ready);
}

/** The first line of a thrown error's message, which for a Playwright error names the step that failed. */
function firstLine(error: unknown): string {
  return (error instanceof Error ? error.message : String(error)).split('\n')[0];
}

for (const c of PAGES) {
  const name = caseName(c);

  test(name, async ({page}, testInfo) => {
    const width = testInfo.project.name as Width;
    test.skip(c.widths != null && !c.widths.includes(width), `not shown at ${width}px`);
    const errors = watchForErrors(page);
    // Only a capture makes a second attempt (see playwright.config.ts); run.js lists these apart.
    if (testInfo.retry > 0) errors.push('retry: rendered on a second attempt; the first failed');
    const network = watchNetwork(page);
    await page.clock.setFixedTime(frozenNow);
    await page.addInitScript(disableMotion);
    await page.goto(c.url);
    try {
      await waitForData(page, network);
    } catch (error) {
      errors.push(`page was still loading after 20s: ${firstLine(error)}`);
    }

    const notFound = await page.getByRole('heading', {name: 'Not Found', exact: true}).isVisible();
    const errorPage = await page.getByRole('heading', {name: 'An Unrecoverable Error Occurred'}).isVisible();
    if (notFound && !c.expectNotFound) errors.push('rendered the not-found page');
    if (errorPage) errors.push('rendered the error page');

    let opened = !notFound && !errorPage;
    if (c.open && opened) {
      try {
        await c.open(page);
        await waitForData(page, network);
      } catch (error) {
        opened = false;
        errors.push(`open: ${firstLine(error)}`);
      }
    }

    const fullPage = c.fullPage ?? c.open == null;
    let screenshot: ScreenshotOutcome;
    if (side === 'base' && ((notFound && !c.expectNotFound) || (c.open && !opened))) {
      // The route or state does not exist on the base yet. Writing no expectation makes the
      // current branch's render of it report as a new page.
      screenshot = 'skipped';
    } else {
      if (fullPage) await fitViewportToContent(page);
      if (captureDir) {
        await page.screenshot({
          path: path.join(captureDir, width, `${name}.png`),
          fullPage,
          animations: 'disabled',
          caret: 'hide',
          scale: 'css',
        });
        screenshot = 'captured';
      } else {
        const before = testInfo.errors.length;
        await expect.soft(page).toHaveScreenshot(`${name}.png`, {fullPage});
        const failures = testInfo.errors.slice(before);
        if (failures.length === 0) screenshot = 'same';
        else if (failures.some((e) => /snapshot doesn't exist/.test(e.message ?? ''))) screenshot = 'new';
        else screenshot = 'changed';
      }
    }

    // Measured after the screenshot, so a page with a problem is still captured for a look. A state
    // the base can't reach isn't measured: its case may have timed out, closing the page.
    if (screenshot !== 'skipped') {
      for (const problem of await layoutProblems(page)) errors.push(`layout: ${problem}`);
    }

    writeRecord({name: `${width}/${name}`, url: c.url, errors, screenshot});
  });
}

// Fails the current branch's run when a <Route> in src/App.tsx has no case above, so a new page
// can't silently go unrendered. Skipped on the base, which is checked against the same table, and
// run at one width only, since the answer doesn't depend on it.
test('route coverage', async () => {
  const {project, config} = test.info();
  test.skip(side !== 'head', 'checked against the current branch only');
  test.skip(project.name !== config.projects[0].name, 'checked at one width only');
  const appSource = fs.readFileSync(path.join(import.meta.dirname, '../../src/App.tsx'), 'utf8');
  const routes = [...appSource.matchAll(/<Route\s+path="([^"]+)"/g)].map((m) => m[1]);
  const covered = new Set(PAGES.map((c) => c.route));
  const errors = routes
    .filter((r) => !covered.has(r))
    .map((r) => `coverage: route "${r}" in src/App.tsx has no case in scripts/visual-diff/pages.spec.ts`);
  writeRecord({name: 'route-coverage', url: '', errors, screenshot: 'skipped'});
});
