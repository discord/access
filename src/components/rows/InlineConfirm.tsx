import * as React from 'react';

import Alert from '@mui/material/Alert';
import Button from '@mui/material/Button';
import CircularProgress from '@mui/material/CircularProgress';
import IconButton from '@mui/material/IconButton';
import Popover, {PopoverProps} from '@mui/material/Popover';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';

import {ProblemDetail} from '../../api/apiSchemas';
import {requestErrorMessage} from '../../helpers';

export interface InlineConfirmProps {
  message: React.ReactNode;
  confirmLabel?: string;
  // Makes the change. Return the request's promise to keep both answers disabled until it settles
  // and, if it fails, to show why under the question.
  onConfirm: () => Promise<unknown> | void;
  onCancel: () => void;
}

// What to say when a confirmed change fails: the API's message, or the error's own.
function failureMessage(reason: unknown): string {
  if (reason != null && typeof reason === 'object' && 'payload' in reason) {
    return requestErrorMessage(reason as {payload: string | ProblemDetail});
  }
  return reason instanceof Error ? reason.message : 'Something went wrong.';
}

// A question with Cancel and a destructive confirm button, shown in place of the control that asked it.
export function InlineConfirm({message, confirmLabel = 'Remove', onConfirm, onCancel}: InlineConfirmProps) {
  const messageId = React.useId();
  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const confirm = () => {
    const request = onConfirm();
    if (!(request instanceof Promise)) return;
    setPending(true);
    setError(null);
    void request.then(
      () => setPending(false),
      (reason: unknown) => {
        setPending(false);
        setError(failureMessage(reason));
      },
    );
  };

  return (
    <Stack role="group" aria-labelledby={messageId} sx={{gap: 1.5}}>
      <Typography id={messageId} variant="body2">
        {message}
      </Typography>
      {error != null && <Alert severity="error">{error}</Alert>}
      <Stack direction="row" sx={{gap: 1, justifyContent: 'flex-end'}}>
        <Button onClick={onCancel} disabled={pending} autoFocus>
          Cancel
        </Button>
        <Button variant="contained" color="error" onClick={confirm} disabled={pending}>
          {pending ? <CircularProgress size={24} color="inherit" /> : confirmLabel}
        </Button>
      </Stack>
    </Stack>
  );
}

interface ConfirmPopoverProps extends Omit<InlineConfirmProps, 'onCancel'> {
  anchorEl: PopoverProps['anchorEl'];
  onClose: () => void;
}

// The same confirm, floating next to a small control such as a chip's delete icon or a table's remove button.
// It closes once the change is made, and stays open to show why if the change fails.
export function ConfirmPopover({anchorEl, onClose, onConfirm, ...confirm}: ConfirmPopoverProps) {
  const confirmAndClose = () => {
    const request = onConfirm();
    if (!(request instanceof Promise)) {
      onClose();
      return;
    }
    return request.then(onClose);
  };
  return (
    <Popover
      open={anchorEl != null}
      anchorEl={anchorEl}
      onClose={onClose}
      anchorOrigin={{vertical: 'bottom', horizontal: 'left'}}
      slotProps={{paper: {sx: {p: 2, maxWidth: 360}}}}>
      <InlineConfirm {...confirm} onConfirm={confirmAndClose} onCancel={onClose} />
    </Popover>
  );
}

// Holds where a confirm popover is anchored. `open` suits a click or a chip's `onDelete`.
export function useConfirmPopover() {
  const [anchorEl, setAnchorEl] = React.useState<Element | null>(null);
  const open = React.useCallback((event: React.SyntheticEvent<Element>) => {
    event.stopPropagation();
    setAnchorEl(event.currentTarget);
  }, []);
  const close = React.useCallback(() => setAnchorEl(null), []);
  return {anchorEl, open, close};
}

interface ConfirmIconButtonProps extends Omit<InlineConfirmProps, 'onCancel'> {
  'aria-label': string;
  children: React.ReactNode;
}

// An icon button that asks before it calls `onConfirm`.
export function ConfirmIconButton({'aria-label': label, children, ...confirm}: ConfirmIconButtonProps) {
  const popover = useConfirmPopover();
  return (
    <>
      <IconButton size="small" aria-label={label} onClick={popover.open}>
        {children}
      </IconButton>
      <ConfirmPopover {...confirm} anchorEl={popover.anchorEl} onClose={popover.close} />
    </>
  );
}
