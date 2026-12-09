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
      sx={{width: {xs: '100%', sm: TABLE_SEARCH_WIDTH}}}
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
}

export default function TableTopBar({title, link, children}: TableTopBarProps) {
  const navigate = useNavigate();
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
          <IconButton size="small" onClick={() => void navigate(link)}>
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
