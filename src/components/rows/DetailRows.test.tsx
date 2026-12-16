import * as React from 'react';
import {describe, it, expect, vi, beforeEach} from 'vitest';
import {render, screen} from '@testing-library/react';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {MemoryRouter} from 'react-router-dom';

// Stand in for the generated hook with react-query itself, so the cache behaves as it does in the
// app, counting the fetches and answering them as each test says.
type Answer = (groupId: string) => Promise<unknown>;
const server = vi.hoisted(() => ({fetches: 0, answer: null as unknown as Answer}));

vi.mock('../../api/apiComponents', async () => {
  const {useQuery} = await import('@tanstack/react-query');
  return {
    useGroupById: (variables: {pathParams: {groupId: string}}, options?: object) =>
      useQuery({
        queryKey: ['group', variables.pathParams.groupId],
        queryFn: () => {
          server.fetches += 1;
          return server.answer(variables.pathParams.groupId);
        },
        ...options,
      }),
  };
});

import {GroupTagChips, RoleDescription} from './DetailRows';

const SRE = {
  id: 'role-sre',
  name: 'Role-SRE',
  description: 'Site reliability engineers.',
  active_group_tags: [{active_tag: {id: 'tag-1', name: 'prod-access', enabled: true}}],
};

// Renders with a client configured as the app's is, and returns a way to show other content.
function renderWithClient(ui: React.ReactElement) {
  const client = new QueryClient({defaultOptions: {queries: {retry: false}}});
  const wrap = (node: React.ReactElement) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>
  );
  const view = render(wrap(ui));
  return (next: React.ReactElement) => view.rerender(wrap(next));
}

// Fails the way the app's fetcher does: with its `{status, payload}` shape rather than an Error.
const failWith = (payload: string) => () =>
  // eslint-disable-next-line @typescript-eslint/prefer-promise-reject-errors -- the fetcher's own error shape
  Promise.reject({status: 'unknown', payload});

beforeEach(() => {
  server.fetches = 0;
  server.answer = () => Promise.resolve(SRE);
});

describe('GroupTagChips', () => {
  it("shows the group's tags", async () => {
    renderWithClient(<GroupTagChips groupId="role-sre" />);
    expect(await screen.findByText('prod-access')).toBeInTheDocument();
  });

  it('says so while the tags load', () => {
    server.answer = () => new Promise(() => {});
    renderWithClient(<GroupTagChips groupId="role-sre" />);
    expect(screen.getByText('Loading tags…')).toBeInTheDocument();
  });

  it('says why the tags failed to load, rather than looking like a group with none', async () => {
    server.answer = failWith('Database unavailable');
    renderWithClient(<GroupTagChips groupId="role-sre" />);
    expect(await screen.findByText("Couldn't load tags: Database unavailable")).toBeInTheDocument();
  });

  it('fetches a group once however often rows showing it open', async () => {
    const show = renderWithClient(<GroupTagChips groupId="role-sre" />);
    await screen.findByText('prod-access');
    // A collapsed row unmounts its body, and opening it again mounts a new one.
    show(<></>);
    show(<GroupTagChips groupId="role-sre" />);
    expect(screen.getByText('prod-access')).toBeInTheDocument();
    expect(server.fetches).toBe(1);
  });
});

describe('RoleDescription', () => {
  it("shows the role's description", async () => {
    renderWithClient(<RoleDescription roleId="role-sre" />);
    expect(await screen.findByText('Site reliability engineers.')).toBeInTheDocument();
  });

  it('says so while the description loads', () => {
    server.answer = () => new Promise(() => {});
    renderWithClient(<RoleDescription roleId="role-sre" />);
    expect(screen.getByText("Loading the role's description…")).toBeInTheDocument();
  });

  it('says why the description failed to load', async () => {
    server.answer = failWith('Role not found');
    renderWithClient(<RoleDescription roleId="role-sre" />);
    expect(await screen.findByText("Couldn't load the role's description: Role not found")).toBeInTheDocument();
  });

  it('shares the fetch with the rows of every member who holds the role', async () => {
    renderWithClient(
      <>
        <RoleDescription roleId="role-sre" />
        <RoleDescription roleId="role-sre" />
      </>,
    );
    expect(await screen.findAllByText('Site reliability engineers.')).toHaveLength(2);
    expect(server.fetches).toBe(1);
  });
});
