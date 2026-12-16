import IconButton from '@mui/material/IconButton';
import Tooltip from '@mui/material/Tooltip';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';

import {idpName} from '../config/idpLink';
import {HeaderAction, useLabelledHeaderActions} from './HeaderActions';

const moveTooltip = {modifiers: [{name: 'offset', options: {offset: [0, -10]}}]};

interface IdpLinkButtonProps {
  url: string | null;
}

export default function IdpLinkButton({url}: IdpLinkButtonProps) {
  const labelled = useLabelledHeaderActions();
  if (url == null) {
    return null;
  }

  const label = idpName ? `Open in ${idpName}` : 'Open in identity provider';
  if (labelled) {
    return <HeaderAction label={label} aria-label={label} icon={<OpenInNewIcon />} href={url} />;
  }

  const button = (
    <IconButton
      aria-label={idpName ? `Open in ${idpName}` : 'Open in identity provider'}
      href={url}
      target="_blank"
      rel="noopener noreferrer">
      <OpenInNewIcon />
    </IconButton>
  );

  if (!idpName) {
    return button;
  }

  return (
    <Tooltip
      title={`Open in ${idpName}`}
      placement="top"
      slotProps={{
        popper: moveTooltip,
      }}>
      {button}
    </Tooltip>
  );
}
