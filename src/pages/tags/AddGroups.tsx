import * as React from 'react';
import {useNavigate} from 'react-router-dom';
import Button from '@mui/material/Button';
import Dialog from '@mui/material/Dialog';
import DialogActions from '@mui/material/DialogActions';
import DialogContent from '@mui/material/DialogContent';
import DialogTitle from '@mui/material/DialogTitle';
import GroupAddIcon from '@mui/icons-material/GroupAdd';
import Alert from '@mui/material/Alert';
import FormControl from '@mui/material/FormControl';
import Grid from '@mui/material/Grid';
import Typography from '@mui/material/Typography';
import Box from '@mui/material/Box';
import Divider from '@mui/material/Divider';
import List from '@mui/material/List';
import ListItem from '@mui/material/ListItem';
import ListItemText from '@mui/material/ListItemText';
import IconButton from '@mui/material/IconButton';
import InputLabel from '@mui/material/InputLabel';
import DeleteIcon from '@mui/icons-material/Close';
import CircularProgress from '@mui/material/CircularProgress';

import {FormContainer, AutocompleteElement} from 'react-hook-form-mui';

import {useGroups, useGroupByIdPut, GroupByIdPutError, GroupByIdPutRequestBody} from '../../api/apiComponents';
import {GroupDetail, OktaUserDetail, TagDetail, AppGroupDetail} from '../../api/apiSchemas';
import {isAccessAdmin, managesOwnership} from '../../authorization';
import {requestErrorMessage} from '../../helpers';

interface AddGroupsButtonProps {
  setOpen: (open: boolean) => void;
}

function AddGroupsButton(props: AddGroupsButtonProps) {
  return (
    <Button variant="contained" onClick={() => props.setOpen(true)} endIcon={<GroupAddIcon />}>
      {'Add Groups'}
    </Button>
  );
}

interface AddGroupsDialogProps {
  currentUser: OktaUserDetail;
  tag: TagDetail;
  setOpen: (open: boolean) => void;
}

const GROUP_TYPE_ID_TO_LABELS: Record<string, string> = {
  okta_group: 'Group',
  app_group: 'App Group',
  role_group: 'Role',
} as const;

