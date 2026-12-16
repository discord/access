import {beforeEach, describe, expect, it, vi} from 'vitest';
import {render, screen} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import EditIcon from '@mui/icons-material/Edit';

let phone = false;
vi.mock('@mui/material/useMediaQuery', () => ({default: () => phone}));
vi.mock('../api/apiComponents', () => ({useGroupByIdDelete: () => ({mutate: vi.fn(), isPending: false})}));

import {GroupDetail, OktaUserDetail} from '../api/apiSchemas';
import DeleteGroup from '../pages/groups/Delete';
import {HeaderAction, HeaderActionBar} from './HeaderActions';

const GROUP = {id: 'group-1', name: 'Engineering', type: 'okta_group', is_managed: true} as GroupDetail;
const OWNER = {id: 'owner', active_group_ownerships: [{active_group: {id: 'group-1'}}]} as unknown as OktaUserDetail;
const MEMBER = {id: 'member', active_group_ownerships: []} as unknown as OktaUserDetail;

function renderBar(ui: React.ReactNode) {
  return render(
    <MemoryRouter>
      <HeaderActionBar>{ui}</HeaderActionBar>
    </MemoryRouter>,
  );
}

describe('HeaderAction', () => {
  beforeEach(() => {
    phone = false;
  });

  it('is an icon named by its aria-label on wide screens', () => {
    renderBar(<HeaderAction label="Users audit" aria-label="audit" icon={<EditIcon />} to="/groups/g/audit" />);
    expect(screen.getByRole('link', {name: 'audit'})).toHaveAttribute('href', '/groups/g/audit');
    expect(screen.queryByText('Users audit')).not.toBeInTheDocument();
  });

  it('shows its label on narrow screens', () => {
    phone = true;
    renderBar(<HeaderAction label="Users audit" aria-label="audit" icon={<EditIcon />} to="/groups/g/audit" />);
    expect(screen.getByRole('toolbar', {name: 'Actions'})).toBeInTheDocument();
    expect(screen.getByRole('link', {name: 'Users audit'})).toHaveAttribute('href', '/groups/g/audit');
  });

  it('opens pages outside the app in a new tab', () => {
    phone = true;
    renderBar(<HeaderAction label="Open in Okta" aria-label="Open in Okta" icon={<EditIcon />} href="https://idp" />);
    expect(screen.getByRole('link', {name: 'Open in Okta'})).toHaveAttribute('target', '_blank');
  });
});

describe('header actions keep their permissions when labelled', () => {
  beforeEach(() => {
    phone = true;
  });

  it('offers Delete to a group owner', () => {
    renderBar(<DeleteGroup currentUser={OWNER} group={GROUP} />);
    expect(screen.getByRole('button', {name: 'Delete'})).toBeInTheDocument();
  });

  it('hides Delete from someone who cannot manage the group', () => {
    renderBar(<DeleteGroup currentUser={MEMBER} group={GROUP} />);
    expect(screen.queryByRole('button', {name: 'Delete'})).not.toBeInTheDocument();
  });

  it('hides Delete on an app owner group, as on wide screens', () => {
    const ownerGroup = {...GROUP, type: 'app_group', is_owner: true} as unknown as GroupDetail;
    renderBar(<DeleteGroup currentUser={OWNER} group={ownerGroup} />);
    expect(screen.queryByRole('button', {name: 'Delete'})).not.toBeInTheDocument();
  });
});
