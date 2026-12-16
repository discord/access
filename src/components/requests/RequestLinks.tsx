import React from 'react';
import {Link as RouterLink} from 'react-router-dom';

import Link from '@mui/material/Link';
import {SxProps, Theme} from '@mui/material/styles';

import {sxEntries} from '../../helpers';

interface InlineLinkProps {
  to: string;
  strikethrough?: boolean;
  sx?: SxProps<Theme>;
  children: React.ReactNode;
}

// A link that reads as the text around it, struck through when it points at
// something deleted.
export function InlineLink({to, strikethrough = false, sx, children}: InlineLinkProps) {
  return (
    <Link
      to={to}
      sx={[{textDecoration: strikethrough ? 'line-through' : 'none', color: 'inherit'}, ...sxEntries(sx)]}
      component={RouterLink}>
      {children}
    </Link>
  );
}

interface Deletable {
  id: string;
  deleted_at?: string | null;
}

interface UserLinkProps {
  user?: (Deletable & {email: string}) | null;
  sx?: SxProps<Theme>;
  children: React.ReactNode;
}

// A deleted user no longer resolves by email, so it is linked by id.
export function UserLink({user, sx, children}: UserLinkProps) {
  const deleted = user?.deleted_at != null;
  return (
    <InlineLink to={`/users/${(deleted ? user?.id : user?.email.toLowerCase()) ?? ''}`} strikethrough={deleted} sx={sx}>
      {children}
    </InlineLink>
  );
}

interface GroupLinkProps {
  group?: (Deletable & {name: string}) | null;
  sx?: SxProps<Theme>;
  children: React.ReactNode;
}

// A deleted group no longer resolves by name, so it is linked by id.
export function GroupLink({group, sx, children}: GroupLinkProps) {
  const deleted = group?.deleted_at != null;
  return (
    <InlineLink to={`/groups/${(deleted ? group?.id : group?.name) ?? ''}`} strikethrough={deleted} sx={sx}>
      {children}
    </InlineLink>
  );
}
