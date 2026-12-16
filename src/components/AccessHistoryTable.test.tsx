import {describe, expect, it, vi} from 'vitest';
import {render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {MemoryRouter} from 'react-router-dom';
import {ThemeProvider, createTheme} from '@mui/material/styles';

import dayjs from 'dayjs';

vi.mock('@mui/material/useMediaQuery', () => ({default: () => true}));

import {AuditUserGroupRow} from '../api/apiSchemas';
import AccessHistoryTable from './AccessHistoryTable';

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

const entries = [
  {
    id: 1,
    is_owner: true,
    created_at: dayjs().subtract(3, 'month').toISOString(),
    ended_at: null,
    created_actor: {id: 'u1', email: 'Avery.Admin@example.com', first_name: 'Avery', last_name: 'Admin'},
    created_reason: '',
  },
  {
    id: 2,
    is_owner: false,
    created_at: dayjs().subtract(5, 'month').toISOString(),
    ended_at: dayjs().add(6, 'day').toISOString(),
    created_actor: null,
    created_reason: 'Joined the security team',
    role_group_mapping: {role_group: {id: 'r1', name: 'Role-Security-Engineer'}},
  },
] as unknown as AuditUserGroupRow[];

describe('AccessHistoryTable on narrow screens', () => {
  it('lists each membership as a row that expands to who added it and why', async () => {
    render(
      <ThemeProvider theme={theme}>
        <MemoryRouter>
          <AccessHistoryTable accessEntries={entries} highlightColor="success" showEndedBy={false} />
        </MemoryRouter>
      </ThemeProvider>,
    );
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    const list = within(screen.getByRole('list', {name: 'access history'}));
    const [owner, member] = list.getAllByRole('button');
    expect(owner).toHaveTextContent('Owner');
    expect(owner).toHaveTextContent('Direct');
    expect(member).toHaveTextContent('Role-Security-Engineer');
    expect(member).toHaveTextContent('5 months ago → in 6 days');

    await userEvent.click(owner);
    expect(list.getByRole('link', {name: 'Avery Admin'})).toHaveAttribute('href', '/users/avery.admin@example.com');
    expect(list.getByText('No reason given')).toBeInTheDocument();

    await userEvent.click(member);
    expect(list.getByText('System')).toBeInTheDocument();
    expect(list.getByText('Joined the security team')).toBeInTheDocument();
  });
});
