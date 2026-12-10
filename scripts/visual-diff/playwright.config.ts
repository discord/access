/*
 * Playwright config for the visual diff. `run.js` invokes it once per side with the
 * VISUAL_DIFF_* environment variables set; it is not meant to be run on its own.
 */
import path from 'node:path';
import {defineConfig, devices} from '@playwright/test';

const side = process.env.VISUAL_DIFF_SIDE ?? 'head';
const outDir = process.env.VISUAL_DIFF_OUT_DIR ?? path.resolve(import.meta.dirname, '../../.visual-diff');

/**
 * The widths a page can be rendered at, each a project named for its width. The phone and tablet
 * widths emulate a touch screen, so the app's `(pointer: coarse)` styles apply there as they would
 * on a device.
 */
const WIDTHS = {
  '375': {viewport: {width: 375, height: 812}, isMobile: true, hasTouch: true},
  '768': {viewport: {width: 768, height: 1024}, isMobile: true, hasTouch: true},
  '1440': {viewport: {width: 1440, height: 900}},
};

// `run.js --widths` picks which of them run; the first one also runs the route-coverage check.
const widths = (process.env.VISUAL_DIFF_WIDTHS ?? '1440').split(',') as (keyof typeof WIDTHS)[];

// Set by `run.js --capture`, which saves screenshots instead of comparing them.
const capturing = process.env.VISUAL_DIFF_CAPTURE_DIR != null;

export default defineConfig({
  testDir: import.meta.dirname,
  testMatch: 'pages.spec.ts',
  outputDir: path.join(outDir, `test-results-${side}`),
  // Both sides write to and read from one directory, so the base run's screenshots become the
  // head run's expectations without anything ever being checked in.
  snapshotPathTemplate: path.join(outDir, 'snapshots', '{projectName}', '{arg}{ext}'),
  fullyParallel: true,
  workers: 4,
  // A capture records what a page shows wrong rather than failing on it, so its test fails only
  // when it times out or throws, or a route has no case. A failed page gets one fresh attempt, so a
  // one-off stall doesn't fail the job, and run.js lists the pages that needed it, so a stall that
  // keeps happening still shows. A diff makes no second attempt, since a changed screenshot fails
  // its test too.
  retries: capturing ? 1 : 0,
  timeout: 60_000,
  reporter:
    side === 'head' ? [['line'], ['html', {outputFolder: path.join(outDir, 'report'), open: 'never'}]] : [['line']],
  expect: {
    // Two launches of the same browser on the same page still antialias a few glyphs a shade
    // differently (up to about 50 pixels on a page here), so a handful of differing pixels is
    // treated as noise. A real change to layout, spacing, or color moves far more than this.
    toHaveScreenshot: {animations: 'disabled', caret: 'hide', scale: 'css', maxDiffPixels: 100},
  },
  use: {
    baseURL: process.env.VISUAL_DIFF_BASE_URL,
    locale: 'en-US',
    timezoneId: 'UTC',
    colorScheme: 'light',
    contextOptions: {reducedMotion: 'reduce'},
    // A capture on CI keeps the trace of a page's first attempt when it fails, even if the second
    // attempt renders the page, so the uploaded artifact holds that attempt's console output,
    // network requests, and screenshots up to the failure.
    trace: capturing && process.env.CI ? 'retain-on-first-failure' : 'off',
  },
  projects: widths.map((width) => ({
    name: width,
    use: {
      ...devices['Desktop Chrome'],
      ...WIDTHS[width],
      deviceScaleFactor: 1,
      // Software rendering with hinting and subpixel text off, so the same page renders to the
      // same pixels from one run to the next.
      launchOptions: {
        args: [
          '--disable-gpu',
          '--force-color-profile=srgb',
          '--font-render-hinting=none',
          '--disable-lcd-text',
          '--disable-font-subpixel-positioning',
        ],
      },
    },
  })),
});
