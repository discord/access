import * as React from 'react';
import {flushSync} from 'react-dom';
import {Link as RouterLink, useNavigate} from 'react-router-dom';

import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import ListItemButton from '@mui/material/ListItemButton';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import PersonIcon from '@mui/icons-material/Person';

import dayjs from 'dayjs';

import {GroupDetail, OktaUserGroupMemberDetail, RoleGroupDetail} from '../../api/apiSchemas';
import {useCurrentUser} from '../../authentication';
import {displayUserName} from '../../helpers';
import AccessMethodChip from '../../components/AccessMethodChip';
import {endingPhrase, latestMembership} from '../../components/Ending';
import {membershipRemovals, removeDirectAccessMessage} from '../../components/MembershipChip';
import {AccessRow, AccessRowList} from '../../components/rows/AccessRow';
import {InlineConfirm} from '../../components/rows/InlineConfirm';
import {AccessPathChip, RowBadge} from '../../components/rows/RowChips';

export interface MemberRemovalHandlers {
  onRemoveRole: (roleGroup: RoleGroupDetail) => void;
  onRemoveOwnDirect: (userId: string) => void;
  // Resolves once the removal saves, or rejects with why it failed.
  onRemoveDirect: (userId: string) => Promise<unknown>;
}

interface MemberRowsProps extends MemberRemovalHandlers {
  group: GroupDetail;
  owner: boolean;
  // One entry per user, already sorted, holding each of the user's memberships.
  members: Array<[string, OktaUserGroupMemberDetail[]]>;
  // When set, only these users' memberships are the group's own; anyone else is listed for owning the app.
  ownMembershipIds?: Set<string>;
  appOwner?: {name: string; userIds: Set<string>} | null;
  emptyText: string;
}

function sortByRole(a: OktaUserGroupMemberDetail, b: OktaUserGroupMemberDetail): number {
  const aName = a.active_role_group_mapping?.active_role_group?.name ?? '';
  const bName = b.active_role_group_mapping?.active_role_group?.name ?? '';
  return aName.localeCompare(bName);
}

function capitalize(text: string) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function MemberRows({
  group,
  owner,
  members,
  ownMembershipIds,
  appOwner,
  emptyText,
  ...handlers
}: MemberRowsProps) {
  const navigate = useNavigate();
  if (members.length === 0) {
    return (
      <Typography variant="body2" sx={{color: 'text.secondary', px: 2, py: 1.5}}>
        {emptyText}
      </Typography>
    );
  }
  return (
    <AccessRowList aria-label={owner ? 'owners' : 'members'}>
      {members.map(([userId, memberships]) => {
        const paths = ownMembershipIds == null || ownMembershipIds.has(userId) ? [...memberships].sort(sortByRole) : [];
        const ownsApp = appOwner != null && appOwner.userIds.has(userId);
        const user = memberships[0].active_user;
        return (
          <AccessRow
            key={userId}
            primary={displayUserName(user)}
            badge={<RowBadge label={owner ? 'Owner' : 'Member'} />}
            secondary={
              <>
                {paths.map((path) => (
                  <AccessPathChip key={path.id} roleName={path.active_role_group_mapping?.active_role_group?.name} />
                ))}
                {ownsApp && <Chip label={appOwner.name} color="primary" variant="outlined" size="small" />}
                <span>· {endingPhrase(latestMembership(memberships).ended_at)}</span>
              </>
            }>
            <Typography variant="overline" component="div" sx={{color: 'text.secondary', lineHeight: 2}}>
              Access paths · {paths.length + (ownsApp ? 1 : 0)}
            </Typography>
            <Stack sx={{gap: 1.5}}>
              {paths.map((path) => (
                <AccessPathLine key={path.id} userId={userId} membership={path} group={group} {...handlers} />
              ))}
              {ownsApp && (
                <Stack direction="row" sx={{gap: 1, alignItems: 'center', flexWrap: 'wrap'}}>
                  <Chip
                    label={appOwner.name}
                    color="primary"
                    variant="outlined"
                    size="small"
                    onClick={() => void navigate(`/apps/${appOwner.name}`)}
                  />
                  <Typography variant="caption" sx={{color: 'text.secondary'}}>
                    Owns the app
                  </Typography>
                </Stack>
              )}
            </Stack>
            {user != null && (
              <ListItemButton
                component={RouterLink}
                to={`/users/${user.email.toLowerCase()}`}
                sx={{mt: 1, mx: -2, gap: 1, minHeight: 44}}>
                <PersonIcon sx={{color: 'text.secondary'}} />
                <Box sx={{flex: 1}}>Open {user.first_name ?? displayUserName(user)}&apos;s profile</Box>
                <ChevronRightIcon sx={{color: 'text.disabled'}} />
              </ListItemButton>
            )}
          </AccessRow>
        );
      })}
    </AccessRowList>
  );
}

