import {beforeEach, describe, expect, it, vi} from 'vitest';
import {render, screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {MemoryRouter, useLocation} from 'react-router-dom';

import QuickSwitcher from './QuickSwitcher';

vi.mock('../api/apiComponents', () => {
  const none = {data: {items: []}, isFetching: false};
  return {
    useUsers: () => none,
    useGroups: () => ({
      data: {items: [{id: 'g1', name: 'Engineering', type: 'okta_group', is_managed: true}]},
      isFetching: false,
    }),
    useRoles: () => none,
    useApps: () => none,
  };
});

// A phone: the search fills the screen, with Close and Clear buttons beside the field.
beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query.includes('max-width') || query.includes('pointer: coarse'),
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }));
  return () => vi.unstubAllGlobals();
});

function Location() {
  return <output aria-label="location">{useLocation().pathname}</output>;
}

// The page behind the dialog is hidden from the accessibility tree, so find it by its label.
const location = () => screen.getByLabelText('location', {selector: 'output'});

async function searchForEngineering(onClose = vi.fn()) {
  render(
    <MemoryRouter>
      <QuickSwitcher open onClose={onClose} />
      <Location />
    </MemoryRouter>,
  );
  await userEvent.type(screen.getByRole('textbox'), 'eng');
  await screen.findByText('Engineering');
  return onClose;
}

describe('QuickSwitcher', () => {
  it('opens the highlighted result on Enter in the field', async () => {
    const onClose = await searchForEngineering();
    await userEvent.keyboard('{Enter}');
    expect(onClose).toHaveBeenCalledOnce();
    expect(location()).toHaveTextContent('/groups/Engineering');
  });

  it('closes, without opening a result, on Enter on Close search', async () => {
    const onClose = await searchForEngineering();
    screen.getByRole('button', {name: 'Close search'}).focus();
    await userEvent.keyboard('{Enter}');
    expect(onClose).toHaveBeenCalledOnce();
    expect(location()).toHaveTextContent(/^\/$/);
  });

  it('clears, without opening a result, on Enter on Clear search', async () => {
    const onClose = await searchForEngineering();
    screen.getByRole('button', {name: 'Clear search'}).focus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByRole('textbox')).toHaveValue('');
    expect(onClose).not.toHaveBeenCalled();
    expect(location()).toHaveTextContent(/^\/$/);
  });
});
