import React from 'react';

import Paper from '@mui/material/Paper';
import {SxProps, Theme} from '@mui/material/styles';
import Typography from '@mui/material/Typography';

import {OktaUserSummary} from '../../api/apiSchemas';
import {InlineLink} from './RequestLinks';

export function RequestReason({reason, sx}: {reason?: string | null; sx?: SxProps<Theme>}) {
  return (
    <Typography variant="body2" sx={sx}>
      <b>Reason:</b> {reason ? reason : 'No reason given'}
    </Typography>
  );
}

interface RequestResolutionProps {
  // Null when Access resolved the request itself.
  resolver?: OktaUserSummary | null;
  // What the resolver did, following their name.
  outcome: React.ReactNode;
  reason?: string | null;
  reasonSx?: SxProps<Theme>;
  children?: React.ReactNode;
}

export default function RequestResolution({resolver, outcome, reason, reasonSx, children}: RequestResolutionProps) {
  return (
    <Paper sx={{p: 2, my: 2}}>
      <Typography variant="body1">
        {resolver == null ? (
          <b>Access</b>
        ) : (
          <InlineLink to={`/users/${resolver.email.toLowerCase()}`}>
            <b>{resolver.email.toLowerCase()}</b>
          </InlineLink>
        )}
        {outcome}
      </Typography>
      <RequestReason reason={reason} sx={reasonSx} />
      {children}
    </Paper>
  );
}
