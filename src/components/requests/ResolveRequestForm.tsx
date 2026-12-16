import React from 'react';

import ApprovedIcon from '@mui/icons-material/CheckCircleOutlineOutlined';
import RejectedIcon from '@mui/icons-material/HighlightOff';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import CircularProgress from '@mui/material/CircularProgress';
import FormControl from '@mui/material/FormControl';
import Grid from '@mui/material/Grid';
import Paper from '@mui/material/Paper';
import {SxProps, Theme} from '@mui/material/styles';
import Typography from '@mui/material/Typography';
import {useForm, UseFormReturn} from 'react-hook-form';
import {FormContainer, SelectElement, TextFieldElement, ToggleButtonGroupElement} from 'react-hook-form-mui';
import {DatePickerElement} from 'react-hook-form-mui/date-pickers';

import dayjs, {Dayjs} from 'dayjs';
import IsSameOrBefore from 'dayjs/plugin/isSameOrBefore';

import {ResolveAccessRequestBody} from '../../api/apiSchemas';
import ConstraintsUnavailableAlert from '../ConstraintsUnavailableAlert';
import {approvalUntilDefault, EffectiveConstraintsReader, timeLimitLabel} from '../../constraints';
import {requestedDuration, requestedUntilId, UntilOption, untilOptions, untilOptionsWithin} from './until';

dayjs.extend(IsSameOrBefore);

export function ReasonField({label = 'Why? (provide a reason)'}: {label?: string}) {
  return (
    <FormControl margin="normal" fullWidth>
      <TextFieldElement
        label={label}
        name="reason"
        multiline
        rows={4}
        rules={{maxLength: 1024}}
        parseError={(error) => {
          if (error?.message != '') {
            return error?.message ?? '';
          }
          if (error.type == 'maxLength') {
            return 'Reason can be at most 1024 characters in length';
          }
          return '';
        }}
      />
    </FormControl>
  );
}

interface ResolveButtonsProps {
  canApprove?: boolean;
  approveDisabled: boolean;
  submitting: boolean;
  // Called as the button is pressed, before the form submits.
  setApproved: (approved: boolean) => void;
  rejectLabel?: string;
}

export function ResolveButtons({
  canApprove = true,
  approveDisabled,
  submitting,
  setApproved,
  rejectLabel = 'Reject',
}: ResolveButtonsProps) {
  return (
    // On phones the buttons fill the width, one above the other.
    <FormControl
      margin="normal"
      sx={{flexDirection: {xs: 'column', sm: 'row'}, width: {xs: '100%', sm: 'auto'}, gap: {xs: 1, sm: 0}}}>
      {canApprove && (
        <Button
          variant="contained"
          color="success"
          size="large"
          type="submit"
          startIcon={<ApprovedIcon />}
          sx={{mx: {xs: 0, sm: 2}}}
          disabled={submitting || approveDisabled}
          onClick={() => setApproved(true)}>
          Approve
        </Button>
      )}
      <Button
        variant="contained"
        color="error"
        size="large"
        type="submit"
        startIcon={<RejectedIcon />}
        sx={{mx: {xs: 0, sm: 2}}}
        disabled={submitting}
        onClick={() => setApproved(false)}>
        {rejectLabel}
      </Button>
      {submitting ? <CircularProgress sx={{mx: 2, alignSelf: {xs: 'center', sm: 'auto'}}} size={40} /> : null}
    </FormControl>
  );
}

export interface ResolveRequestFormValues {
  until?: string;
  customUntil?: string;
  reason?: string;
}

interface ApprovalFormInput {
  createdAt?: string | null;
  // When the requester asked for access to end.
  endingAt?: string | null;
  ownership: boolean;
  constraints: EffectiveConstraintsReader;
  // The duration options, keyed by seconds plus "indefinite" and "custom".
  untilLabels: Record<string, string>;
}

export interface ApprovalForm {
  form: UseFormReturn<ResolveRequestFormValues>;
  // What the form approves, and the constraints its duration and reason rules came from.
  ownership: boolean;
  constraints: EffectiveConstraintsReader;
  until: string | null;
  setUntil: (until: string | null) => void;
  requestedUntil: string;
  timeLimit: number | null;
  reasonRequired: boolean;
  options: UntilOption[];
}

