import * as React from 'react';
import {useNavigate} from 'react-router-dom';
import {useQueryClient} from '@tanstack/react-query';
import AddIcon from '@mui/icons-material/AddBox';
import EditIcon from '@mui/icons-material/Edit';
import RoleIcon from '@mui/icons-material/Diversity3';
import UserIcon from '@mui/icons-material/Person';
import Alert from '@mui/material/Alert';
import Autocomplete from '@mui/material/Autocomplete';
import Button from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import CircularProgress from '@mui/material/CircularProgress';
import Dialog from '@mui/material/Dialog';
import DialogActions from '@mui/material/DialogActions';
import DialogContent from '@mui/material/DialogContent';
import DialogTitle from '@mui/material/DialogTitle';
import FormControl from '@mui/material/FormControl';
import IconButton from '@mui/material/IconButton';
import TextField from '@mui/material/TextField';

import {
  ServicePrincipalByIdPutError,
  ServicePrincipalsCreateError,
  useRoles,
  useServicePrincipalByIdPut,
  useServicePrincipalsCreate,
  useUsers,
} from '../../api/apiComponents';
import {OktaUserDetail, OktaUserSummary, RoleGroupListItem, ServicePrincipalDetail} from '../../api/apiSchemas';
import {isAccessAdmin} from '../../authorization';
import {requireDescriptions} from '../../config/accessConfig';
import {displayUserName, requestErrorMessage} from '../../helpers';

type RoleOption = Pick<RoleGroupListItem, 'id' | 'name'>;

// An owner is a user or a role, picked from one list.
type OwnerOption = {kind: 'user'; user: OktaUserSummary} | {kind: 'role'; role: RoleOption};

function ownerKey(option: OwnerOption): string {
  return option.kind == 'user' ? 'user-' + option.user.id : 'role-' + option.role.id;
}

function ownerLabel(option: OwnerOption): string {
  return option.kind == 'user' ? displayUserName(option.user) : option.role.name;
}

interface ServicePrincipalDialogProps {
  setOpen(open: boolean): void;
  servicePrincipal?: ServicePrincipalDetail;
}

