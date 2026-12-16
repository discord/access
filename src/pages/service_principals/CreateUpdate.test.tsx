import {render, screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {MemoryRouter} from 'react-router-dom';
import {beforeEach, describe, expect, it, vi} from 'vitest';

const createMutate = vi.fn();
let createOptions: {onSettled: (result: unknown, error: unknown) => void} | undefined;
const OWNER = {id: 'owner-1', email: 'Owner@example.com', first_name: 'Olive', last_name: 'Owner'};
const ROLE = {id: 'role-1', name: 'Role-Deployers'};

vi.mock('../../api/apiComponents', () => ({
  useServicePrincipalsCreate: (options: typeof createOptions) => {
    createOptions = options;
    return {mutate: createMutate, isPending: false};
  },
  useServicePrincipalByIdPut: () => ({mutate: vi.fn(), isPending: false}),
  useUsers: () => ({data: {items: [OWNER]}}),
  useRoles: () => ({data: {items: [ROLE]}}),
}));
// Pinned rather than inherited from a developer's .env, which decides whether Description is required.
vi.mock('../../config/accessConfig', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../config/accessConfig')>()),
  requireDescriptions: false,
}));

import CreateUpdateServicePrincipal from './CreateUpdate';
import {OktaUserDetail} from '../../api/apiSchemas';
import {appName} from '../../config/accessConfig';

const admin = {
  id: 'u1',
  email: 'admin@example.com',
  active_group_memberships: [
    {
      active_group: {
        id: 'g-owners',
        name: `App-${appName}-Owners`,
        type: 'app_group',
        is_owner: true,
        app: {id: 'a1', name: appName},
      },
    },
  ],
} as unknown as OktaUserDetail;

let queryClient: QueryClient;

const renderDialog = (currentUser: OktaUserDetail) =>
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <CreateUpdateServicePrincipal currentUser={currentUser} />
      </MemoryRouter>
    </QueryClientProvider>,
  );

beforeEach(() => {
  createMutate.mockClear();
  createOptions = undefined;
  queryClient = new QueryClient();
});

describe('CreateUpdateServicePrincipal', () => {
  it('is hidden from non-admins', () => {
    renderDialog({id: 'u2', email: 'user@example.com'});
    expect(screen.queryByRole('button', {name: /Create Service Principal/})).toBeNull();
  });

  it('requires an owner, then submits the principal', async () => {
    renderDialog(admin);
    await userEvent.click(screen.getByRole('button', {name: /Create Service Principal/}));
    await userEvent.type(screen.getByLabelText(/Display name/), 'Deploy bot');
    await userEvent.type(screen.getByLabelText(/Description/), 'Ships releases');
    await userEvent.type(screen.getByLabelText(/client ID/), 'abc.access');

    const create = screen.getByRole('button', {name: 'Create'});
    expect(create).toBeDisabled();
    expect(screen.getByText('Name at least one owning user or role.')).toBeInTheDocument();

    // Users and roles are picked from the one Owners field.
    await userEvent.click(screen.getByLabelText('Owners'));
    expect(screen.getByText('Users')).toBeInTheDocument();
    expect(screen.getByText('Roles')).toBeInTheDocument();
    await userEvent.click(await screen.findByText('Olive Owner'));
    await userEvent.click(screen.getByLabelText('Owners'));
    await userEvent.click(await screen.findByText('Role-Deployers'));
    expect(create).toBeEnabled();
    await userEvent.click(create);

    expect(createMutate).toHaveBeenCalledWith({
      body: {
        display_name: 'Deploy bot',
        description: 'Ships releases',
        subject: 'abc.access',
        owner_user_ids: ['owner-1'],
        owner_role_ids: ['role-1'],
      },
    });
  });

  it('refreshes service principal lists once created', async () => {
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    renderDialog(admin);
    await userEvent.click(screen.getByRole('button', {name: /Create Service Principal/}));

    createOptions?.onSettled({id: 'sp_new'}, null);
    expect(invalidate).toHaveBeenCalledWith({queryKey: ['api', 'service-principals']});
  });
});