// State for approving a request for access that lasts a chosen duration.
// Called before the request has loaded, with whatever has arrived so far.
export function useApprovalForm({
  createdAt,
  endingAt,
  ownership,
  constraints,
  untilLabels,
}: ApprovalFormInput): ApprovalForm {
  const [until, setUntil] = React.useState<string | null>(null);

  const requestEndingAt = dayjs(endingAt);
  const requestedUntilDelta = requestedDuration(createdAt, endingAt);
  const requestedUntil = requestedUntilId(untilLabels, createdAt, endingAt);

  // `isReasonRequired` reports true until the answer lands, and approval stays
  // disabled while `blocked`, so nothing offers a duration or waives a
  // justification on the strength of an answer that has not arrived.
  const timeLimit = constraints.timeLimit(ownership);
  const reasonRequired = constraints.isReasonRequired(ownership);

  const autofillUntil = !!(requestedUntilDelta && timeLimit && requestedUntilDelta <= timeLimit);

  let options = untilOptions(untilLabels);
  let requestedUntilAdjusted: string | undefined = undefined;
  if (timeLimit != null) {
    [requestedUntilAdjusted, options] = untilOptionsWithin(untilLabels, timeLimit);
  }

  // Owned here rather than by `FormContainer` so the effect below can move the
  // `until` field once the request and its constraints arrive: React Hook Form
  // snapshots `defaultValues` on the mounting render, where both queries are
  // still in flight.
  const form = useForm<ResolveRequestFormValues>({
    defaultValues: {until: requestedUntil, customUntil: (requestEndingAt as unknown as string) ?? ''},
  });

  React.useEffect(() => {
    // The field's starting value, not just an adjustment to it -- both inputs
    // land after the mounting render. `approvalUntilDefault` carries the
    // reasoning and what each branch protects against.
    const until = approvalUntilDefault({requestedUntil, requestedUntilAdjusted, timeLimit, autofillUntil});
    if (until !== null) {
      form.setValue('until', until);
    }
    form.setValue('customUntil', (requestEndingAt as unknown as string) ?? '');
    // `requestEndingAt` is a fresh dayjs every render; it changes only when
    // `requestedUntil` does, which is a dependency.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeLimit, autofillUntil, requestedUntil, requestedUntilAdjusted]);

  return {form, ownership, constraints, until, setUntil, requestedUntil, timeLimit, reasonRequired, options};
}

// The body that resolves a request: the decision, the reason, and, for a
// duration other than "indefinite", when the access ends. A preset duration
// counts from now; a custom one is the picked date.
export function resolveRequestBody(values: ResolveRequestFormValues, approved: boolean): ResolveAccessRequestBody {
  const body: ResolveAccessRequestBody = {approved, reason: values.reason ?? ''};
  switch (values.until) {
    case 'indefinite':
      break;
    case 'custom':
      body.ending_at = (values.customUntil as unknown as Dayjs).toISOString();
      break;
    default:
      body.ending_at = dayjs()
        .add(parseInt(values.until ?? '0', 10), 'seconds')
        .toISOString();
      break;
  }
  return body;
}

interface ResolveRequestFormProps {
  approval: ApprovalForm;
  ownRequest: boolean;
  error: string;
  errorSx?: SxProps<Theme>;
  submitting: boolean;
  onError: (message: string) => void;
  onSubmit: (body: ResolveAccessRequestBody) => void;
  sx?: SxProps<Theme>;
}

// Approve or reject a request for membership or ownership of a group. A
// requester can only reject (withdraw) their own request.
export default function ResolveRequestForm({
  approval,
  ownRequest,
  error,
  errorSx,
  submitting,
  onError,
  onSubmit,
  sx,
}: ResolveRequestFormProps) {
  const [approved, setApproved] = React.useState<boolean | null>(null);
  const {form, ownership, constraints, until, setUntil, requestedUntil, timeLimit, reasonRequired, options} = approval;

  const submit = (values: ResolveRequestFormValues) => {
    if (reasonRequired && approved && values.reason && values.reason.trim() == '') {
      onError('This group requires that the reason field is filled.');
      return;
    }
    onSubmit(resolveRequestBody(values, approved ?? false));
  };

  return (
    <Box sx={sx}>
      <Paper sx={{p: 2}}>
        <Typography variant="body1">
          Request is <b>pending</b>,{ownRequest ? ' you can reject your own request' : ' please add a review'}
        </Typography>
      </Paper>
      <Paper sx={{p: 2, mt: 1}}>
        <FormContainer<ResolveRequestFormValues> formContext={form} onSuccess={(formData) => submit(formData)}>
          {error != '' ? (
            <Alert severity="error" sx={errorSx}>
              {error}
            </Alert>
          ) : null}
          {!ownRequest ? (
            <FormControl fullWidth>
              <Grid container>
                <Grid size={12}>
                  <Typography variant="subtitle1" sx={{color: 'text.accent'}}>
                    {timeLimit
                      ? (ownership ? 'Ownership of ' : 'Membership to ') +
                        'this group is limited to ' +
                        timeLimitLabel(timeLimit) +
                        '.'
                      : null}
                  </Typography>
                </Grid>
                <Grid size={{xs: 12, sm: 8}}>
                  <SelectElement
                    fullWidth
                    label="For how long?"
                    name="until"
                    options={options}
                    onChange={(value: string) => setUntil(value)}
                    required
                  />
                </Grid>
                <Grid size={1} sx={{display: {xs: 'none', sm: 'block'}}} />
                <Grid size={{xs: 12, sm: 2}} sx={{mt: {xs: 2, sm: 0}}}>
                  <ToggleButtonGroupElement
                    name="ownerOrMember"
                    enforceAtLeastOneSelected
                    exclusive
                    disabled
                    options={[
                      {id: 'owner', label: 'Owner', selected: ownership},
                      {id: 'member', label: 'Member', selected: !ownership},
                    ]}
                  />
                </Grid>
                <Grid size={1} sx={{display: {xs: 'none', sm: 'block'}}} />
              </Grid>
            </FormControl>
          ) : null}
          {!ownRequest && ((until == null && requestedUntil == 'custom') || until == 'custom') ? (
            <FormControl margin="normal" fullWidth required>
              <DatePickerElement
                label="Custom End Date"
                name="customUntil"
                shouldDisableDate={(date: Dayjs) => date.isSameOrBefore(dayjs(), 'day')}
                maxDate={timeLimit ? dayjs().add(timeLimit, 'second') : undefined}
                required
              />
            </FormControl>
          ) : null}
          <ReasonField />
          <ConstraintsUnavailableAlert constraints={constraints} action="approval" />
          <ResolveButtons
            approveDisabled={ownRequest || constraints.blocked}
            submitting={submitting}
            setApproved={setApproved}
          />
        </FormContainer>
      </Paper>
    </Box>
  );
}
