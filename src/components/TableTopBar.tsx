import {Launch} from '@mui/icons-material';
import {
  Autocomplete,
  AutocompleteProps,
  Box,
  Grid,
  IconButton,
  Stack,
  TextField,
  Typography,
  useMediaQuery,
} from '@mui/material';
import {CSSObject, useTheme} from '@mui/material/styles';

import * as React from 'react';
import {useNavigate} from 'react-router-dom';

export function renderUserOption(props: React.HTMLAttributes<HTMLLIElement>, option: string) {
  const [displayName, email] = option.split(';');
  return (
    <li {...props} key={option}>
      <Grid
        container
        sx={{
          alignItems: 'center',
        }}>
        <Grid>
          <Box>{displayName}</Box>
          <Typography
            variant="body2"
            sx={{
              color: 'text.secondary',
            }}>
            {email}
          </Typography>
        </Grid>
      </Grid>
    </li>
  );
}

// Width of the table search fields, also matched by the global search in the topbar.
export const TABLE_SEARCH_WIDTH = 320;

// Horizontal padding (in theme spacing units) of the top bar the search field sits in.
export const TABLE_TOP_BAR_PADDING_X = 2;

export function TableTopBarAutocomplete({
  defaultValue,
  filterOptions = (x) => x,
  ...restProps
}: Omit<AutocompleteProps<string, false, false, true>, 'renderInput'>) {
  // Focusing on load would raise the on-screen keyboard over the table.
  const touch = useMediaQuery('(pointer: coarse)', {noSsr: true});
  return (
    <Autocomplete
      key={defaultValue}
      defaultValue={defaultValue}
      size="small"
      sx={(theme) => ({
        width: {xs: '100%', sm: TABLE_SEARCH_WIDTH},
        [theme.breakpoints.down('md')]: {'& .MuiInputBase-root': {minHeight: 44}},
      })}
      freeSolo
      filterOptions={filterOptions}
      renderInput={(params) => <TextField {...params} label="Search" autoFocus={!touch} />}
      {...restProps}
    />
  );
}

interface TableTopBarProps {
  title: string;
  link?: string;
  children?: React.ReactNode;
  // The list's search field. Wide screens show it after the other controls; narrower ones pin it
  // full width under the app bar while the list scrolls, as long as no ancestor below `<main>` clips overflow.
  search?: React.ReactNode;
}

// Where content stops sliding under the fixed app bar: the toolbar's `minHeight` as `top`, under
// the same media queries, nested ones included (phones in landscape have a shorter app bar).
function belowAppBar(toolbar: Record<string, unknown>): CSSObject {
  return Object.fromEntries(
    Object.entries(toolbar).flatMap(([key, value]): Array<[string, unknown]> => {
      if (key === 'minHeight') return [['top', value]];
      if (key.startsWith('@media') && value != null && typeof value === 'object') {
        return [[key, belowAppBar(value as Record<string, unknown>)]];
      }
      return [];
    }),
  );
}

export default function TableTopBar({title, link, children, search}: TableTopBarProps) {
  const navigate = useNavigate();
  const pinSearch = useMediaQuery(useTheme().breakpoints.down('md'), {noSsr: true});
  return (
    <>
      <TopBar
        title={title}
        link={link}
        onLink={() => {
          if (link != null) void navigate(link);
        }}>
        {children}
        {!pinSearch && search}
      </TopBar>
      {pinSearch && search != null && (
        <Box
          sx={(theme) => ({
            position: 'sticky',
            ...belowAppBar(theme.mixins.toolbar),
            // Above anything positioned in the list it scrolls over, below the app bar.
            zIndex: theme.zIndex.appBar - 1,
            bgcolor: 'background.paper',
            backgroundImage: 'inherit',
            px: TABLE_TOP_BAR_PADDING_X,
            py: 1,
            '& .MuiAutocomplete-root': {width: '100%'},
          })}>
          {search}
        </Box>
      )}
    </>
  );
}

interface TopBarProps {
  title: string;
  link?: string;
  onLink: () => void;
  children?: React.ReactNode;
}

function TopBar({title, link, onLink, children}: TopBarProps) {
  return (
    <Stack
      direction="row"
      sx={{
        paddingTop: 2,
        paddingBottom: 1,
        paddingX: TABLE_TOP_BAR_PADDING_X,
        gap: 4,
        justifyContent: 'space-between',
        flexWrap: 'wrap',
        alignItems: 'flex-end',
      }}>
      <Stack
        direction="row"
        sx={{
          gap: 1,
          alignItems: 'center',
        }}>
        <Typography
          component="h5"
          variant="h5"
          sx={{
            color: 'text.accent',
          }}>
          {title}
        </Typography>
        {link != null && (
          <IconButton size="small" onClick={onLink}>
            <Launch />
          </IconButton>
        )}
      </Stack>
      <Stack
        direction="row"
        sx={{
          flexWrap: 'wrap',
          gap: 1,
          alignItems: 'center',
          width: {xs: '100%', sm: 'auto'},
        }}>
        {children}
      </Stack>
    </Stack>
  );
}
