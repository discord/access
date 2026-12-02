import * as React from 'react';
import dayjs, {Dayjs} from 'dayjs';
import FormControl from '@mui/material/FormControl';
import InputLabel from '@mui/material/InputLabel';
import MenuItem from '@mui/material/MenuItem';
import Select from '@mui/material/Select';
import {SelectElement, useFormContext} from 'react-hook-form-mui';
import {Controller, useWatch} from 'react-hook-form';

import accessConfig from '../config/accessConfig';

type UntilOption = {id: string; label: string};

// The lengths a requester picks from.
const REQUEST_UNTIL_LABELS: Record<string, string> = {
  '43200': '12 Hours',
  '432000': '5 Days',
  '1209600': 'Two Weeks',
  '2592000': '30 Days',
  '7776000': '90 Days',
  indefinite: 'Indefinite',
  custom: 'Custom',
} as const;

// The lengths an approver picks from.
const APPROVAL_UNTIL_LABELS: Record<string, string> = accessConfig.ACCESS_TIME_LABELS;

function untilOptions(labels: Record<string, string>): UntilOption[] {
  return Object.entries(labels).map(([id, label]) => ({id, label}));
}

// The durations still on offer under `timeLimit`, and the longest of them.
// Indefinite is not among them, and neither is any duration over the limit;
// Custom stays, since its own picker is bounded separately.
function filterUntilLabels(labels: Record<string, string>, timeLimit: number): [string, UntilOption[]] {
  const withinLimit = Object.entries(labels).filter(([key]) => !isNaN(Number(key)) && Number(key) <= timeLimit);
  const options = [...withinLimit, ['custom', 'Custom']].map(([id, label]) => ({id, label}));
  return [withinLimit.at(-1)?.[0] ?? 'custom', options];
}

/**
 * The end date a length field's selection asks for.
 *
 * Args:
 *   until: The selected option: a number of seconds, "indefinite", or "custom".
 *   custom: The custom date, when `until` is "custom".
 *
 * Returns:
 *   An ISO date, or undefined for Indefinite.
 */
export function endingAt(until: string | undefined, custom: string | undefined): string | undefined {
  switch (until) {
    case 'indefinite':
      return undefined;
    case 'custom':
      return (custom as unknown as Dayjs).toISOString();
    default:
      return dayjs()
        .add(parseInt(until ?? '0', 10), 'seconds')
        .toISOString();
  }
}

/**
 * The approval option an end date asks for, measured from when it was asked.
 *
 * Args:
 *   endingAt: The requested end date, or null for indefinite.
 *   askedAt: When it was requested.
 *
 * Returns:
 *   The matching option id, "indefinite", or "custom" when no option matches.
 */
export function untilIdFor(endingAt: string | null | undefined, askedAt: string | null | undefined): string {
  if (!endingAt) {
    return 'indefinite';
  }
  const delta = Math.round(dayjs(endingAt).diff(dayjs(askedAt), 'second') / 100) * 100;
  return delta in APPROVAL_UNTIL_LABELS ? delta.toString() : 'custom';
}

interface AccessLengthFieldProps {
  name: 'ownershipUntil' | 'membershipUntil';
  label: string;
  timeLimit: number | null;
  blocked: boolean;
  onChange: (value: string) => void;
}

/**
 * A requester's pick of how long access lasts, offering only the durations the tags in force allow.
 *
 * It moves off a duration they don't allow. A request the constraints forbid is not refused on
 * submit -- approval shortens it instead -- so a duration left on offer is one the requester is
 * told they asked for and does not get.
 *
 * Args:
 *   name: The form field it fills.
 *   label: The field's label.
 *   timeLimit: The tags' limit in seconds, or null for none or not yet known.
 *   blocked: Whether the limit is still unknown, so only durations it can't forbid are offered.
 *   onChange: Called with the selected option.
 */
