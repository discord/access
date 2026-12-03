import {Link as RouterLink} from 'react-router-dom';
import Box from '@mui/material/Box';
import Link from '@mui/material/Link';

import {DeletionRequestDetail} from '../../api/apiSchemas';

/** The name of what a deletion request targets: its group or its app. */
export function targetName(deletionRequest: DeletionRequestDetail): string {
  return deletionRequest.group?.name ?? deletionRequest.app?.name ?? '';
}

/** What kind of thing a deletion request targets, for labels like "the role". */
export function targetKind(deletionRequest: DeletionRequestDetail): string {
  switch (deletionRequest.group?.type) {
    case undefined:
      return 'app';
    case 'role_group':
      return 'role';
    case 'app_group':
      return 'app group';
    default:
      return 'group';
  }
}

/** Whether a deletion request's target has been deleted, by this request or otherwise. */
export function targetDeleted(deletionRequest: DeletionRequestDetail): boolean {
  return (deletionRequest.group?.deleted_at ?? deletionRequest.app?.deleted_at ?? null) != null;
}

interface TargetLinkProps {
  deletionRequest: DeletionRequestDetail;
  fontWeight?: number;
}

/**
 * Links a deletion request's target to its page, struck through once deleted. A deleted group
 * still has a page by id; a deleted app has none, so it isn't linked.
 */
export default function TargetLink({deletionRequest, fontWeight}: TargetLinkProps) {
  const name = targetName(deletionRequest);
  const deleted = targetDeleted(deletionRequest);
  const sx = {color: 'inherit', fontWeight, textDecoration: deleted ? 'line-through' : 'none'};
  const group = deletionRequest.group;
  if (group != null) {
    const base = group.type == 'role_group' ? '/roles' : '/groups';
    return (
      <Link to={`${base}/${deleted ? group.id : group.name}`} sx={sx} component={RouterLink}>
        {name}
      </Link>
    );
  }
  if (deleted) {
    return (
      <Box component="span" sx={sx}>
        {name}
      </Box>
    );
  }
  return (
    <Link to={`/apps/${name}`} sx={sx} component={RouterLink}>
      {name}
    </Link>
  );
}
