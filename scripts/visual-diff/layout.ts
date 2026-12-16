/*
 * Checks a rendered page for what makes it hard to use at its width. `pages.spec.ts` runs it on
 * every case after the screenshot and records each problem as a `layout:` error, so a branch that
 * adds one fails the diff and a capture fails on any.
 */
import type {Page} from '@playwright/test';

// The theme's `md` breakpoint, below which tables give way to rows.
const MD = 900;

// A finger's smallest comfortable target, which the theme gives controls on touch screens.
const TOUCH_TARGET = 44;

/**
 * Lists the layout problems on the page as it stands: the page, the main column or a dialog wider
 * than the viewport; below `md`, a table that scrolls sideways; and on a touch screen, an icon
 * button, button, toggle button or list row under 44px. The Autocomplete's clear and open buttons
 * are exempt from the size check: they sit inside the field, which is the target a finger finds.
 *
 * @param page - the page to measure, loaded and in the state to check
 * @returns one sentence per problem, naming the element by its label or opening text; empty if
 *   there are none
 */
export async function layoutProblems(page: Page): Promise<string[]> {
  return page.evaluate(
    ([md, touchTarget]) => {
      const problems: string[] = [];
      const viewport = document.documentElement.clientWidth;
      const visible = (el: Element) =>
        (el as HTMLElement).offsetParent != null || getComputedStyle(el).position === 'fixed';
      const describe = (el: Element) => {
        const label = el.getAttribute('aria-label') ?? el.querySelector('[aria-label]')?.getAttribute('aria-label');
        const text = (el.textContent ?? '').replace(/\s+/g, ' ').trim().slice(0, 60);
        return label ? `"${label}"` : `starting "${text}"`;
      };

      const pageWidth = document.documentElement.scrollWidth;
      if (pageWidth > viewport) {
        problems.push(`the page is ${pageWidth}px wide in a ${viewport}px viewport`);
      }
      const main = document.querySelector('main');
      if (main != null && main.scrollWidth > main.clientWidth + 1) {
        problems.push(`the main column scrolls sideways: ${main.scrollWidth}px of content in ${main.clientWidth}px`);
      }
      for (const paper of document.querySelectorAll('.MuiDialog-paper')) {
        const box = paper.getBoundingClientRect();
        if (box.left < -0.5 || box.right > viewport + 0.5) {
          problems.push(`the dialog ${describe(paper)} spans ${Math.round(box.left)}–${Math.round(box.right)}px`);
        } else if (paper.scrollWidth > paper.clientWidth + 1) {
          problems.push(`the dialog ${describe(paper)} scrolls sideways`);
        }
      }
      if (viewport < md) {
        for (const table of document.querySelectorAll('.MuiTableContainer-root')) {
          if (visible(table) && table.scrollWidth > table.clientWidth + 1) {
            problems.push(
              `the table ${describe(table)} scrolls sideways: ${table.scrollWidth}px in ${table.clientWidth}px`,
            );
          }
        }
      }
      if (matchMedia('(pointer: coarse)').matches) {
        const controls = '.MuiIconButton-root, .MuiButton-root, .MuiListItemButton-root, .MuiToggleButton-root';
        const exempt = '.MuiAutocomplete-clearIndicator, .MuiAutocomplete-popupIndicator';
        for (const control of document.querySelectorAll(controls)) {
          const box = control.getBoundingClientRect();
          const round = control.classList.contains('MuiIconButton-root');
          if (box.width === 0 || !visible(control) || control.matches(exempt)) continue;
          if (box.height < touchTarget - 0.5 || (round && box.width < touchTarget - 0.5)) {
            problems.push(`the control ${describe(control)} is ${Math.round(box.width)}×${Math.round(box.height)}px`);
          }
        }
      }
      return problems;
    },
    [MD, TOUCH_TARGET],
  );
}
