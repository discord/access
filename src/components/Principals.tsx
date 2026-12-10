import * as React from 'react';
import {Link as RouterLink} from 'react-router-dom';
import Autocomplete from '@mui/material/Autocomplete';
import Chip from '@mui/material/Chip';
import FormControl from '@mui/material/FormControl';
import TextField from '@mui/material/TextField';
import UserIcon from '@mui/icons-material/Person';
import RoleIcon from '@mui/icons-material/Diversity3';

import {useRoles, useUsers} from '../api/apiComponents';
import {OktaUserSummary, RoleGroupListItem} from '../api/apiSchemas';
import {displayUserName} from '../helpers';

export type RoleOption = Pick<RoleGroupListItem, 'id' | 'name'>;

export const ROLES_IN_ROLE_ERROR = 'Roles cannot be added to other Roles.';

/** Whether two id lists hold the same ids, ignoring order. */
export function sameIds(a: string[], b: string[]): boolean {
  const set = new Set(a);
  return set.size === new Set(b).size && b.every((id) => set.has(id));
}

/** Picks the entries of `options` named by `ids`, in the order `ids` gives. */
export function pickByIds<T extends {id: string}>(ids: string[] | undefined, options: T[] | undefined): T[] {
  const byId = new Map((options ?? []).map((option) => [option.id, option]));
  return (ids ?? []).flatMap((id) => {
    const option = byId.get(id);
    return option ? [option] : [];
  });
}

interface PrincipalChipsProps {
  users: OktaUserSummary[];
  roles: RoleOption[];
  struck?: boolean;
}

/**
 * Renders users and roles as chips linking to their pages.
 *
 * Args:
 *   users: The users to render.
 *   roles: The roles to render.
 *   struck: Render the chips crossed out, as values an approval replaced.
 */
export function PrincipalChips({users, roles, struck = false}: PrincipalChipsProps) {
  const sx = struck ? {textDecoration: 'line-through', opacity: 0.6} : undefined;
  return (
    <>
      {users.map((user) => (
        <Chip
          key={'user-' + user.id}
          icon={<UserIcon />}
          label={displayUserName(user)}
          component={RouterLink}
          to={`/users/${user.email.toLowerCase()}`}
          clickable
          size="small"
          variant="outlined"
          sx={sx}
        />
      ))}
      {roles.map((role) => (
        <Chip
          key={'role-' + role.id}
          icon={<RoleIcon />}
          label={role.name}
          component={RouterLink}
          to={`/roles/${role.name}`}
          clickable
          size="small"
          variant="outlined"
          sx={sx}
        />
      ))}
    </>
  );
}

interface PrincipalsFieldProps {
  label: string;
  users: OktaUserSummary[];
  roles: RoleOption[];
  onUsersChange: (users: OktaUserSummary[]) => void;
  onRolesChange: (roles: RoleOption[]) => void;
  rolesDisallowed: boolean;
  helperText?: string;
  error?: boolean;
}

// A user or a role, picked from one list.
type PrincipalOption = {kind: 'user'; user: OktaUserSummary} | {kind: 'role'; role: RoleOption};

function principalKey(option: PrincipalOption): string {
  return option.kind == 'user' ? 'user-' + option.user.id : 'role-' + option.role.id;
}

function principalLabel(option: PrincipalOption): string {
  return option.kind == 'user' ? displayUserName(option.user) : option.role.name;
}

/**
 * One picker naming the users and roles to grant one kind of access, with users and roles listed
 * under their own headings.
 *
 * Args:
 *   label: What the grant is, such as "Owners" or "Members".
 *   users: The selected users.
 *   roles: The selected roles.
 *   onUsersChange: Called with the new user selection.
 *   onRolesChange: Called with the new role selection.
 *   rolesDisallowed: Whether the group is a role, which cannot take roles. Roles are left out of the
 *     options, and any already selected are flagged so they can be removed.
 *   helperText: Shown beneath the picker.
 *   error: Flag the picker and the helper text as invalid.
 */
export function PrincipalsField(props: PrincipalsFieldProps) {
  const [searchInput, setSearchInput] = React.useState('');

  const {data: userSearchData} = useUsers({queryParams: {page: 1, size: 10, q: searchInput}});
  const {data: roleSearchData} = useRoles(
    {queryParams: {page: 1, size: 10, q: searchInput}},
    {enabled: !props.rolesDisallowed},
  );

  const rolesError = props.rolesDisallowed && props.roles.length > 0;
  const options: PrincipalOption[] = [
    ...(userSearchData?.items ?? []).map((user): PrincipalOption => ({kind: 'user', user})),
    ...(props.rolesDisallowed ? [] : (roleSearchData?.items ?? [])).map((role): PrincipalOption => ({
      kind: 'role',
      role,
    })),
  ];
  // Memoized because Autocomplete clears the typed search whenever `value` changes identity.
  const value = React.useMemo(
    (): PrincipalOption[] => [
      ...props.users.map((user): PrincipalOption => ({kind: 'user', user})),
      ...props.roles.map((role): PrincipalOption => ({kind: 'role', role})),
    ],
    [props.users, props.roles],
  );
  const helperText = rolesError ? ROLES_IN_ROLE_ERROR : props.helperText;

  return (
    <FormControl margin="normal" fullWidth>
      <Autocomplete
        multiple
        options={options}
        value={value}
        filterOptions={(x) => x}
        groupBy={(option) => (option.kind == 'user' ? 'Users' : 'Roles')}
        isOptionEqualToValue={(option, selected) => principalKey(option) == principalKey(selected)}
        getOptionKey={principalKey}
        getOptionLabel={principalLabel}
        onInputChange={(event, input) => setSearchInput(input)}
        onChange={(event, selected) => {
          props.onUsersChange(selected.flatMap((o) => (o.kind == 'user' ? [o.user] : [])));
          props.onRolesChange(selected.flatMap((o) => (o.kind == 'role' ? [o.role] : [])));
        }}
        renderValue={(selected, getItemProps) =>
          selected.map((option, index) => (
            <Chip
              variant="outlined"
              icon={option.kind == 'user' ? <UserIcon /> : <RoleIcon />}
              label={principalLabel(option)}
              color={option.kind == 'role' && props.rolesDisallowed ? 'error' : 'default'}
              {...getItemProps({index})}
              key={principalKey(option)}
            />
          ))
        }
        renderInput={(params) => (
          <TextField {...params} label={props.label} error={rolesError || props.error} helperText={helperText} />
        )}
      />
    </FormControl>
  );
}
