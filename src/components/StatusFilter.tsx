import React from 'react';
import Chip from '@mui/material/Chip';
import Select, {SelectChangeEvent} from '@mui/material/Select';
import MenuItem from '@mui/material/MenuItem';
import FormControl from '@mui/material/FormControl';
import InputLabel from '@mui/material/InputLabel';
import Stack from '@mui/material/Stack';

export type StatusFilterValue = 'PENDING' | 'APPROVED' | 'REJECTED' | 'ALL';

const OPTIONS: Array<[StatusFilterValue, string]> = [
  ['ALL', 'All'],
  ['PENDING', 'Pending'],
  ['APPROVED', 'Approved'],
  ['REJECTED', 'Rejected'],
];

interface StatusFilterProps {
  value: StatusFilterValue;
  onChange: (event: SelectChangeEvent<StatusFilterValue>) => void;
}

export default function StatusFilter({value, onChange}: StatusFilterProps) {
  return (
    <FormControl size="small" sx={{minWidth: 120}}>
      <InputLabel id="status-filter-label">Status</InputLabel>
      <Select labelId="status-filter-label" value={value} label="Status" onChange={onChange}>
        {OPTIONS.map(([option, label]) => (
          <MenuItem key={option} value={option}>
            {label}
          </MenuItem>
        ))}
      </Select>
    </FormControl>
  );
}

interface StatusFilterChipsProps {
  value: StatusFilterValue;
  onChange: (value: StatusFilterValue) => void;
}

// The same filter as a row of chips, one tap per status.
export function StatusFilterChips({value, onChange}: StatusFilterChipsProps) {
  return (
    <Stack direction="row" role="group" aria-label="Status" useFlexGap sx={{gap: 1, flexWrap: 'wrap'}}>
      {OPTIONS.map(([option, label]) => (
        <Chip
          key={option}
          label={label}
          color={option === value ? 'primary' : 'default'}
          variant={option === value ? 'filled' : 'outlined'}
          aria-pressed={option === value}
          onClick={() => onChange(option)}
        />
      ))}
    </Stack>
  );
}