interface AccessPathLineProps extends MemberRemovalHandlers {
  userId: string;
  membership: OktaUserGroupMemberDetail;
  group: GroupDetail;
}

function AccessPathLine({
  userId,
  membership,
  group,
  onRemoveRole,
  onRemoveOwnDirect,
  onRemoveDirect,
}: AccessPathLineProps) {
  const currentUser = useCurrentUser();
  const [confirming, setConfirming] = React.useState(false);
  const removeButton = React.useRef<HTMLButtonElement>(null);
  const roleGroup = membership.active_role_group_mapping?.active_role_group;
  const removals = membershipRemovals(currentUser, membership, group);

  const ends =
    membership.ended_at == null
      ? 'Never ends'
      : `${capitalize(endingPhrase(membership.ended_at))} · ${dayjs(membership.ended_at).format('MMM D, YYYY')}`;

  let remove: React.ReactNode = null;
  if (removals.direct) {
    remove = (
      <Button
        ref={removeButton}
        size="small"
        color="error"
        variant="contained"
        disableElevation
        onClick={() => setConfirming(true)}>
        Remove
      </Button>
    );
  } else if (removals.ownDirect) {
    remove = (
      <Button size="small" color="error" variant="contained" disableElevation onClick={() => onRemoveOwnDirect(userId)}>
        Remove
      </Button>
    );
  } else if (removals.role && roleGroup != null) {
    remove = (
      <Button
        size="small"
        variant="outlined"
        // `active_role_group` is the slim ref; the handler only reads its id and name.
        onClick={() => onRemoveRole(roleGroup as unknown as RoleGroupDetail)}>
        Remove role…
      </Button>
    );
  }

  return (
    <Box>
      <Stack direction="row" sx={{gap: 1, alignItems: 'center'}}>
        <Stack direction="row" sx={{gap: 1, alignItems: 'center', flexWrap: 'wrap', flex: 1, minWidth: 0}}>
          <AccessMethodChip roleGroupMapping={membership.active_role_group_mapping} />
          <Typography variant="caption" sx={{color: 'text.secondary'}} title={membership.ended_at ?? undefined}>
            {ends}
          </Typography>
        </Stack>
        {!confirming && remove}
      </Stack>
      {confirming && (
        <Paper variant="outlined" sx={{p: 1.5, mt: 1}}>
          <InlineConfirm
            message={removeDirectAccessMessage(membership, group)}
            onConfirm={() => onRemoveDirect(userId)}
            onCancel={() => {
              // Remove comes back in place of the question; focus it so the keyboard doesn't land on the page.
              flushSync(() => setConfirming(false));
              removeButton.current?.focus();
            }}
          />
        </Paper>
      )}
    </Box>
  );
}

interface MemberSectionProps {
  title: string;
  count: number;
  description: string;
  actions: React.ReactNode;
  search?: React.ReactNode;
  children: React.ReactNode;
  footer?: React.ReactNode;
}

// A group page's owners or members on a narrow screen: a heading with its actions above the rows.
export function MemberSection({title, count, description, actions, search, children, footer}: MemberSectionProps) {
  return (
    <Paper component="section" aria-label={title}>
      <Stack sx={{gap: 1, px: 2, pt: 2, pb: 1}}>
        <Typography variant="h6" component="h2" sx={{color: 'text.accent'}}>
          {title} · {count}
        </Typography>
        <Typography variant="body2" sx={{color: 'text.secondary'}}>
          {description}
        </Typography>
        <Stack direction="row" useFlexGap sx={{gap: 1, flexWrap: 'wrap', '&:empty': {display: 'none'}}}>
          {actions}
        </Stack>
        {search}
      </Stack>
      {children}
      {footer}
    </Paper>
  );
}
