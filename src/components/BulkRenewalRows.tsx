import * as React from 'react';
import {useWatch} from 'react-hook-form';
import dayjs, {Dayjs} from 'dayjs';

import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import CircularProgress from '@mui/material/CircularProgress';
import Collapse from '@mui/material/Collapse';
import DialogActions from '@mui/material/DialogActions';
import DialogContent from '@mui/material/DialogContent';
import DialogTitle from '@mui/material/DialogTitle';
import IconButton from '@mui/material/IconButton';
import List from '@mui/material/List';
import ListItem from '@mui/material/ListItem';
import ListItemButton from '@mui/material/ListItemButton';
import ListItemText from '@mui/material/ListItemText';
import Stack from '@mui/material/Stack';
import ToggleButton from '@mui/material/ToggleButton';
import ToggleButtonGroup from '@mui/material/ToggleButtonGroup';
import Typography from '@mui/material/Typography';
import {Theme} from '@mui/material/styles';
import CloseIcon from '@mui/icons-material/Close';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';

import {RowTint} from './rows/AccessRow';

export type Renew = 'yes' | 'no' | '';

// The grid's row classes, `Selected-` aside, as row tints.
export function renewalStatusTint(status: string): RowTint | null {
  switch (status.replace(/^Selected-/, '')) {
    case 'Expired':
      return 'danger';
    case 'Should-Expire':
      return 'info';
    case 'Soon':
      return 'warning';
    default:
      return null;
  }
}

/**
 * Names one renewal row for its Yes and No: whose access, which side, and which group, so that the
 * rows of one person or role in several groups, or on both sides of one, read apart.
 *
 * @param holder - the user's or role's name
 * @param memberOrOwner - the row's side, `Member` or `Owner`
 * @param groupName - the group the access is to
 * @returns a name such as "Dana Reyes's membership of Zendesk-Admin"
 */
export function renewalRowName(holder: string, memberOrOwner: string, groupName: string | undefined): string {
  return `${holder}'s ${memberOrOwner === 'Owner' ? 'ownership' : 'membership'} of ${groupName ?? 'the group'}`;
}

export interface BulkRenewalRowItem {
  id: number;
  primary: React.ReactNode;
  badge?: React.ReactNode;
  lines: React.ReactNode[];
  tint: RowTint | null;
  // Names the row in its Yes and No labels; see `renewalRowName`.
  name: string;
  // The row whose Review button opened the dialog.
  selected?: boolean;
  disabled?: boolean;
}

interface RenewToggleProps {
  value: Renew;
  onChange: (value: string | null) => void;
  name: string;
  disabled?: boolean;
}

// Yes or No for one row, each 44px square. Pressing the chosen answer again clears it, as in the grid.
export function RenewToggle({value, onChange, name, disabled}: RenewToggleProps) {
  return (
    <ToggleButtonGroup
      value={value}
      exclusive
      onChange={(_event, newValue: string | null) => onChange(newValue)}
      aria-label={`Renew ${name}?`}
      disabled={disabled}
      sx={{
        flexShrink: 0,
        bgcolor: 'background.paper',
        '& .MuiToggleButton-root': {minWidth: 52, minHeight: 44, px: 1},
        '& .MuiToggleButton-root.Mui-selected[value="yes"]': {
          bgcolor: 'success.main',
          color: 'success.contrastText',
          '&:hover': {bgcolor: 'success.dark'},
        },
        '& .MuiToggleButton-root.Mui-selected[value="no"]': {
          bgcolor: 'error.main',
          color: 'error.contrastText',
          '&:hover': {bgcolor: 'error.dark'},
        },
      }}>
      <ToggleButton value="yes" aria-label="yes">
        Yes
      </ToggleButton>
      <ToggleButton value="no" aria-label="no">
        No
      </ToggleButton>
    </ToggleButtonGroup>
  );
}

interface BulkRenewalRowsProps {
  items: BulkRenewalRowItem[];
  value: (id: number) => Renew;
  onChange: (id: number, value: string | null) => void;
}

