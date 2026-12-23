import * as React from 'react';
import {useNavigate} from 'react-router-dom';
import Alert from '@mui/material/Alert';
import Autocomplete from '@mui/material/Autocomplete';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import CircularProgress from '@mui/material/CircularProgress';
import Dialog from '@mui/material/Dialog';
import DialogActions from '@mui/material/DialogActions';
import DialogContent from '@mui/material/DialogContent';
import DialogTitle from '@mui/material/DialogTitle';
import EditIcon from '@mui/icons-material/Edit';
import FormControl from '@mui/material/FormControl';
import GroupAddIcon from '@mui/icons-material/GroupAdd';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';

import {FormContainer, SelectElement, AutocompleteElement, TextFieldElement} from 'react-hook-form-mui';

import {
  useApps,
  useAppById,
  useTags,
  useGroupsCreate,
  useGroupByIdPut,
  GroupsCreateError,
  GroupByIdPutError,
  GroupsCreateRequestBody,
  GroupByIdPutRequestBody,
} from '../../api/apiComponents';
import {
  GroupDetail,
  AppGroupDetail,
  AppDetail,
  AppIdRef,
  AppSummary,
  OktaUserDetail,
  TagSummary,
  OktaGroupTagMapDetail,
} from '../../api/apiSchemas';
import {canManageGroup, isAccessAdmin, isAppOwnerGroupOwner, isExternallyManagedRole} from '../../authorization';
import accessConfig, {requireDescriptions} from '../../config/accessConfig';
import AppGroupLifecyclePluginConfigurationForm from '../../components/AppGroupLifecyclePluginConfigurationForm';
import {requestErrorMessage, pluginDataEntry} from '../../helpers';
import {HeaderAction} from '../../components/HeaderActions';

interface GroupButtonProps {
  defaultGroupType: 'okta_group' | 'app_group' | 'role_group';
  setOpen(open: boolean): void;
  group?: GroupDetail;
}

function GroupButton(props: GroupButtonProps) {
  if (props.group == null) {
    return (
      <Button variant="contained" onClick={() => props.setOpen(true)} endIcon={<GroupAddIcon />}>
        {'Create ' + GROUP_TYPE_ID_TO_LABELS[props.defaultGroupType]}
      </Button>
    );
  } else {
    return (
      <HeaderAction
        label="Edit"
        aria-label="edit"
        icon={<EditIcon />}
        onClick={() => props.setOpen(true)}
        opensDialog
      />
    );
  }
}

interface GroupDialogProps {
  currentUser: OktaUserDetail;
  defaultGroupType: 'okta_group' | 'app_group' | 'role_group';
  setOpen(open: boolean): void;
  app?: AppDetail;
  group?: GroupDetail;
  app_owner_group?: boolean;
  // An externally managed role: only its tags can change.
  tags_only?: boolean;
}

const GROUP_TYPE_ID_TO_LABELS: Record<string, string> = {
  okta_group: 'Group',
  app_group: 'App Group',
  role_group: 'Role',
} as const;

const GROUP_TYPE_OPTIONS = Object.entries(GROUP_TYPE_ID_TO_LABELS).map(([id, label]) => ({
  id: id,
  label: label,
}));

const APP_GROUP_PREFIX = 'App-';
const APP_NAME_APP_GROUP_SEPARATOR = '-';
const ROLE_GROUP_PREFIX = 'Role-';

