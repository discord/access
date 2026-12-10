import {describe, expect, it, vi} from 'vitest';
import {render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {MemoryRouter} from 'react-router-dom';

let phone = false;
vi.mock('@mui/material/useMediaQuery', () => ({default: () => phone}));

import {AddDialogLayout, countOf} from './AddDialogLayout';

function renderLayout({error = '', onRemovePicked = vi.fn(), onCancel = vi.fn()} = {}) {
  render(
    <MemoryRouter>
      <form>
        <AddDialogLayout
          title="Add Members"
          notices={<p>Limited to 30 days.</p>}
          error={error}
          details={<label>For how long?</label>}
          search={<input aria-label="Search for Members to Add" />}
          picked={<ul aria-label="desktop picked" />}
          pickedItems={[
            {id: 'u1', name: 'Diana Garcia', primary: 'Diana Garcia', secondary: 'diana@example.com'},
            {id: 'u2', name: 'Kai Nakamura', primary: 'Kai Nakamura', secondary: 'kai@example.com'},
          ]}
          onRemovePicked={onRemovePicked}
          pickedLabel="Members to add"
          addLabel={`Add ${countOf(2, 'member', 'members')}`}
          onCancel={onCancel}
          submitting={false}
        />
      </form>
    </MemoryRouter>,
  );
  return {onRemovePicked, onCancel};
}

// Where each part sits in the document, to compare their order.
function position(element: Element) {
  return Array.from(document.querySelectorAll('*')).indexOf(element);
}

describe('AddDialogLayout', () => {
  it('keeps the long-standing order on wide screens', () => {
    phone = false;
    renderLayout({error: 'Group not found'});
    const order = [
      screen.getByText('Limited to 30 days.'),
      screen.getByRole('alert'),
      screen.getByText('For how long?'),
      screen.getByRole('textbox', {name: 'Search for Members to Add'}),
      screen.getByRole('list', {name: 'desktop picked'}),
    ].map(position);
    expect(order).toEqual([...order].sort((a, b) => a - b));
    expect(screen.getByRole('button', {name: 'Add'})).toHaveAttribute('type', 'submit');
  });

  it('leads with the search and picked rows on phones', async () => {
    phone = true;
    const {onRemovePicked, onCancel} = renderLayout();
    const rows = screen.getByRole('list', {name: 'Members to add'});
    const order = [
      screen.getByRole('textbox', {name: 'Search for Members to Add'}),
      rows,
      screen.getByText('Limited to 30 days.'),
      screen.getByText('For how long?'),
    ].map(position);
    expect(order).toEqual([...order].sort((a, b) => a - b));
    expect(within(rows).getByText('diana@example.com')).toBeInTheDocument();
    expect(screen.queryByRole('list', {name: 'desktop picked'})).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', {name: 'Remove Kai Nakamura'}));
    expect(onRemovePicked).toHaveBeenCalledWith('u2');
    expect(screen.getByRole('button', {name: 'Add 2 members'})).toHaveAttribute('type', 'submit');
    await userEvent.click(screen.getByRole('button', {name: 'Close'}));
    expect(onCancel).toHaveBeenCalledOnce();
  });

  it('shows an error over the buttons on phones, outside the scrolling content', () => {
    phone = true;
    renderLayout({error: 'Group not found'});
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Group not found');
    expect(alert.closest('.MuiDialogContent-root')).toBeNull();
    expect(position(screen.getByText('For how long?'))).toBeLessThan(position(alert));
    expect(position(alert)).toBeLessThan(position(screen.getByRole('button', {name: 'Cancel'})));
  });

  it('keeps the close button out of the title on phones', () => {
    phone = true;
    renderLayout();
    expect(screen.getByRole('heading', {name: 'Add Members'})).not.toContainElement(
      screen.getByRole('button', {name: 'Close'}),
    );
  });

  it('counts with the right noun', () => {
    expect(countOf(1, 'owner', 'owners')).toBe('1 owner');
    expect(countOf(3, 'owner', 'owners')).toBe('3 owners');
  });
});
