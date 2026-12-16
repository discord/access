import type {ReactNode} from 'react';
import {describe, it, expect, vi, beforeEach} from 'vitest';
import {render, screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';

import {DeletionRequestByIdPutVariables} from '../../api/apiComponents';
import {DeletionRequestDetail, OktaUserDetail, RequestReviewers} from '../../api/apiSchemas';
import {ACCESS_APP_RESERVED_NAME} from '../../authorization';

const resolveMutate = vi.fn<(variables: DeletionRequestByIdPutVariables) => void>();

const REQUESTER = {id: 'requester-0000000000', email: 'requester@example.com', display_name: 'Rita Requester'};
const OWNER = {id: 'owner-00000000000000', email: 'owner@example.com', display_name: 'Olive Owner'};
const APP = {id: 'app-0000000000000000', name: 'Wiki', description: 'The company wiki'};

const GROUP_REQUEST = {
  id: 'request-000000000000',
  status: 'PENDING',
  created_at: '2026-09-01T00:00:00Z',
  requester: REQUESTER,
  group_id: 'group-00000000000000',
  group: {
    id: 'group-00000000000000',
    name: 'App-Wiki-Editors',
    description: 'Edit the wiki',
    type: 'app_group',
    app_id: APP.id,
    app: {id: APP.id, name: APP.name},
  },
  request_reason: 'Editors moved to a role',
} as unknown as DeletionRequestDetail;

const APP_REQUEST = {
  ...GROUP_REQUEST,
  group_id: null,
  group: null,
  app_id: APP.id,
  app: APP,
} as unknown as DeletionRequestDetail;

const REVIEWERS = {
  reviewers_by_level: [{owner_level: 'group_owners', reviewers: [OWNER]}],
} as unknown as RequestReviewers;

const APP_GROUPS = [
  {id: 'owners-group-0000000', name: 'App-Wiki-Owners', is_owner: true, member_count: 0, owner_count: 2},
  {id: 'group-00000000000000', name: 'App-Wiki-Editors', is_owner: false, member_count: 12, owner_count: 1},
];

let deletionRequest: DeletionRequestDetail = GROUP_REQUEST;
let appGroupsTotal = APP_GROUPS.length;
const reviewersQuery = vi.fn();
const appGroupsQuery = vi.fn();

vi.mock('react-router-dom', () => {
  return {
    useNavigate: () => vi.fn(),
    useParams: () => ({id: GROUP_REQUEST.id}),
    Link: ({children}: {children?: ReactNode}) => children,
  };
});

const ADMIN = {
  id: 'admin-00000000000000',
  email: 'admin@example.com',
  active_group_ownerships: [],
  active_group_memberships: [
    {active_group: {type: 'app_group', is_owner: true, app: {name: ACCESS_APP_RESERVED_NAME}}},
  ],
} as unknown as OktaUserDetail;

const GROUP_OWNER = {
  ...OWNER,
  active_group_ownerships: [{active_group: {id: GROUP_REQUEST.group_id, type: 'app_group', is_owner: false}}],
  active_group_memberships: [],
} as unknown as OktaUserDetail;

const APP_OWNER = {
  ...OWNER,
  active_group_ownerships: [{active_group: {id: 'owners-group-0000000', type: 'app_group', is_owner: true, app: APP}}],
  active_group_memberships: [],
} as unknown as OktaUserDetail;

const OTHER_USER = {
  id: 'other-00000000000000',
  email: 'other@example.com',
  active_group_ownerships: [],
  active_group_memberships: [],
} as unknown as OktaUserDetail;

let currentUser: OktaUserDetail = ADMIN;
vi.mock('../../authentication', () => ({useCurrentUser: () => currentUser}));

vi.mock('../../api/apiComponents', () => ({
  useDeletionRequestById: () => ({data: deletionRequest, isError: false, isLoading: false}),
  useDeletionRequestByIdPut: () => ({mutate: resolveMutate}),
  useDeletionRequestReviewers: (variables: unknown, options: {enabled: boolean}) => {
    reviewersQuery(options);
    return {data: options.enabled ? REVIEWERS : undefined};
  },
  useAppGroupsById: (variables: unknown) => {
    appGroupsQuery(variables);
    return {data: {items: APP_GROUPS, total: appGroupsTotal, page: 1}};
  },
}));

import ReadDeletionRequest from './Read';

const renderPage = () =>
  render(
    <QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}>
      <ReadDeletionRequest />
    </QueryClientProvider>,
  );

beforeEach(() => {
  resolveMutate.mockClear();
  reviewersQuery.mockClear();
  appGroupsQuery.mockClear();
  currentUser = ADMIN;
  deletionRequest = GROUP_REQUEST;
  appGroupsTotal = APP_GROUPS.length;
});

