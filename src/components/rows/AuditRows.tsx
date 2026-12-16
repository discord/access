import * as React from 'react';
import {Link as RouterLink} from 'react-router-dom';

import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Link from '@mui/material/Link';
import MenuItem from '@mui/material/MenuItem';
import TextField from '@mui/material/TextField';

import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';

import {OktaUserSummary, UserSummaryForAudit} from '../../api/apiSchemas';
import {displayUserName} from '../../helpers';
import {RowTint} from './AccessRow';

dayjs.extend(RelativeTime);

// The audit tables' row colours: green while the access lasts, red once it has ended.
export function auditTint(endedAt: string | null | undefined): RowTint {
  return endedAt == null || dayjs().isBefore(dayjs(endedAt)) ? 'success' : 'danger';
}

export function hasEnded(endedAt: string | null | undefined): boolean {
  return endedAt != null && dayjs().isAfter(dayjs(endedAt));
}

// A row's second line: when the access started and when it ends or ended.
export function auditSpan(createdAt: string | null | undefined, endedAt: string | null | undefined): string {
  const started = createdAt == null ? 'unknown' : dayjs(createdAt).startOf('second').fromNow();
  const ends = endedAt == null ? 'no end' : dayjs(endedAt).startOf('second').fromNow();
  return `${started} → ${ends}`;
}

// A date in full with how long ago or ahead it is, for the expanded row: "Sep 18, 2026 (2 months ago)".
export function auditDate(date: string | null | undefined, never = 'Never'): string {
  if (date == null) return never;
  return `${dayjs(date).format('MMM D, YYYY')} (${dayjs(date).startOf('second').fromNow()})`;
}

// Who added or removed access, linked to their page and struck through once they are deleted.
export function AuditActor({actor}: {actor: OktaUserSummary | UserSummaryForAudit | null | undefined}) {
  if (actor == null) return <>—</>;
  const deleted = actor.deleted_at != null;
  return (
    <Link
      component={RouterLink}
      to={deleted ? `/users/${actor.id}` : `/users/${actor.email.toLowerCase()}`}
      sx={{color: 'inherit', textDecoration: deleted ? 'line-through' : 'none'}}>
      {displayUserName(actor)}
    </Link>
  );
}

// An expanded audit row's details: label and value pairs at normal weight.
export function AuditDetails({details}: {details: Array<[string, React.ReactNode]>}) {
  return (
    <Box
      component="dl"
      sx={{
        display: 'grid',
        gridTemplateColumns: 'minmax(88px, max-content) minmax(0, 1fr)',
        columnGap: 1.5,
        rowGap: 0.75,
        alignItems: 'baseline',
        m: 0,
        '& dt': {typography: 'caption', color: 'text.secondary'},
        '& dd': {typography: 'body2', m: 0, overflowWrap: 'anywhere', whiteSpace: 'pre-line'},
      }}>
      {details.map(([label, value]) => (
        <React.Fragment key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </React.Fragment>
      ))}
    </Box>
  );
}

// The plain sentence that opens an expanded audit row.
export function AuditSummary({children}: {children: React.ReactNode}) {
  return <Box sx={{typography: 'body2', my: 1}}>{children}</Box>;
}

export function ViewAccessRequest({id}: {id: string}) {
  return (
    <Button variant="outlined" size="small" component={RouterLink} to={`/requests/${id}`} sx={{mt: 1.5}}>
      View access request
    </Button>
  );
}

type OrderBy = 'moniker' | 'created_at' | 'ended_at';
type OrderDirection = 'asc' | 'desc';

const SORTS: Array<{value: string; label: (name: string) => string}> = [
  {value: 'created_at:desc', label: () => 'Newest first'},
  {value: 'created_at:asc', label: () => 'Oldest first'},
  {value: 'ended_at:asc', label: () => 'Ending first'},
  {value: 'ended_at:desc', label: () => 'Ending last'},
  {value: 'moniker:asc', label: (name) => `${name} A–Z`},
  {value: 'moniker:desc', label: (name) => `${name} Z–A`},
];

interface AuditSortProps {
  orderBy: OrderBy;
  orderDirection: OrderDirection;
  // What the A–Z sort orders by, such as "Email" or "Group name".
  nameLabel: string;
  onChange: (orderBy: OrderBy, orderDirection: OrderDirection) => void;
}

// The audit tables sort from their column headings; rows sort from this menu instead.
export function AuditSort({orderBy, orderDirection, nameLabel, onChange}: AuditSortProps) {
  return (
    <TextField
      select
      size="small"
      label="Sort"
      value={`${orderBy}:${orderDirection}`}
      onChange={(event) => {
        const [by, direction] = event.target.value.split(':');
        onChange(by as OrderBy, direction as OrderDirection);
      }}
      sx={{minWidth: 160, '& .MuiInputBase-root': {minHeight: 44}}}>
      {SORTS.map((sort) => (
        <MenuItem key={sort.value} value={sort.value}>
          {sort.label(nameLabel)}
        </MenuItem>
      ))}
    </TextField>
  );
}
