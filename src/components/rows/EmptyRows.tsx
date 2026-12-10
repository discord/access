import * as React from 'react';

import Alert from '@mui/material/Alert';
import Typography from '@mui/material/Typography';

import {ProblemDetail} from '../../api/apiSchemas';
import {requestErrorMessage} from '../../helpers';

// What a section shows when it has no rows.
export function EmptyRows({children = 'None'}: {children?: React.ReactNode}) {
  return (
    <Typography variant="body2" sx={{color: 'text.secondary', px: 2, py: 1.5}}>
      {children}
    </Typography>
  );
}

interface RowsFallbackProps {
  // The list query's page, until it first arrives.
  data: {items?: unknown[] | null} | undefined;
  // The list query's error, if fetching its page failed.
  error: {payload: string | ProblemDetail} | null;
}

/**
 * What a paged list of rows shows besides them: why its page failed to load, or that it has
 * no rows. Shows nothing while the page loads, so a list never reads as empty before it is.
 *
 * @param props.data - the list query's `data`
 * @param props.error - the list query's `error`
 * @returns the error, `None`, or nothing
 */
export function RowsFallback({data, error}: RowsFallbackProps) {
  if (error != null) {
    return (
      <Alert severity="error" sx={{mx: 2, my: 1}}>
        {requestErrorMessage(error)}
      </Alert>
    );
  }
  return data != null && (data.items ?? []).length === 0 ? <EmptyRows /> : null;
}