function GroupDialog(props: GroupDialogProps) {
  const navigate = useNavigate();

  const defaultGroupType = props.app != null ? 'app_group' : (props.group?.type ?? props.defaultGroupType);
  const [groupType, setGroupType] = React.useState(defaultGroupType);
  const defaultTags =
    props.group && props.group.active_group_tags && props.group.active_group_tags.length > 0
      ? props.group.active_group_tags
          .filter((tagMap: OktaGroupTagMapDetail) => tagMap.active_app_tag_mapping == null)
          .map((tagMap: OktaGroupTagMapDetail) => tagMap.active_tag!)
      : [];
  const [selectedTags, setSelectedTags] = React.useState<Array<TagSummary>>(defaultTags);
  const [appSearchInput, setAppSearchInput] = React.useState('');
  const [tagSearchInput, setTagSearchInput] = React.useState('');
  const initialApp: AppDetail | AppIdRef | undefined = props.app ?? (props.group as AppGroupDetail)?.app ?? undefined;
  const initialAppName = initialApp?.name ?? '';
  const [selectedApp, setSelectedApp] = React.useState<AppDetail | AppIdRef | AppSummary | null>(initialApp ?? null);
  const appName = selectedApp?.name ?? '';
  const [requestError, setRequestError] = React.useState('');
  const [submitting, setSubmitting] = React.useState(false);

  // The app handed in (an app page's `AppDetail`, or an existing group's `AppIdRef`) carries its
  // lifecycle plugin id; an app picked in the App field is an `AppSummary` from search, which
  // does not, so its detail is fetched for the plugin id.
  const pickedAppId = selectedApp != null && selectedApp.id !== initialApp?.id ? selectedApp.id : null;
  const {data: pickedAppDetail} = useAppById({pathParams: {appId: pickedAppId ?? ''}}, {enabled: pickedAppId != null});
  const appWithPluginId: AppDetail | AppIdRef | null | undefined = pickedAppId != null ? pickedAppDetail : selectedApp;
  const appGroupLifecyclePluginId =
    groupType === 'app_group' ? (appWithPluginId?.app_group_lifecycle_plugin ?? null) : null;

  const isAllowedToConfigureAppGroupLifecyclePlugin =
    isAccessAdmin(props.currentUser) || isAppOwnerGroupOwner(props.currentUser, selectedApp?.id ?? '');

  const complete = (completedGroup: GroupDetail | undefined, error: GroupsCreateError | GroupByIdPutError | null) => {
    setSubmitting(false);
    if (error != null) {
      setRequestError(requestErrorMessage(error));
    } else {
      props.setOpen(false);
      if ((props.group?.name ?? '') == (completedGroup?.name ?? '')) {
        void navigate(0);
      } else if (completedGroup?.type == 'app_group' && props.app != null) {
        void navigate(0);
      } else {
        void navigate('/groups/' + encodeURIComponent(completedGroup?.name ?? ''));
      }
    }
  };

  const createGroup = useGroupsCreate({
    onSettled: complete,
  });
  const updateGroup = useGroupByIdPut({
    onSettled: complete,
  });

  const {data: appSearchData} = useApps({
    queryParams: {
      page: 1,
      size: 10,
      q: appSearchInput,
    },
  });
  const appSearchOptions = appSearchData?.items ?? [];

  const {data: tagSearchData} = useTags({
    queryParams: {
      page: 1,
      size: 10,
      q: tagSearchInput,
    },
  });
  const tagSearchOptions = tagSearchData?.items ?? [];

  const submit = (group: GroupByIdPutRequestBody) => {
    setSubmitting(true);

    if (props.group) {
      group.tags_to_add = selectedTags.filter((x) => !defaultTags.includes(x)).map((tag: TagSummary) => tag.id);
      group.tags_to_remove = defaultTags.filter((x) => !selectedTags.includes(x)).map((tag: TagSummary) => tag.id);
    } else {
      group.tags_to_add = selectedTags.map((tag: TagSummary) => tag.id);
    }

    // The name field holds the suffix only; the type-derived prefix is added back here.
    // Locked-and-immutable names (an owner group's) are absent from the form data, and a
    // partial update must leave them alone rather than prefix an undefined suffix.
    switch (group.type) {
      case 'okta_group':
        break;
      case 'role_group':
        if (group.name != null) {
          group.name = ROLE_GROUP_PREFIX + group.name;
        }
        break;
      case 'app_group': {
        const appGroup = group as AppGroupDetail;
        appGroup.app_id = appGroup.app?.id ?? '';
        if (appGroup.name != null) {
          appGroup.name = APP_GROUP_PREFIX + (appGroup.app?.name ?? '') + APP_NAME_APP_GROUP_SEPARATOR + appGroup.name;
        }
        break;
      }
    }
    delete (group as AppGroupDetail).app;

    // Plugin fields stay registered after the App or Type changes, so send only the
    // configuration for the plugin the group will be created under.
    const pluginGroup = group as {plugin_data?: Record<string, unknown>};
    if (appGroupLifecyclePluginId != null && pluginGroup.plugin_data?.[appGroupLifecyclePluginId] != null) {
      pluginGroup.plugin_data = {[appGroupLifecyclePluginId]: pluginGroup.plugin_data[appGroupLifecyclePluginId]};
    } else {
      delete pluginGroup.plugin_data;
    }

    if (props.group == null) {
      createGroup.mutate({body: group as GroupsCreateRequestBody});
    } else {
      updateGroup.mutate({
        body: group,
        pathParams: {groupId: props.group?.id ?? ''},
      });
    }
  };

  const createOrUpdateText = props.group == null ? 'Create' : 'Update';

  return (
    <Dialog open onClose={() => props.setOpen(false)}>
      <FormContainer<GroupDetail>
        defaultValues={
          props.app != null || props.group?.type == 'app_group'
            ? {
                type: defaultGroupType,
                app: props.app ?? (props.group as AppGroupDetail)?.app ?? {},
                name:
                  props.group?.name.substring(
                    (APP_GROUP_PREFIX + initialAppName + APP_NAME_APP_GROUP_SEPARATOR).length,
                  ) ?? '',
                description: props.group?.description ?? '',
              }
            : {
                type: defaultGroupType,
                name:
                  props.group?.type == 'role_group'
                    ? props.group?.name.substring(ROLE_GROUP_PREFIX.length)
                    : (props.group?.name ?? ''),
                description: props.group?.description ?? '',
              }
        }
        onSuccess={(formData) => submit(formData)}>
        <DialogTitle>
          {createOrUpdateText} {GROUP_TYPE_ID_TO_LABELS[defaultGroupType]}
        </DialogTitle>
        <DialogContent>
          {requestError != '' ? <Alert severity="error">{requestError}</Alert> : null}
          {props.tags_only ? (
            <Alert severity="info">
              This role is managed outside Access, so only its tags can be changed. Only their ownership constraints
              apply to it.
            </Alert>
          ) : null}
          <FormControl size="small" margin="normal" fullWidth>
            <SelectElement
              label="Type"
              name="type"
              options={GROUP_TYPE_OPTIONS}
              onChange={(value: 'okta_group' | 'app_group' | 'role_group') => setGroupType(value)}
              // `readOnly`, not `disabled`: react-hook-form omits a disabled field from the
              // submitted data, and rhf-mui forwards `SelectElement`'s `disabled` into
              // `useController`. The API discriminates the group body on `type`, so dropping it
              // fails validation ("Unable to extract tag using discriminator 'type'") and also
              // skips the prefixing in `submit`.
              slotProps={{
                select: {
                  readOnly:
                    props.app != null || !isAccessAdmin(props.currentUser) || props.app_owner_group || props.tags_only,
                },
              }}
              required
            />
          </FormControl>
          {groupType == 'app_group' ? (
            <FormControl margin="normal" fullWidth required>
              <AutocompleteElement<(typeof appSearchOptions)[number]>
                label="App"
                name="app"
                options={appSearchOptions}
                required
                // Show the app the form actually holds. Left to itself, rhf-mui displays
                // whichever entry of `options` matches the form value, and `options` here is
                // the result of a search this field's own input drives: an app past the first
                // page of results matches nothing and the field renders blank, and a search in
                // flight has no options at all, so the value reads as empty, the input resets,
                // and the reset starts another search -- a loop that outran the backend.
                transform={{input: (app?: (typeof appSearchOptions)[number] | null) => app ?? null}}
                autocompleteProps={{
                  // `readOnly`, not `disabled`: react-hook-form clears a disabled field's value, and
                  // rhf-mui forwards `autocompleteProps.disabled` into `useController`, so disabling
                  // this would drop the app from the submitted form.
                  readOnly: props.app != null || !isAccessAdmin(props.currentUser) || props.app_owner_group,
                  getOptionLabel: (option) => option.name,
                  isOptionEqualToValue: (option, value) => option.id == value?.id,
                  onInputChange: (event, newInputValue) => setAppSearchInput(newInputValue),
                  onChange: (event, value) => setSelectedApp(value ?? null),
                }}
              />
            </FormControl>
          ) : null}
          <FormControl margin="normal" fullWidth>
            <Box
              sx={{
                display: 'flex',
                justifyContent: 'flex-start',
                flexDirection: 'row',
                alignItems: 'center',
              }}>
              {groupType == 'app_group' || groupType == 'role_group' ? (
                <Box sx={{mx: 1}}>
                  <Typography noWrap={true} variant="h6">
                    {groupType == 'role_group'
                      ? ROLE_GROUP_PREFIX
                      : APP_GROUP_PREFIX + (appName == '' ? '<AppDetail>' : appName) + APP_NAME_APP_GROUP_SEPARATOR}
                  </Typography>
                </Box>
              ) : null}
              <TextFieldElement
                fullWidth
                id="outlined-basic"
                label="Name"
                name="name"
                variant="outlined"
                // `disabled`, unlike the Type select above: an owner group's name is structural
                // and immutable, so omitting it from the partial update is what we want. It also
                // keeps `rules`/`required` from running against a value the user cannot correct.
                disabled={props.app_owner_group || props.tags_only}
                rules={{
                  maxLength: 255,
                  pattern: new RegExp(accessConfig.NAME_VALIDATION_PATTERN),
                  validate: (value: string) => {
                    const fullName =
                      groupType === 'app_group'
                        ? APP_GROUP_PREFIX + appName + APP_NAME_APP_GROUP_SEPARATOR + value
                        : groupType === 'role_group'
                          ? ROLE_GROUP_PREFIX + value
                          : value;
                    if (groupType !== 'app_group' && fullName.startsWith(APP_GROUP_PREFIX)) {
                      return 'The App- prefix cannot be used for non-app groups. Please choose a different group name.';
                    }
                    if (groupType !== 'role_group' && fullName.startsWith(ROLE_GROUP_PREFIX)) {
                      return 'The Role- prefix cannot be used for non-role groups. Please choose a different group name.';
                    }
                    return true;
                  },
                }}
                parseError={(error) => {
                  if (error?.message != '') {
                    return error?.message ?? '';
                  }
                  if (error.type == 'maxLength') {
                    return 'Name can be at most 255 characters in length';
                  }
                  if (error.type == 'pattern') {
                    return (
                      accessConfig.NAME_VALIDATION_ERROR + ' Regex to match: ' + accessConfig.NAME_VALIDATION_PATTERN
                    );
                  }

                  return '';
                }}
                required
              />
            </Box>
          </FormControl>
          <FormControl margin="normal" fullWidth>
            <TextFieldElement
              label="Description"
              name="description"
              // An externally managed role's description is synced from the external system.
              disabled={props.tags_only}
              multiline
              rows={4}
              rules={{maxLength: 1024}}
              parseError={(error) => {
                if (error?.message != '') {
                  return error?.message ?? '';
                }
                if (error.type == 'maxLength') {
                  return 'Description can be at most 1024 characters in length';
                }
                return '';
              }}
              required={requireDescriptions}
            />
          </FormControl>
          <FormControl margin="normal" fullWidth>
            <Autocomplete
              multiple
              id="tags-outlined"
              options={tagSearchOptions}
              value={selectedTags}
              getOptionLabel={(option) => option.name}
              onInputChange={(event, newInputValue) => setTagSearchInput(newInputValue)}
              onChange={(event, newValue) => {
                setSelectedTags(newValue);
              }}
              renderValue={(value: TagSummary[], getItemProps) =>
                value.map((option: TagSummary, index: number) => (
                  <Chip variant="outlined" label={option.name} {...getItemProps({index})} />
                ))
              }
              renderInput={(params) => <TextField {...params} label="Tags" placeholder="Tags" />}
            />
          </FormControl>
          {/* Not offered for an owner group: the API refuses a plugin configuration change
              there, so an editable form would only invite a rejected submit. */}
          {appGroupLifecyclePluginId && isAllowedToConfigureAppGroupLifecyclePlugin && !props.app_owner_group && (
            <AppGroupLifecyclePluginConfigurationForm
              key={appGroupLifecyclePluginId}
              entityType="group"
              selectedPluginId={appGroupLifecyclePluginId}
              appId={selectedApp?.id}
              currentConfig={
                pluginDataEntry((props.group as AppGroupDetail | undefined)?.plugin_data, appGroupLifecyclePluginId)
                  ?.configuration || {}
              }
              isExistingEntity={props.group != null}
            />
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => props.setOpen(false)}>Cancel</Button>
          <Button type="submit" disabled={submitting}>
            {submitting ? <CircularProgress size={24} /> : createOrUpdateText}
          </Button>
        </DialogActions>
      </FormContainer>
    </Dialog>
  );
}

interface CreateUpdateGroupProps {
  currentUser: OktaUserDetail;
  defaultGroupType?: 'okta_group' | 'app_group' | 'role_group';
  app?: AppDetail;
  group?: GroupDetail;
}

export default function CreateUpdateGroup(props: CreateUpdateGroupProps) {
  const [open, setOpen] = React.useState(false);

  const defaultGroupType = props.defaultGroupType ?? 'okta_group';
  const create = props.group == null;
  const owner_app_group = props.group?.type == 'app_group' && (props.group as AppGroupDetail).is_owner;
  const tagsOnly = isExternallyManagedRole(props.group);

  if (create) {
    if (!(isAccessAdmin(props.currentUser) || isAppOwnerGroupOwner(props.currentUser, props.app?.id ?? ''))) {
      return null;
    }
  } else {
    if (
      props.group?.deleted_at != null ||
      !canManageGroup(props.currentUser, props.group) ||
      (props.group?.is_managed == false && !tagsOnly)
    ) {
      return null;
    }
  }

  return (
    <>
      <GroupButton defaultGroupType={defaultGroupType} setOpen={setOpen} group={props.group}></GroupButton>
      {open ? (
        <GroupDialog
          currentUser={props.currentUser}
          defaultGroupType={defaultGroupType}
          setOpen={setOpen}
          group={props.group}
          app_owner_group={owner_app_group}
          tags_only={tagsOnly}
          app={props.app}></GroupDialog>
      ) : null}
    </>
  );
}
