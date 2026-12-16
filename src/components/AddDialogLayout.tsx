import * as React from 'react';

import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import CircularProgress from '@mui/material/CircularProgress';
import DialogActions from '@mui/material/DialogActions';
import DialogContent from '@mui/material/DialogContent';
import DialogTitle from '@mui/material/DialogTitle';
import IconButton from '@mui/material/IconButton';
import Typography from '@mui/material/Typography';
import useMediaQuery from '@mui/material/useMediaQuery';
import {useTheme} from '@mui/material/styles';
import CloseIcon from '@mui/icons-material/Close';

import {AccessRow, AccessRowList} from './rows/AccessRow';

export interface PickedItem {
  id: string;
  primary: React.ReactNode;
  secondary?: React.ReactNode;
  // Names the item in its remove button's label.
  name: string;
}

interface AddDialogLayoutProps {
  title: React.ReactNode;
  // Limits and warnings about what can be added and for how long.
  notices: React.ReactNode;
  // Why the last attempt to add failed, or empty.
  error: string;
  // How long and why.
  details: React.ReactNode;
  search: React.ReactNode;
  // The list of picked items as wide screens show it.
  picked: React.ReactNode;
  pickedItems: PickedItem[];
  onRemovePicked: (id: string) => void;
  // Heading for the picked items on phones, such as "Members to add".
  pickedLabel: string;
  // The submit button's label on phones once something is picked, such as "Add 3 members".
  addLabel: string;
  onCancel: () => void;
  submitting: boolean;
}

/**
 * The body of the dialogs that add people, roles or groups, inside their form.
 *
 * Wide screens keep the long-standing order: notices, any error, how long and why, the search,
 * then the picked items. Phones, where the dialog fills the screen, lead with the search and the
 * picked items as rows, so a notice never pushes the search down or moves it between picks. The
 * notices follow, next to how long and why, and any error sits just above the Cancel and Add
 * buttons pinned to the bottom, where the person who pressed Add is looking.
 *
 * @param props.title - the dialog's title, which also names the dialog
 * @param props.notices - limits and warnings about what can be added and for how long
 * @param props.error - why the last attempt to add failed, or empty
 * @param props.details - the how long and why fields
 * @param props.search - the field that picks items
 * @param props.picked - the picked items as wide screens list them
 * @param props.pickedItems - the picked items, which phones list as rows
 * @param props.onRemovePicked - called with an item's id when its remove button is pressed
 * @param props.pickedLabel - the heading over the picked rows on phones, such as "Members to add"
 * @param props.addLabel - the submit button's label on phones once something is picked
 * @param props.onCancel - called when the dialog is cancelled or closed
 * @param props.submitting - whether an add is in flight
 * @returns the dialog's title, content and actions
 */
export function AddDialogLayout(props: AddDialogLayoutProps) {
  const fullScreen = useMediaQuery(useTheme().breakpoints.down('sm'), {noSsr: true});
  const count = props.pickedItems.length;
  const error = props.error !== '' ? <Alert severity="error">{props.error}</Alert> : null;

  if (!fullScreen) {
    return (
      <>
        <DialogTitle>{props.title}</DialogTitle>
        <DialogContent>
          {props.notices}
          {error}
          {props.details}
          {props.search}
          {props.picked}
        </DialogContent>
        <DialogActions>
          <Button onClick={props.onCancel}>Cancel</Button>
          <Button type="submit" disabled={props.submitting || count === 0}>
            {props.submitting ? <CircularProgress size={24} /> : 'Add'}
          </Button>
        </DialogActions>
      </>
    );
  }

  return (
    <>
      {/* The close button sits beside the title rather than in it, so it stays out of the dialog's name. */}
      <Box sx={{display: 'flex', alignItems: 'center', gap: 1, px: 1, py: 0.5, minHeight: 56}}>
        <IconButton aria-label="Close" onClick={props.onCancel} sx={{width: 44, height: 44}}>
          <CloseIcon />
        </IconButton>
        <DialogTitle sx={{p: 0}}>{props.title}</DialogTitle>
      </Box>
      <DialogContent dividers sx={{px: 2}}>
        {props.search}
        <Typography variant="overline" component="h3" sx={{display: 'block', color: 'text.secondary', mt: 1}}>
          {props.pickedLabel} · {count}
        </Typography>
        {count === 0 ? (
          <Typography variant="body2" sx={{color: 'text.secondary', pb: 1}}>
            Pick from the search above.
          </Typography>
        ) : (
          <AccessRowList aria-label={props.pickedLabel} sx={{mx: -2}}>
            {props.pickedItems.map((item) => (
              <AccessRow
                key={item.id}
                primary={item.primary}
                secondary={item.secondary}
                action={
                  <IconButton
                    aria-label={`Remove ${item.name}`}
                    onClick={() => props.onRemovePicked(item.id)}
                    sx={{width: 44, height: 44}}>
                    <CloseIcon />
                  </IconButton>
                }
              />
            ))}
          </AccessRowList>
        )}
        {props.notices}
        {props.details}
      </DialogContent>
      {error != null && <Box sx={{px: 2, pt: 1.5}}>{error}</Box>}
      <DialogActions sx={{gap: 1, px: 2, py: 1.5, '& > :not(style) ~ :not(style)': {ml: 0}}}>
        <Button variant="outlined" onClick={props.onCancel} sx={{flex: 1, minHeight: 44}}>
          Cancel
        </Button>
        <Button
          type="submit"
          variant="contained"
          disabled={props.submitting || count === 0}
          sx={{flex: 2, minHeight: 44}}>
          {props.submitting ? (
            <CircularProgress size={24} color="inherit" />
          ) : count === 0 ? (
            props.title
          ) : (
            props.addLabel
          )}
        </Button>
      </DialogActions>
    </>
  );
}

// "3 members", "1 owner": a count with the noun it counts.
export function countOf(count: number, singular: string, plural: string) {
  return `${count} ${count === 1 ? singular : plural}`;
}
