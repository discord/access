// Captures key pages for visual review. The ids and names below come from
// scripts/screenshots/seed.py.
import path from 'node:path';
import {expect, test, type Page} from '@playwright/test';

const OUTPUT_DIR = process.env.SCREENSHOTS_DIR ?? path.join(import.meta.dirname, 'screenshots');

const GROUP = '/groups/Engineering-Platform-Security';

interface Shot {
  name: string;
  path: string;
  // Opens whatever the shot is of (a dialog, say) once the page has loaded.
  open?: (page: Page) => Promise<void>;
}

const openDialog = (button: string) => async (page: Page) => {
  await page.getByRole('button', {name: button, exact: true}).first().click();
  await expect(page.getByRole('dialog')).toBeVisible();
};

const requests = (prefix: string, route: string, states: string[]): Shot[] =>
  states.map((state) => ({name: `${route}-${state}`, path: `/${route}/${prefix}-${state}`}));

const SHOTS: Shot[] = [
  {name: 'home', path: '/'},
  {name: 'groups', path: '/groups'},
  {name: 'group', path: GROUP},
  {name: 'group-audit', path: `${GROUP}/audit`},
  {name: 'role', path: '/roles/Role-SRE'},
  {name: 'user', path: '/users/priya.natarajan@example.com'},
  {name: 'tag', path: '/tags/prod-access'},
  {name: 'expiring-groups', path: '/expiring-groups'},
  {name: 'expiring-roles', path: '/expiring-roles'},
  ...requests('ar', 'requests', [
    'pending',
    'pending-owner',
    'pending-limited',
    'pending-own',
    'pending-own-app',
    'pending-own-none',
    'approved',
    'rejected',
  ]),
  ...requests('rr', 'role-requests', ['pending', 'pending-own', 'approved', 'rejected']),
  ...requests('gr', 'group-requests', ['pending', 'pending-app', 'pending-own', 'approved', 'rejected']),
  {name: 'add-members-dialog', path: GROUP, open: openDialog('Add Members')},
  {name: 'bulk-renewal-dialog', path: '/expiring-groups?owner_id=@me', open: openDialog('Bulk Review')},
];

async function settle(page: Page) {
  await page.waitForLoadState('networkidle');
  await expect(page.locator('.MuiCircularProgress-root')).toHaveCount(0);
  await page.evaluate(() => document.fonts.ready);
}

// The app scrolls inside <main>, which is one viewport tall, so a full-page
// capture alone stops at the fold. Grow the viewport to fit the content first.
async function fitViewportToContent(page: Page) {
  const viewport = page.viewportSize();
  if (viewport == null) return;
  const height = await page.evaluate(() =>
    Math.max(document.documentElement.scrollHeight, document.querySelector('main')?.scrollHeight ?? 0),
  );
  if (height > viewport.height) {
    await page.setViewportSize({width: viewport.width, height});
    await settle(page);
  }
}

for (const shot of SHOTS) {
  test(shot.name, async ({page}, testInfo) => {
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));

    await page.goto(shot.path);
    await settle(page);
    if (shot.open) {
      await shot.open(page);
      await settle(page);
    }

    await expect(page.getByText('An Unrecoverable Error Occurred')).toHaveCount(0);
    await expect(page.getByRole('heading', {name: 'Not Found'})).toHaveCount(0);
    expect(errors).toEqual([]);

    if (shot.open == null) {
      await fitViewportToContent(page);
    }
    await page.screenshot({
      path: path.join(OUTPUT_DIR, testInfo.project.name, `${shot.name}.png`),
      // A dialog is fixed to the viewport, so capture what is on screen.
      fullPage: shot.open == null,
      animations: 'disabled',
    });
  });
}
