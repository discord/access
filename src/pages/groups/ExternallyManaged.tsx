import React from 'react';

import {Link as RouterLink} from 'react-router-dom';

import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Dialog from '@mui/material/Dialog';
import DialogActions from '@mui/material/DialogActions';
import DialogContent from '@mui/material/DialogContent';
import DialogTitle from '@mui/material/DialogTitle';
import Link from '@mui/material/Avatar';

import ExternalIcon from '@mui/icons-material/Outbound';

import {useGroupById} from '../../api/apiComponents';
import {GroupDetail} from '../../api/apiSchemas';
import AvatarButton from '../../components/AvatarButton';
import {isExternallyManagedRole} from '../../authorization';

interface ExternallyManagedButtonProps {
  setOpen(open: boolean): void;
}

function ExternallyManagedButton(props: ExternallyManagedButtonProps) {
  return <AvatarButton icon={<ExternalIcon />} onClick={() => props.setOpen(true)} text="Managed Externally" />;
}

interface RuleLinksProps {
  groupId: string;
  index: number;
}

function RuleLinks(props: RuleLinksProps) {
  const {data, isError, isLoading} = useGroupById({
    pathParams: {groupId: props.groupId},
  });

  return (
    <>
      {!isError && !isLoading ? (
        <Link
          key={props.groupId}
          to={`/groups/${(data ?? ({} as GroupDetail)).name}`}
          sx={{
            textDecoration: 'none',
            paddingLeft: '4px',
          }}
          component={RouterLink}>
          {(props.index ? ', ' : '') + (data ?? ({} as GroupDetail)).name}
        </Link>
      ) : (
        <>{props.groupId}</>
      )}
    </>
  );
}

interface RuleFormattingProps {
  ruleName: string;
  rule: string;
  groupName: string;
}

function RuleFormatting(props: RuleFormattingProps) {
  const boxStyle = {
    // just for making the if/then pretty
    fontWeight: 'fontWeightMedium',
    bgcolor: 'gainsboro',
    borderRadius: 1,
    padding: '0px 5px 0px 5px',
    margin: '5px 5px 5px 8px',
  };

  const regexp = /(?:isMemberOfAnyGroup|isMemberOfGroup)\(([^)]+?)\)/g.exec(props.rule);
  let matches = null;

  if (regexp) {
    matches = Array.from(regexp[1].matchAll(/([0-9A-Za-z]+)/g), (m) => m[0]);
  }

  return (
    <Box component="div" sx={{paddingTop: '12px'}} key="{ruleName}">
      <b>Rule: </b>
      {props.ruleName} <br />
      <Box component="div" sx={{paddingLeft: '1.5em', textIndent: '-1.5em'}}>
        <Box component="span" sx={boxStyle}>
          If
        </Box>
        User is a member of
        {matches ? (
          matches.map((gid: string, index: number) => <RuleLinks key={gid} groupId={gid} index={index} />)
        ) : (
          <>{props.rule}</>
        )}
        <br />
      </Box>
      <Box component="span" sx={boxStyle}>
        Then
      </Box>
      Add to group {props.groupName}
    </Box>
  );
}

interface ExternallyManagedDialogProps {
  group: GroupDetail;
  setOpen(open: boolean): void;
}

function ExternallyManagedDialog(props: ExternallyManagedDialogProps) {
  const add_s =
    props.group.externally_managed_data && Object.keys(props.group.externally_managed_data).length > 1 ? 's' : '';
  const title = props.group.name + ' Group Rule' + add_s;

  return (
    <Dialog open fullWidth onClose={() => props.setOpen(false)}>
      <DialogTitle sx={{paddingBottom: '0px'}}>{title}</DialogTitle>
      <DialogContent>
        {props.group.externally_managed_data && Object.keys(props.group.externally_managed_data).length > 0 ? (
          Object.entries(props.group.externally_managed_data).map(([ruleName, rule]: [string, string]) => (
            <RuleFormatting key={ruleName} ruleName={ruleName} rule={rule} groupName={props.group.name} />
          ))
        ) : (
          <>Not managed by Okta group rules</>
        )}
        {isExternallyManagedRole(props.group) ? (
          <Box component="div" sx={{paddingTop: '12px'}}>
            Members of this role are managed outside Access. Its owners are managed in Access: they can make role
            requests on its behalf and manage its other owners.
          </Box>
        ) : null}
      </DialogContent>
      <DialogActions>
        <Button onClick={() => props.setOpen(false)}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}

interface ExternallyManagedProps {
  group: GroupDetail;
}

export default function ExternallyManaged(props: ExternallyManagedProps) {
  const [open, setOpen] = React.useState(false);

  return (
    <>
      <ExternallyManagedButton setOpen={setOpen} />
      {open ? <ExternallyManagedDialog group={props.group} setOpen={setOpen} /> : null}
    </>
  );
}
