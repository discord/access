import {describe, expect, it, vi} from 'vitest';
import {render, screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {MemoryRouter} from 'react-router-dom';
import {ThemeProvider, createTheme} from '@mui/material/styles';

import {AccessRow, AccessRowList} from './AccessRow';
import {RowsFallback} from './EmptyRows';
import {ConfirmIconButton, InlineConfirm} from './InlineConfirm';
import {AccessPathChip, RowBadge, TagChip} from './RowChips';

// Rows read `palette.highlight.*`, which the app's theme adds.
const base = createTheme();
const theme = createTheme(base, {
  palette: {
    highlight: {
      success: base.palette.augmentColor({color: {main: 'rgb(0, 255, 0)'}, name: 'success'}),
      warning: base.palette.augmentColor({color: {main: 'rgb(255, 255, 0)'}, name: 'warning'}),
      danger: base.palette.augmentColor({color: {main: 'rgb(255, 0, 0)'}, name: 'danger'}),
      info: base.palette.augmentColor({color: {main: 'rgb(204, 204, 204)'}, name: 'info'}),
    },
  },
});

function renderRows(ui: React.ReactNode) {
  return render(
    <ThemeProvider theme={theme}>
      <MemoryRouter>
        <AccessRowList>{ui}</AccessRowList>
      </MemoryRouter>
    </ThemeProvider>,
  );
}

describe('AccessRow', () => {
  it('shows both lines and the badge', () => {
    renderRows(<AccessRow primary="Jamie Martinez" badge={<RowBadge label="Member" />} secondary="ends in 21 days" />);
    expect(screen.getByText('Jamie Martinez')).toBeInTheDocument();
    expect(screen.getByText('Member')).toBeInTheDocument();
    expect(screen.getByText('ends in 21 days')).toBeInTheDocument();
  });

  it('links to its page when it has one', () => {
    renderRows(<AccessRow primary="Role-SRE" to="/roles/Role-SRE" />);
    expect(screen.getByRole('link', {name: /Role-SRE/})).toHaveAttribute('href', '/roles/Role-SRE');
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('expands in place when it has no page', async () => {
    renderRows(
      <AccessRow primary="Jamie Martinez">
        <span>Access paths</span>
      </AccessRow>,
    );
    const row = screen.getByRole('button', {name: /Jamie Martinez/});
    expect(row).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('Access paths')).not.toBeInTheDocument();

    await userEvent.click(row);
    expect(row).toHaveAttribute('aria-expanded', 'true');
    const body = screen.getByText('Access paths');
    expect(document.getElementById(row.getAttribute('aria-controls')!)).toContainElement(body);
  });

  it('runs its action when it opens something other than a page', async () => {
    const onClick = vi.fn();
    renderRows(<AccessRow primary="Request individual access" onClick={onClick} selected />);
    const row = screen.getByRole('button', {name: /Request individual access/});
    expect(row).toHaveClass('Mui-selected');
    expect(row).not.toHaveAttribute('aria-expanded');
    await userEvent.click(row);
    expect(onClick).toHaveBeenCalledOnce();
  });

  it('prefers the link when given both a page and a body', () => {
    renderRows(
      <AccessRow primary="Role-SRE" to="/roles/Role-SRE">
        <span>Body</span>
      </AccessRow>,
    );
    expect(screen.getByRole('link')).not.toHaveAttribute('aria-expanded');
    expect(screen.queryByText('Body')).not.toBeInTheDocument();
  });

  it('takes its tint from the theme highlight colours', () => {
    renderRows(<AccessRow primary="Rejected request" tint="danger" />);
    expect(screen.getByRole('listitem')).toHaveStyle({backgroundColor: 'rgb(255, 0, 0)'});
  });

  it('keeps a trailing action separate from the row', async () => {
    const review = vi.fn();
    renderRows(
      <AccessRow primary="Engineering" to="/groups/Engineering" action={<button onClick={review}>Review</button>} />,
    );
    await userEvent.click(screen.getByRole('button', {name: 'Review'}));
    expect(review).toHaveBeenCalledOnce();
    expect(screen.getByRole('link')).not.toContainElement(screen.getByRole('button', {name: 'Review'}));
  });
});

describe('RowsFallback', () => {
  it('says nothing while the page loads, so the list never reads as empty early', () => {
    const {container} = render(<RowsFallback data={undefined} error={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('says None once an empty page arrives, and nothing beside rows', () => {
    const {container, rerender} = render(<RowsFallback data={{items: []}} error={null} />);
    expect(container).toHaveTextContent(/^None$/);
    rerender(<RowsFallback data={{items: [{id: 'group-1'}]}} error={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('shows why the page failed to load instead of None', () => {
    render(<RowsFallback data={undefined} error={{payload: 'Network error (Failed to fetch)'}} />);
    expect(screen.getByRole('alert')).toHaveTextContent('Network error (Failed to fetch)');
    expect(screen.queryByText('None')).not.toBeInTheDocument();
  });
});

describe('row chips', () => {
  it('fills Direct and outlines a role, as the desktop tables do', () => {
    render(
      <>
        <AccessPathChip />
        <AccessPathChip roleName="Role-SRE" />
      </>,
    );
    expect(screen.getByText('Direct').closest('.MuiChip-root')).toHaveClass('MuiChip-filled');
    expect(screen.getByText('Role-SRE').closest('.MuiChip-root')).toHaveClass('MuiChip-outlined');
  });

  it('marks tags with the tag icon and outlines tags from an app', () => {
    render(
      <>
        <TagChip name="prod-access" />
        <TagChip name="from-app" fromApp />
      </>,
    );
    const direct = screen.getByText('prod-access').closest('.MuiChip-root')!;
    expect(direct).toHaveClass('MuiChip-filled');
    expect(direct.querySelector('[data-testid="LocalOfferIcon"]')).not.toBeNull();
    expect(screen.getByText('from-app').closest('.MuiChip-root')).toHaveClass('MuiChip-outlined');
  });
});

describe('InlineConfirm', () => {
  it('calls back for each answer', async () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(<InlineConfirm message="Remove Jamie's direct membership?" onConfirm={onConfirm} onCancel={onCancel} />);
    expect(screen.getByRole('group', {name: "Remove Jamie's direct membership?"})).toBeInTheDocument();
    expect(screen.getByRole('button', {name: 'Cancel'})).toHaveFocus();

    await userEvent.click(screen.getByRole('button', {name: 'Cancel'}));
    expect(onCancel).toHaveBeenCalledOnce();
    await userEvent.click(screen.getByRole('button', {name: 'Remove'}));
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it('disables both answers until the change saves', async () => {
    let save!: () => void;
    const onConfirm = () =>
      new Promise<void>((resolve) => {
        save = resolve;
      });
    render(<InlineConfirm message="Remove?" onConfirm={onConfirm} onCancel={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', {name: 'Remove'}));
    for (const button of screen.getAllByRole('button')) {
      expect(button).toBeDisabled();
    }

    save();
    await waitFor(() => expect(screen.getByRole('button', {name: 'Cancel'})).toBeEnabled());
  });

  it('shows why the change failed, and can try again', async () => {
    const onConfirm = vi
      .fn()
      .mockRejectedValueOnce({status: 403, payload: 'Only owners can remove members'})
      .mockResolvedValueOnce(undefined);
    render(<InlineConfirm message="Remove?" onConfirm={onConfirm} onCancel={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', {name: 'Remove'}));
    expect(await screen.findByRole('alert')).toHaveTextContent('Only owners can remove members');

    await userEvent.click(screen.getByRole('button', {name: 'Remove'}));
    expect(onConfirm).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });
});

describe('ConfirmIconButton', () => {
  it('asks before removing', async () => {
    const onConfirm = vi.fn();
    render(
      <ConfirmIconButton aria-label="remove tag" message="Remove tag prod-access?" onConfirm={onConfirm}>
        x
      </ConfirmIconButton>,
    );
    await userEvent.click(screen.getByRole('button', {name: 'remove tag'}));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByText('Remove tag prod-access?')).toBeVisible();

    await userEvent.click(screen.getByRole('button', {name: 'Remove'}));
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it('closes once the change is made', async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(
      <ConfirmIconButton aria-label="remove tag" message="Remove tag prod-access?" onConfirm={onConfirm}>
        x
      </ConfirmIconButton>,
    );
    await userEvent.click(screen.getByRole('button', {name: 'remove tag'}));
    await userEvent.click(screen.getByRole('button', {name: 'Remove'}));
    await waitFor(() => expect(screen.queryByText('Remove tag prod-access?')).not.toBeInTheDocument());
  });

  it('stays open to show why the change failed', async () => {
    const onConfirm = vi.fn().mockRejectedValue({status: 'unknown', payload: 'Network error (Failed to fetch)'});
    render(
      <ConfirmIconButton aria-label="remove tag" message="Remove tag prod-access?" onConfirm={onConfirm}>
        x
      </ConfirmIconButton>,
    );
    await userEvent.click(screen.getByRole('button', {name: 'remove tag'}));
    await userEvent.click(screen.getByRole('button', {name: 'Remove'}));
    expect(await screen.findByRole('alert')).toHaveTextContent('Network error (Failed to fetch)');
    expect(screen.getByText('Remove tag prod-access?')).toBeVisible();
  });

  it('does nothing when cancelled', async () => {
    const onConfirm = vi.fn();
    render(
      <ConfirmIconButton aria-label="remove tag" message="Remove tag prod-access?" onConfirm={onConfirm}>
        x
      </ConfirmIconButton>,
    );
    await userEvent.click(screen.getByRole('button', {name: 'remove tag'}));
    await userEvent.click(screen.getByRole('button', {name: 'Cancel'}));
    expect(onConfirm).not.toHaveBeenCalled();
  });
});
