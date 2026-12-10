import {Link as RouterLink} from 'react-router-dom';
import Link from '@mui/material/Link';
import Tooltip from '@mui/material/Tooltip';
import ServicePrincipalIcon from '@mui/icons-material/SmartToy';

import {OktaUserSummary, ServicePrincipalSummary} from '../api/apiSchemas';
import {displayUserName} from '../helpers';

interface PrincipalLinkProps {
  user?: OktaUserSummary | null;
  servicePrincipal?: ServicePrincipalSummary | null;
  // Show a user by email rather than by name.
  showEmail?: boolean;
  fontWeight?: number;
}

/** Display name for a request's requester or resolver, which is a user or a service principal. */
export function principalName(
  user: OktaUserSummary | null | undefined,
  servicePrincipal: ServicePrincipalSummary | null | undefined,
): string {
  return servicePrincipal != null ? servicePrincipal.display_name : displayUserName(user);
}

/** Links a request's requester or resolver to its page: a user, or a service principal marked as a service. */
export default function PrincipalLink(props: PrincipalLinkProps) {
  const sx = {color: 'inherit', fontWeight: props.fontWeight};
  if (props.servicePrincipal != null) {
    return (
      <Tooltip title="Service principal">
        <Link
          to={`/service-principals/${props.servicePrincipal.id}`}
          sx={{...sx, textDecoration: 'none', display: 'inline-flex', alignItems: 'baseline', gap: 0.5}}
          component={RouterLink}>
          <ServicePrincipalIcon fontSize="inherit" aria-label="service principal" sx={{alignSelf: 'center'}} />
          {props.servicePrincipal.display_name}
        </Link>
      </Tooltip>
    );
  }
  const user = props.user;
  const label = props.showEmail ? (user?.email.toLowerCase() ?? '') : displayUserName(user);
  if (user?.deleted_at != null) {
    return (
      <Link to={`/users/${user.id}`} sx={{...sx, textDecoration: 'line-through'}} component={RouterLink}>
        {label}
      </Link>
    );
  }
  return (
    <Link to={`/users/${user?.email.toLowerCase() ?? ''}`} sx={{...sx, textDecoration: 'none'}} component={RouterLink}>
      {label}
    </Link>
  );
}