export function AccessLengthField({name, label, timeLimit, blocked, onChange}: AccessLengthFieldProps) {
  const {control, setValue} = useFormContext<{ownershipUntil?: string; membershipUntil?: string}>();
  const selected = useWatch({control, name});

  const [options, defaultId] = React.useMemo<[UntilOption[], string]>(() => {
    // While the answer is unknown the limit reads as null. Holding the narrower
    // list rather than re-offering the full one keeps a duration the tags forbid
    // from being briefly clickable.
    if (timeLimit == null) {
      return blocked
        ? [[], accessConfig.DEFAULT_ACCESS_TIME]
        : [untilOptions(REQUEST_UNTIL_LABELS), accessConfig.DEFAULT_ACCESS_TIME];
    }
    const [lastId, filtered] = filterUntilLabels(REQUEST_UNTIL_LABELS, timeLimit);
    return [filtered, lastId];
  }, [timeLimit, blocked]);

  React.useEffect(() => {
    if (timeLimit == null) return;
    if (!options.some((option) => option.id === selected)) {
      setValue(name, defaultId);
      onChange(defaultId);
    }
  }, [name, timeLimit, options, defaultId, selected, setValue, onChange]);

  return (
    <SelectElement
      fullWidth
      label={label}
      name={name}
      options={options}
      onChange={(value: string) => onChange(value)}
      required
    />
  );
}

interface AccessEndingFieldProps {
  name: 'resolved_ownership_ending_at' | 'resolved_membership_ending_at';
  label: string;
  timeLimit: number | null;
  constraintsBlocked: boolean;
  setUntil: (v: string | null) => void;
}

/**
 * An approver's pick of when granted access ends, offering only the durations the tags in force allow.
 *
 * Args:
 *   name: The form field it fills.
 *   label: The field's label.
 *   timeLimit: The tags' limit in seconds, or null for none or not yet known.
 *   constraintsBlocked: Whether the limit is still unknown.
 *   setUntil: Called with the selected option.
 */
export function AccessEndingField({name, label, timeLimit, constraintsBlocked, setUntil}: AccessEndingFieldProps) {
  const {control, setValue} = useFormContext<{
    resolved_ownership_ending_at?: string;
    resolved_membership_ending_at?: string;
  }>();

  const [availableUntilOptions, defaultUntilId] = React.useMemo<[UntilOption[], string]>(() => {
    // While the tag-mode answer is in flight the limit reads as null. Holding
    // the narrower list rather than re-offering the full one keeps a duration
    // the chosen tags forbid from being briefly clickable.
    if (timeLimit == null) {
      return constraintsBlocked
        ? [[], accessConfig.DEFAULT_ACCESS_TIME]
        : [untilOptions(APPROVAL_UNTIL_LABELS), accessConfig.DEFAULT_ACCESS_TIME];
    }
    const [lastId, filtered] = filterUntilLabels(APPROVAL_UNTIL_LABELS, timeLimit);
    return [filtered, lastId];
  }, [timeLimit, constraintsBlocked]);

  const selectedUntil = useWatch({control, name});

  React.useEffect(() => {
    if (timeLimit == null) return;
    // A limit drops Indefinite and every duration over it from the list. The
    // field is seeded from the request, so it can be holding one of them: a
    // Select whose value has no option renders blank, and submits as it stands
    // for approval to shorten. Move it to the longest duration still offered instead.
    if (!availableUntilOptions.some((option) => option.id === selectedUntil)) {
      setUntil(defaultUntilId ?? null);
      setValue(name, defaultUntilId ?? '');
    }
  }, [name, timeLimit, selectedUntil, availableUntilOptions, defaultUntilId, setValue, setUntil]);

  return (
    <FormControl margin="normal" fullWidth>
      <InputLabel id={`${name}-label`}>{label}</InputLabel>
      <Controller
        name={name}
        control={control}
        render={({field}) => (
          <Select
            {...field}
            labelId={`${name}-label`}
            label={label}
            onChange={(e) => {
              field.onChange(e);
              setUntil(e.target.value);
            }}>
            {availableUntilOptions.map(({id, label}) => (
              <MenuItem key={id} value={id}>
                {label}
              </MenuItem>
            ))}
          </Select>
        )}
      />
    </FormControl>
  );
}
