import ApprovedIcon from '@mui/icons-material/CheckCircleOutlineOutlined';
import PendingIcon from '@mui/icons-material/HelpOutlineOutlined';
import RejectedIcon from '@mui/icons-material/HighlightOff';
import {SvgIconProps} from '@mui/material/SvgIcon';

export function requestStatusColor(status?: string): 'primary' | 'success' | 'error' {
  return status == 'PENDING' ? 'primary' : status == 'APPROVED' ? 'success' : 'error';
}

export function RequestStatusIcon({status, ...props}: {status?: string} & SvgIconProps) {
  return status == 'PENDING' ? (
    <PendingIcon {...props} />
  ) : status == 'APPROVED' ? (
    <ApprovedIcon {...props} />
  ) : (
    <RejectedIcon {...props} />
  );
}
