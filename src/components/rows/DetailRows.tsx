import * as React from 'react';
import {Link as RouterLink, useNavigate} from 'react-router-dom';

import Box from '@mui/material/Box';
import ListItemButton from '@mui/material/ListItemButton';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';

import {useGroupById} from '../../api/apiComponents';
import {requestErrorMessage} from '../../helpers';
import MarkdownDescription from '../MarkdownDescription';
import {TagChip} from './RowChips';

interface RowSectionProps {
  title: React.ReactNode;
  count?: number;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  search?: React.ReactNode;
  children: React.ReactNode;
  footer?: React.ReactNode;
  // Names the section for assistive technology when the title is not plain text.
  'aria-label'?: string;
}

// A titled block of rows on a narrow detail page, with the section's actions above the rows.
export function RowSection({
  title,
  count,
  description,
  actions,
  search,
  children,
  footer,
  'aria-label': ariaLabel,
}: RowSectionProps) {
  return (
    <Paper component="section" aria-label={ariaLabel ?? (typeof title === 'string' ? title : undefined)}>
      <Stack sx={{gap: 1, px: 2, pt: 2, pb: 1}}>
        <Typography variant="h6" component="h2" sx={{color: 'text.accent', overflowWrap: 'anywhere'}}>
          {title}
          {count != null && <> · {count}</>}
        </Typography>
        {description != null && (
          <Typography variant="body2" component="div" sx={{color: 'text.secondary'}}>
            {description}
          </Typography>
        )}
        {actions != null && (
          <Stack direction="row" useFlexGap sx={{gap: 1, flexWrap: 'wrap', '&:empty': {display: 'none'}}}>
            {actions}
          </Stack>
        )}
        {search}
      </Stack>
      {children}
      {footer}
    </Paper>
  );
}

// The last line of an expanded row: a link to the page of whatever the row is about.
export function OpenPageLink({to, icon, children}: {to: string; icon: React.ReactNode; children: React.ReactNode}) {
  return (
    <ListItemButton component={RouterLink} to={to} sx={{mt: 1, mx: -2, gap: 1, minHeight: 44}}>
      <Box sx={{color: 'text.secondary', display: 'flex'}}>{icon}</Box>
      <Box sx={{flex: 1, minWidth: 0, overflowWrap: 'anywhere'}}>{children}</Box>
      <ChevronRightIcon sx={{color: 'text.disabled'}} />
    </ListItemButton>
  );
}

// A group's or role's description inside an expanded row, in full rather than clamped to a line.
export function RowDescription({description}: {description: string | null | undefined}) {
  if (!description) return null;
  return (
    <MarkdownDescription
      inline
      description={description}
      sx={{display: 'block', typography: 'body2', color: 'text.secondary', my: 0.5}}
    />
  );
}

// How long a group fetched for an expanded row stays fresh. Rows that share a group or role, and a
// row opened again, reuse the one fetch rather than repeating it each time a row opens.
const EXPANDED_ROW_STALE_TIME = 5 * 60 * 1000;

// A line in an expanded row standing in for a detail that is still loading or failed to load.
function DetailStatus({children}: {children: React.ReactNode}) {
  return (
    <Typography variant="body2" sx={{color: 'text.secondary', my: 0.5}}>
      {children}
    </Typography>
  );
}

/**
 * A group's tags inside an expanded row, fetched when the row first opens: the lists that lead
 * here carry the group without them.
 *
 * @param props.groupId - the group whose tags to show
 * @returns a chip per tag, opening the tag's page; a line while they load or saying why they
 *   failed to; nothing when the group has no tags
 */
export function GroupTagChips({groupId}: {groupId: string}) {
  const navigate = useNavigate();
  const {data, error, isPending} = useGroupById({pathParams: {groupId}}, {staleTime: EXPANDED_ROW_STALE_TIME});
  if (error != null) return <DetailStatus>Couldn&apos;t load tags: {requestErrorMessage(error)}</DetailStatus>;
  if (isPending) return <DetailStatus>Loading tags…</DetailStatus>;
  const tags = data.active_group_tags ?? [];
  if (tags.length === 0) return null;
  return (
    <Stack direction="row" useFlexGap sx={{gap: 0.5, flexWrap: 'wrap', my: 0.5}}>
      {tags.map((tagMap) => (
        <TagChip
          key={tagMap.active_tag!.id + (tagMap.active_app_tag_mapping ? 'app' : '')}
          name={tagMap.active_tag!.name}
          fromApp={tagMap.active_app_tag_mapping != null}
          enabled={tagMap.active_tag!.enabled}
          onClick={() => void navigate(`/tags/${tagMap.active_tag!.name}`)}
        />
      ))}
    </Stack>
  );
}

/**
 * A role's description inside an expanded row, fetched when the row first opens: a membership
 * names its role without one.
 *
 * @param props.roleId - the role whose description to show
 * @returns the description in full; a line while it loads or saying why it failed to; nothing
 *   when the role has none
 */
export function RoleDescription({roleId}: {roleId: string}) {
  const {data, error, isPending} = useGroupById({pathParams: {groupId: roleId}}, {staleTime: EXPANDED_ROW_STALE_TIME});
  if (error != null) {
    return <DetailStatus>Couldn&apos;t load the role&apos;s description: {requestErrorMessage(error)}</DetailStatus>;
  }
  if (isPending) return <DetailStatus>Loading the role&apos;s description…</DetailStatus>;
  return <RowDescription description={data.description} />;
}
