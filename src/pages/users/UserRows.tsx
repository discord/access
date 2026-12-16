import * as React from 'react';
import {Link as RouterLink, useNavigate} from 'react-router-dom';

import Box from '@mui/material/Box';
import Divider from '@mui/material/Divider';
import Link from '@mui/material/Link';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import GroupIcon from '@mui/icons-material/People';

import {useGroupMembersByIdPut} from '../../api/apiComponents';
import {GroupDetail, OktaUserDetail, OktaUserGroupMemberDetail, RoleGroupDetail} from '../../api/apiSchemas';
import {displayUserName} from '../../helpers';
import {endingPhrase, latestMembership} from '../../components/Ending';
import {HeaderActionBar} from '../../components/HeaderActions';
import {AccessPathLine} from '../../components/rows/AccessPathLine';
import {AccessRow, AccessRowList} from '../../components/rows/AccessRow';
import {OpenPageLink, RowDescription} from '../../components/rows/DetailRows';
import {EmptyRows} from '../../components/rows/EmptyRows';
import {AccessPathChip, RowBadge} from '../../components/rows/RowChips';
import {sortByRole} from '../groups/MemberRows';

// Profile attributes shown on their own line under the name rather than in the list.
const HEADLINE_ATTRIBUTES = ['Pronouns', 'Name Pronunciation'];

// A user's name, contact details, every profile attribute and their manager, with the page's actions.
export function UserProfileCard({user, actions}: {user: OktaUserDetail; actions: React.ReactNode}) {
  const attributes = Object.entries(user.profile ?? {}).filter(
    ([key, value]) => value != null && !HEADLINE_ATTRIBUTES.includes(key),
  );
  const pronouns = [user.profile?.Pronouns, user.profile?.['Name Pronunciation']].filter(Boolean).join(' • ');
  return (
    <Paper sx={{p: 2}}>
      <Typography variant="h5" component="h1" sx={{fontWeight: 500, overflowWrap: 'anywhere'}}>
        {user.deleted_at != null ? (
          <>
            <s>{displayUserName(user)}</s> is Deleted
          </>
        ) : (
          displayUserName(user)
        )}
      </Typography>
      <Typography variant="body2" sx={{color: 'text.secondary', overflowWrap: 'anywhere'}}>
        {user.email?.toLowerCase()}
      </Typography>
      {pronouns && (
        <Typography variant="body2" sx={{mt: 0.25}}>
          {pronouns}
        </Typography>
      )}
      <Box
        component="dl"
        aria-label="Profile"
        sx={{
          display: 'grid',
          gridTemplateColumns: 'minmax(88px, max-content) minmax(0, 1fr)',
          columnGap: 1.5,
          rowGap: 0.75,
          alignItems: 'baseline',
          m: 0,
          mt: 1.5,
          '& dt': {typography: 'caption', color: 'text.secondary'},
          '& dd': {typography: 'body2', m: 0, overflowWrap: 'anywhere'},
        }}>
        {attributes.map(([key, value]) => (
          <React.Fragment key={key}>
            <dt>{key}</dt>
            <dd>{String(value)}</dd>
          </React.Fragment>
        ))}
        <dt>Reporting to</dt>
        <dd>
          {user.manager ? (
            <>
              <Link
                component={RouterLink}
                to={`/users/${user.manager.email.toLowerCase()}`}
                sx={{color: 'text.accent'}}>
                {displayUserName(user.manager)}
              </Link>
              {user.manager.profile?.Title && (
                <Box component="span" sx={{color: 'text.secondary'}}>
                  {' · '}
                  {user.manager.profile.Title}
                </Box>
              )}
            </>
          ) : (
            'No-one'
          )}
        </dd>
      </Box>
      <Divider sx={{mt: 2, mx: -2}} />
      <HeaderActionBar>{actions}</HeaderActionBar>
    </Paper>
  );
}

export interface UserGroupEntry {
  owner: boolean;
  // The user's memberships of one group on one side, one per access path.
  memberships: OktaUserGroupMemberDetail[];
}

interface UserGroupRowsProps {
  user: OktaUserDetail;
  entries: UserGroupEntry[];
  label: string;
  onRemoveRole: (removeGroup: GroupDetail, fromRole: RoleGroupDetail, owner: boolean) => void;
  onRemoveOwnDirect: (id: string, fromGroup: GroupDetail, owner: boolean) => void;
}

// A user's ownerships, then memberships, of a set of groups, as rows that expand to the group and each path.
export function UserGroupRows({user, entries, label, onRemoveRole, onRemoveOwnDirect}: UserGroupRowsProps) {
  const navigate = useNavigate();
  const putGroupUsers = useGroupMembersByIdPut({onSuccess: () => navigate(0)});

  if (entries.length === 0) {
    return <EmptyRows />;
  }
  return (
    <AccessRowList aria-label={label}>
      {entries.map(({owner, memberships}) => {
        // The slim membership group stands in for the detail, as on the desktop tables.
        const group = memberships[0].active_group as unknown as GroupDetail;
        const paths = [...memberships].sort(sortByRole);
        const removeDirect = () =>
          putGroupUsers.mutateAsync({
            body: owner
              ? {owners_to_remove: [user.id], members_to_add: [], members_to_remove: [], owners_to_add: []}
              : {members_to_remove: [user.id], members_to_add: [], owners_to_remove: [], owners_to_add: []},
            pathParams: {groupId: group.id},
          });
        return (
          <AccessRow
            key={`${owner ? 'owner' : 'member'}-${group.id}`}
            primary={group.name}
            badge={<RowBadge label={owner ? 'Owner' : 'Member'} />}
            secondary={
              <>
                {paths.map((path) => (
                  <AccessPathChip key={path.id} roleName={path.active_role_group_mapping?.active_role_group?.name} />
                ))}
                <span>· {endingPhrase(latestMembership(memberships).ended_at)}</span>
              </>
            }>
            <RowDescription description={group.description} />
            <Typography variant="overline" component="div" sx={{color: 'text.secondary', lineHeight: 2}}>
              Access paths · {paths.length}
            </Typography>
            <Stack sx={{gap: 1.5}}>
              {paths.map((path) => (
                <AccessPathLine
                  key={path.id}
                  userId={user.id}
                  membership={path}
                  group={group}
                  onRemoveRole={(roleGroup) => onRemoveRole(group, roleGroup, owner)}
                  onRemoveOwnDirect={(id) => onRemoveOwnDirect(id, group, owner)}
                  onRemoveDirect={removeDirect}
                />
              ))}
            </Stack>
            <OpenPageLink to={`/groups/${group.name}`} icon={<GroupIcon />}>
              Open {group.name}
            </OpenPageLink>
          </AccessRow>
        );
      })}
    </AccessRowList>
  );
}

// Ownerships first, then memberships, each by group name, keeping only names that match the search.
export function userGroupEntries(
  ownerships: Record<string, OktaUserGroupMemberDetail[]>,
  memberships: Record<string, OktaUserGroupMemberDetail[]>,
  filterGroupName: string | null | undefined,
): UserGroupEntry[] {
  const query = filterGroupName?.trim().toLowerCase() ?? '';
  const side = (groups: Record<string, OktaUserGroupMemberDetail[]>, owner: boolean) =>
    Object.values(groups)
      .filter((members) => (members[0]?.active_group?.name ?? '').toLowerCase().includes(query))
      .sort((a, b) => (a[0].active_group?.name ?? '').localeCompare(b[0].active_group?.name ?? ''))
      .map((members) => ({owner, memberships: members}));
  return [...side(ownerships, true), ...side(memberships, false)];
}
