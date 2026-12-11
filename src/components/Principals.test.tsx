import {describe, expect, it, vi} from 'vitest';
import {render, screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import {PrincipalsField} from './Principals';

const searches = vi.hoisted(() => [] as string[]);

vi.mock('../api/apiComponents', () => ({
  useUsers: ({queryParams}: {queryParams: {q: string}}) => {
    searches.push(queryParams.q);
    return {data: {items: []}};
  },
  useRoles: () => ({data: {items: []}}),
}));

const users: never[] = [];
const roles: never[] = [];

describe('PrincipalsField', () => {
  it('keeps the typed search across renders', async () => {
    render(
      <PrincipalsField
        label="Owners"
        users={users}
        roles={roles}
        onUsersChange={() => {}}
        onRolesChange={() => {}}
        rolesDisallowed={false}
      />,
    );
    const input = screen.getByLabelText('Owners');
    await userEvent.type(input, 'abc');

    expect(input).toHaveValue('abc');
    expect(searches).toContain('abc');
  });
});