function AddGroupsDialog(props: AddGroupsDialogProps) {
  const navigate = useNavigate();

  const [numUpdates, setNumUpdates] = React.useState(0);
  const [groupUpdatesCompleted, setGroupUpdatesCompleted] = React.useState(0);
  const [groupUpdatesErrored, setGroupUpdatesErrored] = React.useState(0);

  const [groupSearchInput, setGroupSearchInput] = React.useState('');
  const [groups, setGroups] = React.useState<Array<GroupDetail>>([]);
  const [requestError, setRequestError] = React.useState('');
  const [submitting, setSubmitting] = React.useState(false);

  const {data: groupSearchData} = useGroups({
    queryParams: {
      page: 1,
      size: 10,
      q: groupSearchInput,
    },
  });
  const groupSearchOptions = groupSearchData?.items ?? [];

  const complete = (completedGroup: GroupDetail | undefined, error: GroupByIdPutError | null) => {
    if (error != null) {
      setRequestError(requestErrorMessage(error));
      setGroupUpdatesErrored((prevValue) => prevValue + 1);
    } else {
      setGroupUpdatesCompleted((prevValue) => prevValue + 1);
    }
  };

  const {setOpen} = props;
  React.useEffect(() => {
    if (submitting) {
      if (numUpdates == groupUpdatesCompleted + groupUpdatesErrored) {
        setSubmitting(false);
        if (groupUpdatesErrored > 0) {
          setNumUpdates(0);
          setGroupUpdatesCompleted(0);
          setGroupUpdatesErrored(0);
        } else {
          setOpen(false);
          void navigate(0);
        }
      }
    }
  }, [submitting, numUpdates, groupUpdatesCompleted, groupUpdatesErrored, setOpen, navigate]);

  const updateGroup = useGroupByIdPut({
    onSettled: complete,
  });

  const submit = () => {
    setSubmitting(true);
    setNumUpdates(groups.length);

    for (let i = 0; i < groups.length; i++) {
      const group = {
        name: groups[i].name,
        description: groups[i].description,
        type: groups[i].type,
        tags_to_add: [props.tag.id],
      } as GroupByIdPutRequestBody;

      if (groups[i].type == 'app_group') {
        (group as AppGroupDetail).app_id = (groups[i] as AppGroupDetail).app!.id!;
      }

      updateGroup.mutate({
        body: group,
        pathParams: {groupId: groups[i]?.id ?? ''},
      });
    }
  };

  const removeGroupFromList = (groupId: string) => {
    setGroups(groups.filter((group) => group.id != groupId));
  };

  return (
    <Dialog open fullWidth onClose={() => props.setOpen(false)}>
      <FormContainer onSuccess={() => submit()}>
        <DialogTitle>Add Groups</DialogTitle>
        <DialogContent>
          {requestError != '' ? <Alert severity="error">{requestError}</Alert> : null}
          <FormControl margin="normal" fullWidth>
            <AutocompleteElement<(typeof groupSearchOptions)[number]>
              label={'Search for Groups to Add'}
              name="group"
              options={groupSearchOptions}
              autocompleteProps={{
                getOptionLabel: (option) => option.name,
                isOptionEqualToValue: (option, value) => option.id == value?.id,
                filterOptions: (options) =>
                  options.filter(
                    // Tags apply to managed groups, and to externally managed roles for their ownership.
                    (option) => managesOwnership(option) && !groups.map((group) => group.id).includes(option.id),
                  ),
                onInputChange: (event, newInputValue, reason) => {
                  if (reason != 'reset') {
                    setGroupSearchInput(newInputValue);
                  }
                },
                onChange: (event, value) => {
                  if (value != null) {
                    setGroups([value, ...groups]);
                    setGroupSearchInput('');
                  }
                },
                inputValue: groupSearchInput,
                renderOption: (props, option) => {
                  return (
                    <li {...props}>
                      <Grid
                        container
                        sx={{
                          alignItems: 'center',
                        }}>
                        <Grid>
                          <Box>{option.name}</Box>
                          <Typography
                            variant="body2"
                            sx={{
                              color: 'text.secondary',
                            }}>
                            {GROUP_TYPE_ID_TO_LABELS[option.type]}
                          </Typography>
                        </Grid>
                      </Grid>
                    </li>
                  );
                },
              }}
            />
          </FormControl>
          <FormControl margin="normal" fullWidth>
            <InputLabel shrink={groups.length > 0}>Groups to Add</InputLabel>
            <List
              sx={{
                overflow: 'auto',
                minHeight: 300,
                maxHeight: 600,
                backgroundColor: (theme) =>
                  theme.palette.mode === 'light' ? theme.palette.grey[100] : theme.palette.grey[900],
              }}
              dense={true}>
              {groups.map((group) => (
                <React.Fragment key={group.id}>
                  <ListItem
                    sx={{py: 0}}
                    secondaryAction={
                      <IconButton edge="end" aria-label="delete" onClick={() => removeGroupFromList(group?.id ?? '')}>
                        <DeleteIcon />
                      </IconButton>
                    }>
                    <ListItemText
                      primary={group?.name ?? ''}
                      secondary={GROUP_TYPE_ID_TO_LABELS[group?.type ?? 'okta_group']}
                    />
                  </ListItem>
                  <Divider />
                </React.Fragment>
              ))}
            </List>
          </FormControl>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => props.setOpen(false)}>Cancel</Button>
          <Button type="submit" disabled={submitting || groups.length === 0}>
            {submitting ? <CircularProgress size={24} /> : 'Add'}
          </Button>
        </DialogActions>
      </FormContainer>
    </Dialog>
  );
}

interface AddGroupsProps {
  currentUser: OktaUserDetail;
  tag: TagDetail;
}

export default function AddGroups(props: AddGroupsProps) {
  const [open, setOpen] = React.useState(false);

  if (props.tag.deleted_at != null || !isAccessAdmin(props.currentUser)) {
    return null;
  }

  return (
    <>
      <AddGroupsButton setOpen={setOpen} />
      {open ? <AddGroupsDialog currentUser={props.currentUser} tag={props.tag} setOpen={setOpen} /> : null}
    </>
  );
}
