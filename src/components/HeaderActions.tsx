import * as React from 'react';
import {Link as RouterLink} from 'react-router-dom';

import Button from '@mui/material/Button';
import IconButton from '@mui/material/IconButton';
import Stack from '@mui/material/Stack';
import Tooltip from '@mui/material/Tooltip';
import useMediaQuery from '@mui/material/useMediaQuery';
import {SxProps, Theme, useTheme} from '@mui/material/styles';

import ActionTooltip from './ActionTooltip';
import {sxEntries} from '../helpers';

const OVER_THE_ICON = {modifiers: [{name: 'offset', options: {offset: [0, -10]}}]};

// Below `md` a detail page's header actions are labelled buttons rather than bare icons.
export function useLabelledHeaderActions() {
  return useMediaQuery(useTheme().breakpoints.down('md'), {noSsr: true});
}

interface HeaderActionProps {
  label: string;
  icon: React.ReactNode;
  // The icon button's accessible name on wide screens, where the label is only a tooltip.
  'aria-label': string;
  onClick?: () => void;
  // A page inside the app.
  to?: string;
  // A page outside the app, opened in a new tab.
  href?: string;
  // Whether pressing it opens a dialog, whose tooltip has to close on the press.
  opensDialog?: boolean;
  // Extra styles for the icon button on wide screens.
  iconSx?: SxProps<Theme>;
}

// One of the actions under an app, group, role, tag or user page's header: an icon with a tooltip on wide
// screens, and an icon over its label on narrow ones.
export function HeaderAction({
  label,
  icon,
  'aria-label': ariaLabel,
  onClick,
  to,
  href,
  opensDialog,
  iconSx,
}: HeaderActionProps) {
  const labelled = useLabelledHeaderActions();
  // Spread onto both button kinds, which take the same link and click props.
  const target: Record<string, unknown> =
    to != null
      ? {component: RouterLink, to}
      : href != null
        ? {href, target: '_blank', rel: 'noopener noreferrer'}
        : {onClick};

  if (labelled) {
    return (
      <Button
        {...target}
        color="inherit"
        sx={{
          flex: '1 1 0',
          minWidth: 0,
          minHeight: 56,
          flexDirection: 'column',
          gap: 0.25,
          px: 0.5,
          color: 'text.secondary',
          textTransform: 'none',
          typography: 'caption',
          lineHeight: 1.2,
          textAlign: 'center',
        }}>
        {icon}
        {label}
      </Button>
    );
  }

  const button = (
    <IconButton aria-label={ariaLabel} {...target} sx={iconSx}>
      {icon}
    </IconButton>
  );
  if (opensDialog) {
    return <ActionTooltip title={label}>{button}</ActionTooltip>;
  }
  return (
    <Tooltip title={label} placement="top" slotProps={{popper: OVER_THE_ICON}}>
      {button}
    </Tooltip>
  );
}

// The row the header actions sit in. Narrow screens give each action an equal share of the width.
export function HeaderActionBar({children, sx}: {children: React.ReactNode; sx?: SxProps<Theme>}) {
  const labelled = useLabelledHeaderActions();
  return (
    <Stack
      direction="row"
      role={labelled ? 'toolbar' : undefined}
      aria-label={labelled ? 'Actions' : undefined}
      sx={[labelled ? {mx: -2, mb: -2, '&:empty': {display: 'none'}} : {justifyContent: 'center'}, ...sxEntries(sx)]}>
      {children}
    </Stack>
  );
}