// The rows of a bulk renewal on a narrow screen: tinted like the grid, each with its own Yes and No.
export function BulkRenewalRows({items, value, onChange}: BulkRenewalRowsProps) {
  const selectedRef = React.useRef<HTMLLIElement>(null);
  React.useEffect(() => {
    selectedRef.current?.scrollIntoView({block: 'center'});
  }, []);
  return (
    <List disablePadding aria-label="access to review" sx={{mx: -2, '& > li:last-of-type': {borderBottom: 0}}}>
      {items.map((item) => (
        <ListItem
          key={item.id}
          ref={item.selected ? selectedRef : undefined}
          divider
          sx={{
            gap: 1,
            py: 1,
            minHeight: 64,
            bgcolor: item.tint ? (theme: Theme) => theme.palette.highlight[item.tint!].main : undefined,
            ...(item.selected && {boxShadow: (theme: Theme) => `inset 4px 0 0 ${theme.palette.primary.main}`}),
          }}>
          <ListItemText
            sx={{my: 0, minWidth: 0}}
            primary={
              <Stack direction="row" sx={{gap: 1, alignItems: 'center', minWidth: 0}}>
                <Box component="span" sx={{minWidth: 0, overflowWrap: 'anywhere'}}>
                  {item.primary}
                </Box>
                {item.badge}
              </Stack>
            }
            secondary={item.lines.map((line, index) => (
              <Box key={index} component="span" sx={{display: 'block', overflowWrap: 'anywhere'}}>
                {line}
              </Box>
            ))}
            slotProps={{primary: {component: 'div'}, secondary: {component: 'div'}}}
          />
          <RenewToggle
            value={value(item.id)}
            onChange={(newValue) => onChange(item.id, newValue)}
            name={item.name}
            disabled={item.disabled}
          />
        </ListItem>
      ))}
    </List>
  );
}

/**
 * Whether a bulk renewal's folded details are open. They open by themselves the first time a reason
 * turns out to be required, and otherwise stay as the person leaves them: closing them sticks, and the
 * summary line still says a reason is required.
 *
 * @param reasonRequired - whether the selection's constraints require a reason, once looked up. Pass
 *   false while a lookup is in flight: the constraints require a reason until they answer, and opening
 *   on that would open the details for selections that turn out to need none.
 * @returns whether the details are open, a toggle for their summary line, and `show` to open them,
 *   as for a form that fails to validate
 */
export function useRenewalDetails(reasonRequired: boolean) {
  const [open, setOpen] = React.useState(false);
  const [openedForReason, setOpenedForReason] = React.useState(false);
  // Adjusted while rendering, as React recommends for state that follows a value, so the details
  // open in the same render that first finds a reason required.
  if (reasonRequired && !openedForReason) {
    setOpenedForReason(true);
    setOpen(true);
  }
  const toggle = React.useCallback(() => setOpen((isOpen) => !isOpen), []);
  const show = React.useCallback(() => setOpen(true), []);
  return {open, toggle, show};
}

interface RenewalDetailsProps {
  // The chosen duration's id and label, from `ACCESS_TIME_LABELS`.
  until: string;
  duration: string;
  // Whether a reason is required, once the constraints are looked up.
  reasonRequired: boolean;
  open: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}

interface RenewalDetailsForm {
  reason?: string;
  customUntil?: Dayjs | null;
}

// What the summary line says the renewal is for.
function renewalLength(until: string, duration: string, customUntil: Dayjs | null | undefined): string {
  if (until === 'indefinite') return 'Renew indefinitely';
  if (until !== 'custom') return `Renew for ${duration.toLowerCase()}`;
  return customUntil != null && dayjs(customUntil).isValid()
    ? `Renew until ${dayjs(customUntil).format('MMM D, YYYY')}`
    : 'Renew until a date you pick';
}