function ServicePrincipalDialog(props: ServicePrincipalDialogProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const existing = props.servicePrincipal;

  const [displayName, setDisplayName] = React.useState(existing?.display_name ?? '');
  const [description, setDescription] = React.useState(existing?.description ?? '');
  const [subject, setSubject] = React.useState(existing?.subject ?? '');
  const [owners, setOwners] = React.useState<OwnerOption[]>(
    (existing?.owners ?? []).flatMap((o): OwnerOption[] => {
      if (o.active_user) return [{kind: 'user', user: o.active_user}];
      if (o.active_role_group) return [{kind: 'role', role: o.active_role_group}];
      return [];
    }),
  );
  const [ownerSearchInput, setOwnerSearchInput] = React.useState('');
  const [requestError, setRequestError] = React.useState('');

  const {data: userSearchData} = useUsers({queryParams: {page: 1, size: 10, q: ownerSearchInput}});
  const {data: roleSearchData} = useRoles({queryParams: {page: 1, size: 10, q: ownerSearchInput}});
  const ownerOptions: OwnerOption[] = [
    ...(userSearchData?.items ?? []).map((user): OwnerOption => ({kind: 'user', user})),
    ...(roleSearchData?.items ?? []).map((role): OwnerOption => ({kind: 'role', role})),
  ];

  const onSettled = (
    result: ServicePrincipalDetail | undefined,
    error: ServicePrincipalsCreateError | ServicePrincipalByIdPutError | null,
  ) => {
    if (error != null) {
      setRequestError(requestErrorMessage(error));
      return;
    }
    void queryClient.invalidateQueries({queryKey: ['api', 'service-principals']});
    props.setOpen(false);
    if (existing != null) {
      void navigate(0);
    } else {
      void navigate('/service-principals/' + encodeURIComponent(result?.id ?? ''));
    }
  };
  const create = useServicePrincipalsCreate({onSettled});
  const update = useServicePrincipalByIdPut({onSettled});
  const submitting = create.isPending || update.isPending;

  const noOwners = owners.length == 0;
  const canSubmit =
    displayName.trim() != '' &&
    subject.trim() != '' &&
    (!requireDescriptions || description.trim() != '') &&
    !noOwners &&
    !submitting;

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const body = {
      display_name: displayName.trim(),
      description: description.trim(),
      subject: subject.trim(),
      owner_user_ids: owners.flatMap((o) => (o.kind == 'user' ? [o.user.id] : [])),
      owner_role_ids: owners.flatMap((o) => (o.kind == 'role' ? [o.role.id] : [])),
    };
    if (existing == null) {
      create.mutate({body});
    } else {
      update.mutate({body, pathParams: {servicePrincipalId: existing.id}});
    }
  };

  const verb = existing == null ? 'Create' : 'Update';

  return (
    <Dialog open fullWidth onClose={() => props.setOpen(false)}>
      <form onSubmit={submit}>
        <DialogTitle>{verb} Service Principal</DialogTitle>
        <DialogContent>
          {requestError != '' ? <Alert severity="error">{requestError}</Alert> : null}
          <FormControl margin="normal" fullWidth>
            <TextField
              label="Display name"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              slotProps={{htmlInput: {maxLength: 100}}}
              required
            />
          </FormControl>
          <FormControl margin="normal" fullWidth>
            <TextField
              label="Description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              multiline
              rows={3}
              slotProps={{htmlInput: {maxLength: 1024}}}
              required={requireDescriptions}
            />
          </FormControl>
          <FormControl margin="normal" fullWidth>
            <TextField
              label="Cloudflare service token client ID"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              helperText="Calls authenticated with this service token act as this service principal."
              slotProps={{htmlInput: {maxLength: 255}}}
              required
            />
          </FormControl>
          <FormControl margin="normal" fullWidth>
            <Autocomplete
              multiple
              options={ownerOptions}
              value={owners}
              filterOptions={(x) => x}
              groupBy={(option) => (option.kind == 'user' ? 'Users' : 'Roles')}
              isOptionEqualToValue={(option, value) => ownerKey(option) == ownerKey(value)}
              getOptionKey={ownerKey}
              getOptionLabel={ownerLabel}
              onInputChange={(event, value) => setOwnerSearchInput(value)}
              onChange={(event, value) => setOwners(value)}
              renderValue={(value, getItemProps) =>
                value.map((option, index) => (
                  <Chip
                    variant="outlined"
                    icon={option.kind == 'user' ? <UserIcon /> : <RoleIcon />}
                    label={ownerLabel(option)}
                    {...getItemProps({index})}
                    key={ownerKey(option)}
                  />
                ))
              }
              renderInput={(params) => (
                <TextField
                  {...params}
                  label="Owners"
                  error={noOwners}
                  helperText={
                    noOwners
                      ? 'Name at least one owning user or role.'
                      : 'Users and roles accountable for this service. They gain no permissions from it.'
                  }
                />
              )}
            />
          </FormControl>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => props.setOpen(false)}>Cancel</Button>
          <Button type="submit" disabled={!canSubmit}>
            {submitting ? <CircularProgress size={24} /> : verb}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}

interface CreateUpdateServicePrincipalProps {
  currentUser: OktaUserDetail;
  servicePrincipal?: ServicePrincipalDetail;
}

export default function CreateUpdateServicePrincipal(props: CreateUpdateServicePrincipalProps) {
  const [open, setOpen] = React.useState(false);

  if (!isAccessAdmin(props.currentUser)) {
    return null;
  }

  return (
    <>
      {props.servicePrincipal == null ? (
        <Button variant="contained" onClick={() => setOpen(true)} endIcon={<AddIcon />}>
          Create Service Principal
        </Button>
      ) : (
        <IconButton aria-label="edit" onClick={() => setOpen(true)}>
          <EditIcon />
        </IconButton>
      )}
      {open ? <ServicePrincipalDialog setOpen={setOpen} servicePrincipal={props.servicePrincipal} /> : null}
    </>
  );
}
