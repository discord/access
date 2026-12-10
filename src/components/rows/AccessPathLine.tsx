import * as React from 'react';
import {flushSync} from 'react-dom';

import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';

import {GroupDetail, OktaUserGroupMemberDetail, RoleGroupDetail} from '../../api/apiSchemas';
import {useCurrentUser} from '../../authentication';
import AccessMethodChip from '../AccessMethodChip';
import {endingDetail} from '../Ending';
import {membershipRemovals, removeDirectAccessMessage} from '../MembershipChip';
import {RoleDescription} from './DetailRows';
import {InlineConfirm} from './InlineConfirm';

export interface MemberRemovalHandlers {
  onRemoveRole: (roleGroup: RoleGroupDetail) => void;
  onRemoveOwnDirect: (userId: string) => void;
  // Resolves once the removal saves, or rejects with why it failed.
  onRemoveDirect: (userId: string) => Promise<unknown>;
}

interface AccessPathLineProps extends MemberRemovalHandlers {
  userId: string;
  membership: OktaUserGroupMemberDetail;
  group: GroupDetail;
}

// One way someone holds access to a group, inside an expanded row: Direct or the granting role, when it
// ends, the role's description, and the remove button the desktop chip would offer.
export function AccessPathLine({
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
        <Box sx={{flex: 1, minWidth: 0}}>
          <Stack direction="row" sx={{gap: 1, alignItems: 'center', flexWrap: 'wrap'}}>
            <AccessMethodChip roleGroupMapping={membership.active_role_group_mapping} />
            <Typography variant="caption" sx={{color: 'text.secondary'}} title={membership.ended_at ?? undefined}>
              {endingDetail(membership.ended_at)}
            </Typography>
          </Stack>
          {roleGroup != null && <RoleDescription roleId={roleGroup.id} />}
        </Box>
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
