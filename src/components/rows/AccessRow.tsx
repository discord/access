import * as React from 'react';
import {Link as RouterLink} from 'react-router-dom';

import Box from '@mui/material/Box';
import Collapse from '@mui/material/Collapse';
import List, {ListProps} from '@mui/material/List';
import ListItem from '@mui/material/ListItem';
import ListItemButton from '@mui/material/ListItemButton';
import ListItemText from '@mui/material/ListItemText';
import Stack from '@mui/material/Stack';
import {Theme} from '@mui/material/styles';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';

import {sxEntries} from '../../helpers';

// Keys of `palette.highlight`, the same tints the desktop tables use.
export type RowTint = 'success' | 'warning' | 'danger' | 'info';

export interface AccessRowProps {
  primary: React.ReactNode;
  // Shown after the primary text: a Member/Owner badge or a type badge.
  badge?: React.ReactNode;
  secondary?: React.ReactNode;
  tint?: RowTint | null;
  // Rows with a page of their own link to it. Rows without one expand to show `children`.
  to?: string;
  // For a row that opens something other than a page, such as a dialog.
  onClick?: () => void;
  selected?: boolean;
  children?: React.ReactNode;
  // A control at the end of the row that does something other than open or expand it.
  action?: React.ReactNode;
}

export function AccessRow({primary, badge, secondary, tint, to, onClick, selected, children, action}: AccessRowProps) {
  const [expanded, setExpanded] = React.useState(false);
  const bodyId = React.useId();
  const expandable = to == null && onClick == null && children != null;

  const text = (
    <ListItemText
      sx={{my: 0, minWidth: 0}}
      primary={
        <Stack direction="row" sx={{gap: 1, alignItems: 'center', minWidth: 0}}>
          <Box component="span" sx={{minWidth: 0, overflowWrap: 'anywhere'}}>
            {primary}
          </Box>
          {badge}
        </Stack>
      }
      secondary={
        secondary == null ? undefined : (
          <Stack
            direction="row"
            useFlexGap
            sx={{gap: 0.5, alignItems: 'center', flexWrap: 'wrap', mt: 0.5, overflowWrap: 'anywhere'}}>
            {secondary}
          </Stack>
        )
      }
      slotProps={{primary: {component: 'div'}, secondary: {component: 'div'}}}
    />
  );

  const rowSx = {minHeight: 56, py: 1, flex: 1, minWidth: 0, gap: 1};

  return (
    <ListItem
      disablePadding
      divider
      sx={{
        display: 'block',
        bgcolor: tint ? (theme: Theme) => theme.palette.highlight[tint].main : undefined,
      }}>
      <Stack direction="row" sx={{alignItems: 'center'}}>
        {to != null || onClick != null ? (
          <ListItemButton {...(to != null ? {component: RouterLink, to} : {onClick})} selected={selected} sx={rowSx}>
            {text}
            <ChevronRightIcon sx={{color: 'text.disabled', flexShrink: 0}} />
          </ListItemButton>
        ) : expandable ? (
          <ListItemButton
            onClick={() => setExpanded((open) => !open)}
            aria-expanded={expanded}
            aria-controls={bodyId}
            sx={rowSx}>
            {text}
            <ExpandMoreIcon
              sx={{
                color: 'text.secondary',
                flexShrink: 0,
                transform: expanded ? 'rotate(180deg)' : 'none',
                transition: (theme) => theme.transitions.create('transform'),
              }}
            />
          </ListItemButton>
        ) : (
          <Stack direction="row" sx={{...rowSx, px: 2, alignItems: 'center'}}>
            {text}
          </Stack>
        )}
        {action != null && (
          <Box
            sx={{pr: 1, flexShrink: 0, '& .MuiButton-root': {minWidth: 0}, '& .MuiButton-endIcon': {display: 'none'}}}>
            {action}
          </Box>
        )}
      </Stack>
      {expandable && (
        <Collapse in={expanded} id={bodyId} unmountOnExit>
          <Box sx={{px: 2, pb: 2}}>{children}</Box>
        </Collapse>
      )}
    </ListItem>
  );
}

export function AccessRowList({sx, ...props}: ListProps) {
  return <List disablePadding sx={[{'& > li:last-of-type': {borderBottom: 0}}, ...sxEntries(sx)]} {...props} />;
}
