import Box from '@mui/material/Box';
import Chip, {ChipProps} from '@mui/material/Chip';
import TagIcon from '@mui/icons-material/LocalOffer';

import {sxEntries} from '../../helpers';

// A short label after a row's name, such as "Owner", "Member" or a group type.
export function RowBadge({label}: {label: string}) {
  return <Chip label={label} size="small" variant="outlined" sx={{flexShrink: 0, height: 20, fontSize: '0.6875rem'}} />;
}

interface AccessPathChipProps extends Omit<ChipProps, 'label' | 'variant' | 'color' | 'role'> {
  // The role that grants the access, or nothing for direct access.
  roleName?: string | null;
}

// How someone holds access: "Direct" filled, or the granting role outlined, as on the desktop tables.
export function AccessPathChip({roleName, size = 'small', ...props}: AccessPathChipProps) {
  return (
    <Chip
      label={roleName ?? 'Direct'}
      color="primary"
      variant={roleName ? 'outlined' : 'filled'}
      size={size}
      {...props}
    />
  );
}

interface TagChipProps extends Omit<ChipProps, 'label' | 'variant' | 'color' | 'icon'> {
  name: string;
  // Tags an app passes to its groups are outlined.
  fromApp?: boolean;
  enabled?: boolean;
}

export function TagChip({name, fromApp, enabled = true, size = 'small', sx, ...props}: TagChipProps) {
  return (
    <Chip
      label={name}
      color="primary"
      variant={fromApp ? 'outlined' : 'filled'}
      icon={<TagIcon />}
      size={size}
      sx={[enabled ? {} : {bgcolor: 'action.disabled'}, ...sxEntries(sx)]}
      {...props}
    />
  );
}

// A request's status in words, beside its tint.
export function RowStatus({status}: {status: string | null | undefined}) {
  if (status == null) return null;
  return (
    <Box component="span" sx={{typography: 'caption', fontWeight: 600, color: 'text.secondary', flexShrink: 0}}>
      {status.charAt(0) + status.slice(1).toLowerCase()}
    </Box>
  );
}

// A name struck through when what it names has been deleted, as the tables show it.
export function Deletable({name, deleted}: {name: string; deleted: boolean}) {
  return deleted ? <s>{name}</s> : <>{name}</>;
}
