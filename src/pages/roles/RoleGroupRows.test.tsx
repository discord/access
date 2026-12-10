import {describe, expect, it, vi} from 'vitest';
import {render, screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {MemoryRouter} from 'react-router-dom';

vi.mock('../../api/apiComponents', () => ({
  useGroupById: () => ({
    data: {active_group_tags: [{active_tag: {id: 't1', name: 'prod-access', enabled: true}}]},
  }),
}));

import {RoleGroupDetail, RoleGroupMapDetail} from '../../api/apiSchemas';
import {RoleGroupRows} from './RoleGroupRows';

const ROLE = {id: 'role-1', name: 'Role-SRE', type: 'role_group', description: 'Site reliability engineers.'};
const MAPPING = {
  id: 7,
  created_at: '2026-01-01T00:00:00Z',
  ended_at: null,
  active_group: {id: 'g1', name: 'Prod-Kubernetes-Admins', type: 'okta_group', description: 'Cluster admins.'},
} as unknown as RoleGroupMapDetail;

function renderRows(canRemove: boolean, onRemove = vi.fn()) {
  render(
    <MemoryRouter>
      <RoleGroupRows
        role={ROLE as unknown as RoleGroupDetail}
        owner
        groups={[['g1', [MAPPING]]]}
        canRemove={() => canRemove}
        onRemove={onRemove}
      />
    </MemoryRouter>,
  );
  return onRemove;
}

describe('RoleGroupRows', () => {
  it('expands to the group, its tags and the role path', async () => {
    renderRows(true);
    await userEvent.click(screen.getByRole('button', {name: /Prod-Kubernetes-Admins/}));
    expect(screen.getByText('Cluster admins.')).toBeInTheDocument();
    expect(screen.getByText('prod-access')).toBeInTheDocument();
    expect(screen.getByText('Role-SRE')).toBeInTheDocument();
    expect(screen.getByText('Site reliability engineers.')).toBeInTheDocument();
    expect(screen.getByRole('link', {name: /Open Prod-Kubernetes-Admins/})).toHaveAttribute(
      'href',
      '/groups/Prod-Kubernetes-Admins',
    );
  });

  it('asks through the caller before removing the role from the group', async () => {
    const onRemove = renderRows(true);
    await userEvent.click(screen.getByRole('button', {name: /Prod-Kubernetes-Admins/}));
    await userEvent.click(screen.getByRole('button', {name: 'Remove…'}));
    expect(onRemove).toHaveBeenCalledWith(expect.objectContaining({id: 'g1'}));
  });

  it('offers no removal to someone who cannot manage either side', async () => {
    renderRows(false);
    await userEvent.click(screen.getByRole('button', {name: /Prod-Kubernetes-Admins/}));
    expect(screen.queryByRole('button', {name: 'Remove…'})).not.toBeInTheDocument();
  });
});
