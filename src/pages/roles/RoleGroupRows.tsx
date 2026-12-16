import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import GroupIcon from '@mui/icons-material/People';

import {GroupDetail, RoleGroupDetail, RoleGroupMapDetail} from '../../api/apiSchemas';
import {displayGroupType} from '../../helpers';
import {endingDetail, endingPhrase, latestMembership} from '../../components/Ending';
import {AccessRow, AccessRowList} from '../../components/rows/AccessRow';
import {GroupTagChips, OpenPageLink, RowDescription} from '../../components/rows/DetailRows';
import {EmptyRows} from '../../components/rows/EmptyRows';
import {AccessPathChip, RowBadge} from '../../components/rows/RowChips';

interface RoleGroupRowsProps {
  role: RoleGroupDetail;
  owner: boolean;
  // One entry per group, already sorted, holding each of the role's mappings to it.
  groups: Array<[string, RoleGroupMapDetail[]]>;
  canRemove: (group: GroupDetail | undefined) => boolean;
  // Asks, with the desktop's wording, before removing the role from the group.
  onRemove: (group: GroupDetail) => void;
}

// The groups a role grants ownership or membership of, as rows that expand to show the group and the role's path.
export function RoleGroupRows({role, owner, groups, canRemove, onRemove}: RoleGroupRowsProps) {
  if (groups.length === 0) {
    return <EmptyRows />;
  }
  return (
    <AccessRowList aria-label={owner ? 'groups owned by role membership' : 'groups with members granted by role'}>
      {groups.map(([groupId, mappings]) => {
        const group = mappings[0].active_group as GroupDetail | undefined;
        const latest = latestMembership(mappings);
        const type = group?.type != 'okta_group' ? displayGroupType(group) : null;
        return (
          <AccessRow
            key={groupId}
            primary={group?.name}
            badge={<RowBadge label={owner ? 'Owner' : 'Member'} />}
            secondary={
              <>
                {type != null && <span>{type} ·</span>}
                <span title={latest.ended_at ?? undefined}>{endingPhrase(latest.ended_at)}</span>
              </>
            }>
            <RowDescription description={group?.description} />
            <GroupTagChips groupId={groupId} />
            <Stack direction="row" sx={{gap: 1, alignItems: 'center', mt: 1}}>
              <Box sx={{flex: 1, minWidth: 0}}>
                <Stack direction="row" sx={{gap: 1, alignItems: 'center', flexWrap: 'wrap'}}>
                  <AccessPathChip roleName={role.name} />
                  <Typography variant="caption" sx={{color: 'text.secondary'}}>
                    {endingDetail(latest.ended_at)}
                  </Typography>
                </Stack>
                <RowDescription description={role.description} />
              </Box>
              {canRemove(group) && (
                <Button size="small" variant="outlined" onClick={() => onRemove(group ?? ({} as GroupDetail))}>
                  Remove…
                </Button>
              )}
            </Stack>
            {group != null && (
              <OpenPageLink to={`/groups/${group.name}`} icon={<GroupIcon />}>
                Open {group.name}
              </OpenPageLink>
            )}
          </AccessRow>
        );
      })}
    </AccessRowList>
  );
}