// How long and why, folded into one line that opens to the fields. The fields stay mounted while
// folded so the form still validates them.
export function RenewalDetails({until, duration, reasonRequired, open, onToggle, children}: RenewalDetailsProps) {
  const reason = useWatch<RenewalDetailsForm, 'reason'>({name: 'reason'});
  const customUntil = useWatch<RenewalDetailsForm, 'customUntil'>({name: 'customUntil'});
  const regionId = React.useId();
  const reasonText = reason?.trim() ? `“${reason.trim()}”` : reasonRequired ? 'Reason required' : 'No reason given';
  return (
    <Box sx={{mx: -2, borderTop: 1, borderBottom: 1, borderColor: 'divider'}}>
      <ListItemButton onClick={onToggle} aria-expanded={open} aria-controls={regionId} sx={{minHeight: 56, gap: 1}}>
        <ListItemText
          sx={{my: 0, minWidth: 0}}
          primary={renewalLength(until, duration, customUntil)}
          secondary={reasonText}
          slotProps={{
            secondary: {
              sx: {
                overflowWrap: 'anywhere',
                ...(reasonRequired && !reason?.trim() && {color: 'error.main'}),
              },
            },
          }}
        />
        <ExpandMoreIcon
          sx={{
            color: 'text.secondary',
            transform: open ? 'rotate(180deg)' : 'none',
            transition: (theme) => theme.transitions.create('transform'),
          }}
        />
      </ListItemButton>
      <Collapse in={open} id={regionId}>
        <Box sx={{px: 2, pb: 1.5}}>{children}</Box>
      </Collapse>
    </Box>
  );
}

// The layout's form sits between the dialog and its content; as a flex column it lets the rows scroll
// under a footer that stays put.
export const phoneLayoutFormProps = {
  style: {display: 'flex', flexDirection: 'column', flex: '1 1 auto', minHeight: 0},
} as const;

interface BulkRenewalPhoneLayoutProps {
  title: string;
  onClose: () => void;
  // Limits and warnings, shown first.
  notices: React.ReactNode;
  // Why the last submit didn't go through, or what it needs confirmed; empty if nothing.
  error: string;
  details: React.ReactNode;
  rows: React.ReactNode;
  renewing: number;
  expiring: number;
  submitDisabled: boolean;
  submitting: boolean;
}

// A bulk renewal dialog's body on a narrow screen: notices, the folded details, the rows, and the
// desktop's counter beside Submit in a footer that stays put while the rows scroll. A failed or
// held submit says why just above the footer, where it shows however far the rows are scrolled.
export function BulkRenewalPhoneLayout(props: BulkRenewalPhoneLayoutProps) {
  return (
    <>
      {/* The close button sits beside the title rather than in it, so it stays out of the dialog's name. */}
      <Box sx={{display: 'flex', alignItems: 'center', gap: 1, px: 1, py: 0.5, minHeight: 56}}>
        <IconButton aria-label="Close" onClick={props.onClose} sx={{width: 44, height: 44}}>
          <CloseIcon />
        </IconButton>
        <DialogTitle sx={{p: 0}}>{props.title}</DialogTitle>
      </Box>
      <DialogContent dividers sx={{px: 2, pt: 1}}>
        {props.notices}
        {props.details}
        {props.rows}
      </DialogContent>
      {props.error !== '' && (
        <Box sx={{px: 2, pt: 1.5}}>
          <Alert severity="error">{props.error}</Alert>
        </Box>
      )}
      <DialogActions sx={{gap: 1, px: 2, py: 1.5}}>
        <Typography variant="caption" component="div" sx={{flex: 1, lineHeight: 1.4}} aria-live="polite">
          <Box component="span" sx={{display: 'block', fontWeight: 600}}>
            Selected for renewal: {props.renewing}
          </Box>
          <Box component="span" sx={{display: 'block', fontWeight: 600}}>
            Selected to allow expiration: {props.expiring}
          </Box>
        </Typography>
        <Button type="submit" variant="contained" disabled={props.submitDisabled} sx={{minHeight: 44, minWidth: 96}}>
          {props.submitting ? <CircularProgress size={24} color="inherit" /> : 'Submit'}
        </Button>
      </DialogActions>
    </>
  );
}
