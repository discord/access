import {useNavigate} from 'react-router-dom';

import Chip from '@mui/material/Chip';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import PersonIcon from '@mui/icons-material/Person';

import {GroupDetail, OktaUserGroupMemberDetail} from '../../api/apiSchemas';
import {displayUserName} from '../../helpers';
import {endingPhrase, latestMembership} from '../../components/Ending';
import {AccessPathLine, MemberRemovalHandlers} from '../../components/rows/AccessPathLine';
import {AccessRow, AccessRowList} from '../../components/rows/AccessRow';
import {OpenPageLink} from '../../components/rows/DetailRows';
import {EmptyRows} from '../../components/rows/EmptyRows';
import {AccessPathChip, RowBadge} from '../../components/rows/RowChips';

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

export function sortByRole(a: OktaUserGroupMemberDetail, b: OktaUserGroupMemberDetail): number {
  const aName = a.active_role_group_mapping?.active_role_group?.name ?? '';
  const bName = b.active_role_group_mapping?.active_role_group?.name ?? '';
  return aName.localeCompare(bName);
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
    return <EmptyRows>{emptyText}</EmptyRows>;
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
              <OpenPageLink to={`/users/${user.email.toLowerCase()}`} icon={<PersonIcon />}>
                Open {user.first_name ?? displayUserName(user)}&apos;s profile
              </OpenPageLink>
            )}
          </AccessRow>
        );
      })}
    </AccessRowList>
  );
}