describe('an approver viewing a pending request', () => {
  it('warns what approving deletes and sends the approval with its reason', async () => {
    renderPage();

    expect(screen.getByText(/Approving deletes this app group right away/)).toBeInTheDocument();
    await userEvent.type(screen.getByRole('textbox'), 'No longer used');
    await userEvent.click(screen.getByRole('button', {name: /Approve/}));

    await waitFor(() => expect(resolveMutate).toHaveBeenCalledTimes(1));
    expect(resolveMutate.mock.calls[0][0]).toEqual({
      body: {approved: true, reason: 'No longer used'},
      pathParams: {deletionRequestId: GROUP_REQUEST.id},
    });
  });

  it('sends a rejection', async () => {
    renderPage();

    await userEvent.click(screen.getByRole('button', {name: /Reject/}));

    await waitFor(() => expect(resolveMutate).toHaveBeenCalledTimes(1));
    expect(resolveMutate.mock.calls[0][0].body).toEqual({approved: false, reason: ''});
  });

  it('lets an owner of the group approve it', () => {
    currentUser = GROUP_OWNER;
    renderPage();

    expect(screen.getByRole('button', {name: /Approve/})).toBeInTheDocument();
  });

  it("lets an owner of the group's app approve it", () => {
    currentUser = APP_OWNER;
    renderPage();

    expect(screen.getByRole('button', {name: /Approve/})).toBeInTheDocument();
  });

  it('warns that deleting an app deletes its groups, naming each', () => {
    deletionRequest = APP_REQUEST;
    currentUser = APP_OWNER;
    renderPage();

    expect(screen.getByText(/deletes this app and all 2 of its groups/)).toBeInTheDocument();
    expect(screen.getByText(/App-Wiki-Owners/)).toBeInTheDocument();
    expect(screen.getByText(/0 members, 2 owners/)).toBeInTheDocument();
    expect(screen.getByText(/12 members, 1 owner\)/)).toBeInTheDocument();
    expect(screen.queryByText(/more on the/)).not.toBeInTheDocument();
    expect(appGroupsQuery).toHaveBeenCalledWith({pathParams: {appId: APP.id}, queryParams: {size: 10}});
    expect(screen.getByText('The company wiki')).toBeInTheDocument();
  });

  it("points to the app's page for the groups it doesn't list", () => {
    deletionRequest = APP_REQUEST;
    appGroupsTotal = 14;
    renderPage();

    expect(screen.getByText(/deletes this app and all 14 of its groups/)).toBeInTheDocument();
    expect(screen.getByText(/and 12 more on the app's page/)).toBeInTheDocument();
  });

  it("doesn't list groups for a group's deletion", () => {
    renderPage();

    expect(appGroupsQuery).not.toHaveBeenCalled();
  });

  it("doesn't fetch the reviewers", () => {
    renderPage();

    expect(reviewersQuery).toHaveBeenCalledWith({enabled: false});
    expect(screen.queryByText('Olive Owner')).not.toBeInTheDocument();
  });
});

describe('the requester viewing their own pending request', () => {
  it('can withdraw it but not approve it, even as an Access admin', async () => {
    currentUser = {...ADMIN, id: REQUESTER.id};
    renderPage();

    expect(screen.queryByRole('button', {name: /Approve/})).not.toBeInTheDocument();
    expect(screen.queryByText(/Approving deletes/)).not.toBeInTheDocument();
    expect(screen.getByText('Olive Owner')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', {name: /Withdraw/}));
    await waitFor(() => expect(resolveMutate).toHaveBeenCalledTimes(1));
    expect(resolveMutate.mock.calls[0][0].body?.approved).toBe(false);
  });
});

describe('a user who cannot resolve the request', () => {
  it('sees who can review it, with no form', () => {
    currentUser = OTHER_USER;
    deletionRequest = APP_REQUEST;
    renderPage();

    expect(screen.queryByRole('button', {name: /Approve/})).not.toBeInTheDocument();
    expect(screen.queryByRole('button', {name: /Reject/})).not.toBeInTheDocument();
    expect(screen.getByText('Olive Owner')).toBeInTheDocument();
  });
});

describe('a resolved request', () => {
  it('names the approver and the deleted target', () => {
    deletionRequest = {
      ...GROUP_REQUEST,
      status: 'APPROVED',
      resolved_at: '2026-09-02T00:00:00Z',
      resolver: OWNER,
      resolution_reason: 'Cleaned up',
      group: {...GROUP_REQUEST.group!, deleted_at: '2026-09-02T00:00:00Z'},
    };
    renderPage();

    expect(screen.getByText(/approved the request and deleted the app group/)).toBeInTheDocument();
    expect(screen.getByText('Cleaned up')).toBeInTheDocument();
    expect(screen.queryByRole('button', {name: /Approve/})).not.toBeInTheDocument();
  });

  it('credits Access when a plugin resolved it', () => {
    deletionRequest = {...GROUP_REQUEST, status: 'REJECTED', resolved_at: '2026-09-02T00:00:00Z'};
    renderPage();

    expect(screen.getByText('Access')).toBeInTheDocument();
    expect(screen.getByText(/rejected the request/)).toBeInTheDocument();
  });
});
