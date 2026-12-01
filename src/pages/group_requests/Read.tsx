import React from 'react';
import {Link as RouterLink, useNavigate, useParams} from 'react-router-dom';

import ApprovedIcon from '@mui/icons-material/CheckCircleOutlineOutlined';
import GroupRequestIcon from '@mui/icons-material/GroupAdd';
import PendingIcon from '@mui/icons-material/HelpOutlineOutlined';
import RejectedIcon from '@mui/icons-material/HighlightOff';
import Timeline from '@mui/lab/Timeline';
import TimelineConnector from '@mui/lab/TimelineConnector';
import TimelineContent from '@mui/lab/TimelineContent';
import TimelineDot from '@mui/lab/TimelineDot';
import TimelineItem from '@mui/lab/TimelineItem';
import TimelineOppositeContent, {timelineOppositeContentClasses} from '@mui/lab/TimelineOppositeContent';
import TimelineSeparator from '@mui/lab/TimelineSeparator';
import Alert from '@mui/material/Alert';
import Avatar from '@mui/material/Avatar';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import CircularProgress from '@mui/material/CircularProgress';
import Container from '@mui/material/Container';
import Divider from '@mui/material/Divider';
import FormControl from '@mui/material/FormControl';
import Grid from '@mui/material/Grid';
import Link from '@mui/material/Link';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import {AutocompleteElement, FormContainer, SelectElement, TextFieldElement, useFormContext} from 'react-hook-form-mui';
import {DatePickerElement} from 'react-hook-form-mui/date-pickers';
import InputLabel from '@mui/material/InputLabel';
import MenuItem from '@mui/material/MenuItem';
import Select from '@mui/material/Select';
import {Controller, useWatch} from 'react-hook-form';
import {useQueries} from '@tanstack/react-query';

import dayjs, {Dayjs} from 'dayjs';
import IsSameOrBefore from 'dayjs/plugin/isSameOrBefore';
import RelativeTime from 'dayjs/plugin/relativeTime';

import {
  GroupRequestByIdPutError,
  useAppById,
  tagByIdQuery,
  useApps,
  useGroupRequestById,
  useGroupRequestReviewers,
  useTags,
  useGroupRequestByIdPut,
} from '../../api/apiComponents';
import {
  AppDetail,
  GroupRequestDetail,
  OktaUserSummary,
  ResolveGroupRequestBody,
  TagDetail,
  TagListItem,
} from '../../api/apiSchemas';
import {useCurrentUser} from '../../authentication';
import {isAccessAdmin, isAppOwnerGroupOwner} from '../../authorization';
import {displayUserName, requestErrorMessage, pluginDataEntry} from '../../helpers';
import {timeLimitLabel, useConstraintsForTags} from '../../constraints';
import ConstraintsUnavailableAlert from '../../components/ConstraintsUnavailableAlert';
import DepartedPrincipalsWarning, {departedIds, departedLabel} from '../../components/DepartedPrincipalsWarning';

import AppGroupLifecyclePluginConfigurationForm from '../../components/AppGroupLifecyclePluginConfigurationForm';
import Loading from '../../components/Loading';
import RequestReviewers from '../../components/RequestReviewers';
import accessConfig from '../../config/accessConfig';
import {pluginIdForApp, extractRequestedPluginData} from './pluginConfig';
import PluginConfigDisplay from './PluginConfigDisplay';
import TagsField, {inheritedAppTags} from './TagsField';
import {PrincipalChips, PrincipalsField, RoleOption, pickByIds, sameIds} from '../../components/Principals';
import ChangeTitle from '../../tab-title';
import NotFound from '../NotFound';

dayjs.extend(RelativeTime);
dayjs.extend(IsSameOrBefore);

const GROUP_TYPE_ID_TO_LABELS: Record<string, string> = {
  okta_group: 'Group',
  app_group: 'App Group',
  role_group: 'Role',
} as const;

const GROUP_TYPE_OPTIONS = Object.entries(GROUP_TYPE_ID_TO_LABELS).map(([id, label]) => ({id, label}));

const UNTIL_ID_TO_LABELS: Record<string, string> = accessConfig.ACCESS_TIME_LABELS;
const UNTIL_OPTIONS = Object.entries(UNTIL_ID_TO_LABELS).map(([id, label]) => ({id, label}));
const UNTIL_JUST_NUMERIC_ID_TO_LABELS: Record<string, string> = Object.fromEntries(
  Object.entries(UNTIL_ID_TO_LABELS).filter(([key]) => !isNaN(Number(key))),
);

const APP_GROUP_PREFIX = 'App-';
const APP_NAME_APP_GROUP_SEPARATOR = '-';
const ROLE_GROUP_PREFIX = 'Role-';

// The `until` option an end date asks for, measured from when it was asked.
function untilIdFor(endingAt: string | null | undefined, askedAt: string | null | undefined): string {
  if (!endingAt) {
    return 'indefinite';
  }
  const delta = Math.round(dayjs(endingAt).diff(dayjs(askedAt), 'second') / 100) * 100;
  return delta in UNTIL_ID_TO_LABELS ? delta.toString() : 'custom';
}

interface AccessEndingFieldProps {
  name: 'resolved_ownership_ending_at' | 'resolved_membership_ending_at';
  label: string;
  timeLimit: number | null;
  constraintsBlocked: boolean;
  setUntil: (v: string | null) => void;
}

function AccessEndingField({name, label, timeLimit, constraintsBlocked, setUntil}: AccessEndingFieldProps) {
  const {control, setValue} = useFormContext<ResolveRequestForm>();

  const [availableUntilOptions, defaultUntilId] = React.useMemo<[Array<{id: string; label: string}>, string]>(() => {
    // While the tag-mode answer is in flight the limit reads as null. Holding
    // the narrower list rather than re-offering the full one keeps a duration
    // the chosen tags forbid from being briefly clickable.
    if (timeLimit == null) {
      return constraintsBlocked
        ? [[], accessConfig.DEFAULT_ACCESS_TIME]
        : [UNTIL_OPTIONS, accessConfig.DEFAULT_ACCESS_TIME];
    }
    const [lastId, filtered] = filterUntilLabels(timeLimit);
    return [filtered, lastId];
  }, [timeLimit, constraintsBlocked]);

  const selectedUntil = useWatch({control, name});

  React.useEffect(() => {
    if (timeLimit == null) return;
    // A limit drops Indefinite and every duration over it from the list. The
    // field is seeded from the request, so it can be holding one of them: a
    // Select whose value has no option renders blank, and submits as it stands
    // for `ApproveGroupRequest` to shorten. Move it to the longest duration
    // still offered instead.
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

// Every tag named in `ids`, each fetched by its own id.
//
// Not by filtering a page of the tag list: a request can name a tag that no
// single page of that list contains, and a partial match would drop it from
// the approval -- and from the constraints answered for -- without saying so.
function useTagsByIds(ids: string[]): {tags: TagListItem[]; settled: boolean} {
  const results = useQueries({queries: ids.map((id) => tagByIdQuery({pathParams: {tagId: id}}))});
  const signature = results.map((result) => `${result.status}:${result.dataUpdatedAt}`).join('|');
  return React.useMemo(
    () => ({
      // A tag that no longer exists answers with an error rather than data. It
      // cannot be applied either way, so it is left out of the list while
      // still counting as settled.
      tags: results.map((result) => result.data).filter((tag): tag is TagDetail => tag != null),
      settled: results.every((result) => result.data !== undefined || result.error != null),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [signature],
  );
}

function filterUntilLabels(timeLimit: number): [string, Array<{id: string; label: string}>] {
  const filteredUntil = Object.keys(UNTIL_JUST_NUMERIC_ID_TO_LABELS)
    .filter((key) => Number(key) <= timeLimit)
    .reduce(
      (obj, key) => {
        obj[key] = UNTIL_JUST_NUMERIC_ID_TO_LABELS[key];
        return obj;
      },
      {} as Record<string, string>,
    );

  const filteredLabels = Object.entries(Object.assign({}, filteredUntil, {custom: 'Custom'})).map(([id, label]) => ({
    id,
    label,
  }));

  return [Object.keys(filteredUntil).at(-1)!, filteredLabels];
}

interface ResolveRequestForm {
  resolved_group_name: string;
  resolved_group_description: string;
  resolved_group_type: string;
  resolved_app?: AppDetail;
  resolved_ownership_ending_at?: string;
  resolved_ownership_ending_at_custom?: string;
  resolved_membership_ending_at?: string;
  resolved_membership_ending_at_custom?: string;
  reason?: string;
  access_reason?: string;
}

export default function ReadGroupRequest() {
  const navigate = useNavigate();
  const {id} = useParams();

  const currentUser = useCurrentUser();
  const admin = isAccessAdmin(currentUser);

  const [requestError, setRequestError] = React.useState('');
  const [approved, setApproved] = React.useState<boolean | null>(null);
  const [submitting, setSubmitting] = React.useState(false);
  const [groupType, setGroupType] = React.useState<string>('okta_group');
  const [appName, setAppName] = React.useState('');
  const [appSearchInput, setAppSearchInput] = React.useState('');
  const [selectedTags, setSelectedTags] = React.useState<TagListItem[]>([]);
  // The app the approver has settled on, which is the requested one until they
  // change it. Tracked by id because the group inherits that app's tags.
  const [resolvedAppId, setResolvedAppId] = React.useState<string | null>(null);
  const [tagSearchInput, setTagSearchInput] = React.useState('');
  const [ownershipUntil, setOwnershipUntil] = React.useState<string | null>(null);
  const [membershipUntil, setMembershipUntil] = React.useState<string | null>(null);
  const [ownerUsers, setOwnerUsers] = React.useState<OktaUserSummary[]>([]);
  const [ownerRoles, setOwnerRoles] = React.useState<RoleOption[]>([]);
  const [memberUsers, setMemberUsers] = React.useState<OktaUserSummary[]>([]);
  const [memberRoles, setMemberRoles] = React.useState<RoleOption[]>([]);
  // The pickers are seeded from the named principals, which omit any since deleted, so
  // only a picker the approver touched says anything about what to grant.
  const [principalsTouched, setPrincipalsTouched] = React.useState({owners: false, members: false});
  const touch =
    <T,>(picker: keyof typeof principalsTouched, set: (value: T) => void) =>
    (value: T) => {
      set(value);
      setPrincipalsTouched((touched) => ({...touched, [picker]: true}));
    };

  const {data, isError, isLoading} = useGroupRequestById({
    pathParams: {groupRequestId: id ?? ''},
  });

  const groupRequest = React.useMemo(() => data ?? ({} as GroupRequestDetail), [data]);

  const ownRequest = groupRequest.requester?.id == currentUser.id;

  const requestedGroupType = groupRequest.requested_group_type ?? 'okta_group';
  const requestedAppId = groupRequest.requested_app_id ?? null;
  const requestedTagNames = React.useMemo(
    () => groupRequest.requested_group_tags ?? [],
    [groupRequest.requested_group_tags],
  );

  const [typesSeeded, setTypesSeeded] = React.useState(false);
  React.useEffect(() => {
    if (!typesSeeded && data?.requested_group_type) {
      setGroupType(data.requested_group_type);
      if (data.requested_ownership_ending_at) {
        setOwnershipUntil(untilIdFor(data.requested_ownership_ending_at, data.created_at));
      }
      if (data.requested_membership_ending_at) {
        setMembershipUntil(untilIdFor(data.requested_membership_ending_at, data.created_at));
      }
      setOwnerUsers(pickByIds(data.requested_grants?.owner_user_ids, data.named_users));
      setOwnerRoles(pickByIds(data.requested_grants?.owner_role_ids, data.named_roles));
      setMemberUsers(pickByIds(data.requested_grants?.member_user_ids, data.named_users));
      setMemberRoles(pickByIds(data.requested_grants?.member_role_ids, data.named_roles));
      setTypesSeeded(true);
    }
  }, [data, typesSeeded]);

  const {data: requestedAppData, isLoading: isAppLoading} = useAppById(
    {pathParams: {appId: requestedAppId ?? ''}},
    {enabled: requestedAppId != null && requestedGroupType === 'app_group'},
  );
  // The lifecycle plugin configured on the target app (null if none).
  const requestPluginId = pluginIdForApp(requestedAppData);

  const [appSeeded, setAppSeeded] = React.useState(false);
  React.useEffect(() => {
    if (!appSeeded && requestedAppData?.name) {
      setAppName(requestedAppData.name);
      setResolvedAppId(requestedAppData.id ?? null);
      setAppSeeded(true);
    }
  }, [requestedAppData, appSeeded]);

  // Reloaded for the resolved app, which is the requested one until the
  // approver picks another; the app search results carry no tags of their own.
  // React Query serves the requested app from cache while the two agree.
  const {data: resolvedAppData} = useAppById(
    {pathParams: {appId: resolvedAppId ?? ''}},
    {enabled: resolvedAppId != null && groupType === 'app_group'},
  );

  // Only an app group inherits an app's tags, so a type the approver has
  // switched away from `app_group` contributes none.
  const inheritedTags = React.useMemo(
    () =>
      groupType === 'app_group'
        ? inheritedAppTags(
            resolvedAppData,
            selectedTags.map((tag) => tag.id),
          )
        : null,
    [groupType, resolvedAppData, selectedTags],
  );

  // The group being tagged does not exist yet, so there is no id to resolve
  // constraints against — only the tags it will be created with. That is what
  // the endpoint's tag mode is for, and it keeps the coalescing on the server
  // here too.
  //
  // An app group carries the app's tags on top of the chosen ones, so both go
  // in: asking about the chosen tags alone reports weaker constraints than
  // creation applies, and the approver is offered durations that
  // `ApproveGroupRequest` then quietly shortens.
  const tagConstraints = useConstraintsForTags([
    ...selectedTags.map((tag) => tag.id),
    ...(inheritedTags?.tags ?? []).map((tag) => tag.id),
  ]);
  const ownershipTimeLimit = tagConstraints.timeLimit(true);
  const membershipTimeLimit = tagConstraints.timeLimit(false);

  const namesMembers = memberUsers.length > 0 || memberRoles.length > 0;
  const rolesBlocked = groupType === 'role_group' && (ownerRoles.length > 0 || memberRoles.length > 0);

  const departed = {
    ownerUsers: departedIds(groupRequest.requested_grants?.owner_user_ids, groupRequest.named_users).length,
    ownerRoles: departedIds(groupRequest.requested_grants?.owner_role_ids, groupRequest.named_roles).length,
    memberUsers: departedIds(groupRequest.requested_grants?.member_user_ids, groupRequest.named_users).length,
    memberRoles: departedIds(groupRequest.requested_grants?.member_role_ids, groupRequest.named_roles).length,
  };
  const departedPlaces = [
    {where: 'Owners', count: principalsTouched.owners ? 0 : departed.ownerUsers + departed.ownerRoles},
    {where: 'Members', count: principalsTouched.members ? 0 : departed.memberUsers + departed.memberRoles},
  ];
  const departedBlocked = departedPlaces.some((place) => place.count > 0);
  const ownersCleared = principalsTouched.owners && ownerUsers.length + ownerRoles.length === 0;

  const isAppOwner = React.useMemo<boolean>(() => {
    if (admin || ownRequest || requestedGroupType !== 'app_group' || !requestedAppId) {
      return false;
    }
    // Ownership is computed from the current user's own ownership grants, not
    // the app payload (which no longer inlines its owner groups' members).
    return isAppOwnerGroupOwner(currentUser, requestedAppId);
  }, [admin, ownRequest, requestedGroupType, requestedAppId, currentUser]);

  const {data: ownedAppsData} = useApps({queryParams: {page: 1, size: 100, q: ''}}, {enabled: isAppOwner});

  const ownedAppIds = React.useMemo<Set<string>>(() => {
    const ids = new Set<string>();
    for (const app of ownedAppsData?.items ?? []) {
      if (app.id && isAppOwnerGroupOwner(currentUser, app.id)) {
        ids.add(app.id);
      }
    }
    if (isAppOwner && requestedAppId) {
      ids.add(requestedAppId);
    }
    return ids;
  }, [ownedAppsData, currentUser, isAppOwner, requestedAppId]);

  const canApprove = (admin || isAppOwner) && !ownRequest;
  const canResolve = canApprove || ownRequest;

  const {data: reviewers} = useGroupRequestReviewers(
    {pathParams: {groupRequestId: groupRequest.id}},
    {enabled: groupRequest.status == 'PENDING' && !canApprove},
  );

  const {data: appSearchData} = useApps({
    queryParams: {page: 1, size: 10, q: appSearchInput},
  });

  const appSearchOptions = React.useMemo<AppDetail[]>(() => {
    const results = appSearchData?.items ?? [];
    if (isAppOwner) {
      return results.filter((app: AppDetail) => app.id != null && ownedAppIds.has(app.id));
    }
    return results;
  }, [appSearchData, isAppOwner, ownedAppIds]);

  const {data: tagSearchData} = useTags({
    queryParams: {page: 1, size: 10, q: tagSearchInput},
  });
  const tagSearchOptions = tagSearchData?.items ?? [];

  const requested = useTagsByIds(requestedTagNames);
  const requestedTags = requested.tags;
  const [tagsSeeded, setTagsSeeded] = React.useState(false);
  React.useEffect(() => {
    // Seeded only once every id has settled, so a request naming several tags
    // cannot be seeded from the subset that happened to answer first.
    if (!tagsSeeded && requestedTagNames.length > 0 && requested.settled) {
      setSelectedTags(requestedTags);
      setTagsSeeded(true);
    }
  }, [requested.settled, requestedTags, tagsSeeded, requestedTagNames.length]);

  const resolvedTagIds = React.useMemo(
    () =>
      Array.isArray(groupRequest.resolved_group_tags) && groupRequest.resolved_group_tags.length > 0
        ? groupRequest.resolved_group_tags
        : [],
    [groupRequest.resolved_group_tags],
  );
  // Only an approved request has resolved tags to show.
  const resolvedTags = useTagsByIds(groupRequest.status === 'APPROVED' ? resolvedTagIds : []).tags;

  const complete = (completedRequest: GroupRequestDetail | undefined, error: GroupRequestByIdPutError | null) => {
    setSubmitting(false);
    if (error != null) {
      setRequestError(requestErrorMessage(error));
    } else {
      void navigate(0);
    }
  };

  const putResolveRequest = useGroupRequestByIdPut({
    onSettled: complete,
  });

  const approvedDetails = React.useMemo(() => {
    if (groupRequest.status !== 'APPROVED') return [];

    const safeRequestedTagNames = Array.isArray(requestedTagNames) ? requestedTagNames : [];
    const safeResolvedTagIds = Array.isArray(resolvedTagIds) ? resolvedTagIds : [];
    const requestedTagsSet = new Set(safeRequestedTagNames);
    const resolvedTagsSet = new Set(safeResolvedTagIds);

    const tagsChanged =
      resolvedTagIds.length > 0 &&
      (resolvedTagsSet.size !== requestedTagsSet.size ||
        safeResolvedTagIds.some((id) => !requestedTagsSet.has(id)) ||
        safeRequestedTagNames.some((id) => !resolvedTagsSet.has(id)));

    type ApprovedField =
      | {kind: 'text'; label: string; value: string; changed: boolean; from?: string}
      | {kind: 'tags'; label: string; resolvedTags: TagListItem[]; changed: boolean; requestedTagNames: string[]}
      | {
          kind: 'principals';
          label: string;
          users: OktaUserSummary[];
          roles: RoleOption[];
          changed: boolean;
          fromUsers: OktaUserSummary[];
          fromRoles: RoleOption[];
        };

    // Compared as durations, since the resolved end date counts from approval.
    const endingChanged = (requested: string | null, resolved: string | null) => {
      if (!resolved && !requested) {
        return false;
      } else if (!resolved || !requested) {
        return true;
      }
      const requestedDelta = Math.round(dayjs(requested).diff(dayjs(groupRequest.created_at), 'second') / 100) * 100;
      const resolvedDelta = Math.round(dayjs(resolved).diff(dayjs(groupRequest.resolved_at), 'second') / 100) * 100;
      return requestedDelta !== resolvedDelta;
    };
    const endingLabel = (endingAt: string | null) =>
      endingAt ? dayjs(endingAt).startOf('second').fromNow() : 'Indefinite';

    const resolvedOwnership = groupRequest.resolved_ownership_ending_at || null;
    const requestedOwnership = groupRequest.requested_ownership_ending_at || null;
    const ownershipChanged = endingChanged(requestedOwnership, resolvedOwnership);
    const resolvedMembership = groupRequest.resolved_membership_ending_at || null;
    const requestedMembership = groupRequest.requested_membership_ending_at || null;

    const principalsField = (
      label: string,
      requestedUserIds: string[] | undefined,
      requestedRoleIds: string[] | undefined,
      resolvedUserIds: string[] | undefined,
      resolvedRoleIds: string[] | undefined,
    ): ApprovedField => ({
      kind: 'principals',
      label,
      users: pickByIds(resolvedUserIds, groupRequest.named_users),
      roles: pickByIds(resolvedRoleIds, groupRequest.named_roles),
      changed:
        !sameIds(requestedUserIds ?? [], resolvedUserIds ?? []) ||
        !sameIds(requestedRoleIds ?? [], resolvedRoleIds ?? []),
      fromUsers: pickByIds(requestedUserIds, groupRequest.named_users),
      fromRoles: pickByIds(requestedRoleIds, groupRequest.named_roles),
    });
    const ownersField = principalsField(
      'Owners',
      groupRequest.requested_grants?.owner_user_ids,
      groupRequest.requested_grants?.owner_role_ids,
      groupRequest.resolved_grants?.owner_user_ids,
      groupRequest.resolved_grants?.owner_role_ids,
    );
    const membersField = principalsField(
      'Members',
      groupRequest.requested_grants?.member_user_ids,
      groupRequest.requested_grants?.member_role_ids,
      groupRequest.resolved_grants?.member_user_ids,
      groupRequest.resolved_grants?.member_role_ids,
    );
    const anyMembers =
      (groupRequest.requested_grants?.member_user_ids ?? []).length > 0 ||
      (groupRequest.requested_grants?.member_role_ids ?? []).length > 0 ||
      (groupRequest.resolved_grants?.member_user_ids ?? []).length > 0 ||
      (groupRequest.resolved_grants?.member_role_ids ?? []).length > 0;

    const fields: ApprovedField[] = [
      {
        kind: 'text',
        label: 'Name',
        value: (groupRequest.resolved_group_name || groupRequest.requested_group_name) ?? '—',
        changed:
          !!groupRequest.resolved_group_name && groupRequest.resolved_group_name !== groupRequest.requested_group_name,
        from: groupRequest.requested_group_name ?? '—',
      },
      {
        kind: 'text',
        label: 'Type',
        value:
          GROUP_TYPE_ID_TO_LABELS[groupRequest.resolved_group_type || requestedGroupType] ??
          groupRequest.resolved_group_type ??
          requestedGroupType,
        changed:
          !!groupRequest.resolved_group_type && groupRequest.resolved_group_type !== groupRequest.requested_group_type,
        from: GROUP_TYPE_ID_TO_LABELS[requestedGroupType] ?? requestedGroupType,
      },
      {
        kind: 'text',
        label: 'Description',
        value: (groupRequest.resolved_group_description || groupRequest.requested_group_description) ?? '—',
        changed:
          !!groupRequest.resolved_group_description &&
          groupRequest.resolved_group_description !== groupRequest.requested_group_description,
        from: groupRequest.requested_group_description ?? '—',
      },
      {
        kind: 'text',
        label: 'Ownership Ending',
        value: endingLabel(resolvedOwnership),
        changed: ownershipChanged,
        from: endingLabel(requestedOwnership),
      },
      ownersField,
      ...(anyMembers
        ? [
            membersField,
            {
              kind: 'text' as const,
              label: 'Membership Ending',
              value: endingLabel(resolvedMembership),
              changed: endingChanged(requestedMembership, resolvedMembership),
              from: endingLabel(requestedMembership),
            },
          ]
        : []),
      ...(groupRequest.access_reason || groupRequest.resolved_access_reason
        ? [
            {
              kind: 'text' as const,
              label: 'Access Justification',
              value: groupRequest.resolved_access_reason || 'None given',
              changed: (groupRequest.resolved_access_reason ?? '') !== (groupRequest.access_reason ?? ''),
              from: groupRequest.access_reason || 'None given',
            },
          ]
        : []),
      {
        kind: 'tags',
        label: 'Tags',
        resolvedTags: resolvedTagIds.length > 0 ? resolvedTags : requestedTags,
        changed: tagsChanged,
        requestedTagNames,
      },
    ];

    return fields;
  }, [groupRequest, resolvedTags, resolvedTagIds, requestedTagNames, requestedGroupType, requestedTags]);

  if (isError) {
    return <NotFound />;
  }

  if (isLoading || (requestedGroupType === 'app_group' && requestedAppId != null && isAppLoading)) {
    return <Loading />;
  }

  const strippedRequestedName = (() => {
    const raw = groupRequest.requested_group_name ?? '';
    if (requestedGroupType === 'role_group' && raw.startsWith(ROLE_GROUP_PREFIX)) {
      return raw.substring(ROLE_GROUP_PREFIX.length);
    }
    if (requestedGroupType === 'app_group' && requestedAppData?.name) {
      const prefix = APP_GROUP_PREFIX + requestedAppData.name + APP_NAME_APP_GROUP_SEPARATOR;
      if (raw.startsWith(prefix)) {
        return raw.substring(prefix.length);
      }
    }
    return raw;
  })();

  const defaultFormValues: ResolveRequestForm = {
    resolved_group_name: strippedRequestedName,
    resolved_group_description: groupRequest.requested_group_description ?? '',
    resolved_group_type: requestedGroupType,
    resolved_app: requestedAppData ?? undefined,
    resolved_ownership_ending_at: untilIdFor(groupRequest.requested_ownership_ending_at, groupRequest.created_at),
    resolved_ownership_ending_at_custom: groupRequest.requested_ownership_ending_at ?? undefined,
    resolved_membership_ending_at: untilIdFor(groupRequest.requested_membership_ending_at, groupRequest.created_at),
    resolved_membership_ending_at_custom: groupRequest.requested_membership_ending_at ?? undefined,
    reason: '',
    access_reason: groupRequest.access_reason ?? '',
  };

  const submit = (responseForm: ResolveRequestForm) => {
    setSubmitting(true);

    let resolvedName = responseForm.resolved_group_name;
    switch (responseForm.resolved_group_type) {
      case 'role_group':
        resolvedName = ROLE_GROUP_PREFIX + resolvedName;
        break;
      case 'app_group':
        resolvedName =
          APP_GROUP_PREFIX + (responseForm.resolved_app?.name ?? appName) + APP_NAME_APP_GROUP_SEPARATOR + resolvedName;
        break;
    }

    const resolveRequest: ResolveGroupRequestBody = {
      approved: approved ?? false,
      resolved_group_name: resolvedName,
      resolved_group_description: responseForm.resolved_group_description,
      resolved_group_type: responseForm.resolved_group_type,
      resolved_app_id:
        responseForm.resolved_group_type === 'app_group' ? (responseForm.resolved_app?.id ?? '') : undefined,
      resolved_group_tags: selectedTags.map((t) => t.id),
      reason: responseForm.reason ?? '',
    };

    if (responseForm.resolved_group_type === 'app_group' && requestPluginId) {
      resolveRequest.resolved_plugin_data = extractRequestedPluginData(responseForm);
    }

    // A changed justification replaces the request's, for grants the approver added or tags that require one.
    if (canApprove && (responseForm.access_reason ?? '') !== (groupRequest.access_reason ?? '')) {
      resolveRequest.access_reason = responseForm.access_reason ?? '';
    }

    // Send grants only when the approver changed them. An untouched picker sends the requested
    // ids, not its seeded copy filtered to what is still active, so the backend checks them itself.
    if (canApprove && (principalsTouched.owners || principalsTouched.members)) {
      const requested = groupRequest.requested_grants;
      const ids = (selected: {id: string}[]) => selected.map((x) => x.id);
      resolveRequest.resolved_grants = {
        owner_user_ids: principalsTouched.owners ? ids(ownerUsers) : (requested?.owner_user_ids ?? []),
        owner_role_ids: principalsTouched.owners ? ids(ownerRoles) : (requested?.owner_role_ids ?? []),
        member_user_ids: principalsTouched.members ? ids(memberUsers) : (requested?.member_user_ids ?? []),
        member_role_ids: principalsTouched.members ? ids(memberRoles) : (requested?.member_role_ids ?? []),
      };
    }

    switch (responseForm.resolved_ownership_ending_at) {
      case 'indefinite':
        // Null approves indefinitely; sending nothing would keep a requested end date.
        if (groupRequest.requested_ownership_ending_at) {
          resolveRequest.resolved_ownership_ending_at = null;
        }
        break;
      case undefined:
        break;
      case 'custom':
        if (responseForm.resolved_ownership_ending_at_custom) {
          resolveRequest.resolved_ownership_ending_at = dayjs(
            responseForm.resolved_ownership_ending_at_custom,
          ).toISOString();
        }
        break;
      default:
        resolveRequest.resolved_ownership_ending_at = dayjs()
          .add(parseInt(responseForm.resolved_ownership_ending_at, 10), 'seconds')
          .toISOString();
        break;
    }

    if (namesMembers) {
      switch (responseForm.resolved_membership_ending_at) {
        case 'indefinite':
          if (groupRequest.requested_membership_ending_at) {
            resolveRequest.resolved_membership_ending_at = null;
          }
          break;
        case undefined:
          break;
        case 'custom':
          if (responseForm.resolved_membership_ending_at_custom) {
            resolveRequest.resolved_membership_ending_at = dayjs(
              responseForm.resolved_membership_ending_at_custom,
            ).toISOString();
          }
          break;
        default:
          resolveRequest.resolved_membership_ending_at = dayjs()
            .add(parseInt(responseForm.resolved_membership_ending_at, 10), 'seconds')
            .toISOString();
          break;
      }
    }

    putResolveRequest.mutate({
      body: resolveRequest,
      pathParams: {groupRequestId: groupRequest.id},
    });
  };

  const requesterName = displayUserName(groupRequest.requester);
  const requestedOwners = {
    users: pickByIds(groupRequest.requested_grants?.owner_user_ids, groupRequest.named_users),
    roles: pickByIds(groupRequest.requested_grants?.owner_role_ids, groupRequest.named_roles),
  };
  const requestedMembers = {
    users: pickByIds(groupRequest.requested_grants?.member_user_ids, groupRequest.named_users),
    roles: pickByIds(groupRequest.requested_grants?.member_role_ids, groupRequest.named_roles),
  };
  const requestedGroupName = groupRequest.requested_group_name ?? 'Unknown Group';
  const titleGroupName =
    groupRequest.status === 'APPROVED' && groupRequest.resolved_group_name
      ? groupRequest.resolved_group_name
      : requestedGroupName;

  return (
    <React.Fragment>
      <ChangeTitle title={`Group Request: ${requesterName} — ${titleGroupName}`} />
      <Container maxWidth="lg" sx={{mt: 4, mb: 4}}>
        <Grid container spacing={3}>
          <Grid
            size={{
              xs: 12,
              md: 5,
              lg: 3,
            }}>
            <Paper
              sx={{
                p: 2,
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                justifyContent: 'center',
                height: 240,
              }}>
              <Avatar
                alt={groupRequest.status}
                sx={{
                  bgcolor:
                    groupRequest.status == 'PENDING'
                      ? 'primary.main'
                      : groupRequest.status == 'APPROVED'
                        ? 'success.main'
                        : 'error.main',
                  width: 220,
                  height: 220,
                }}
                variant="rounded">
                {groupRequest.status == 'PENDING' ? (
                  <PendingIcon sx={{width: 220, height: 220}} />
                ) : groupRequest.status == 'APPROVED' ? (
                  <ApprovedIcon sx={{width: 220, height: 220}} />
                ) : (
                  <RejectedIcon sx={{width: 220, height: 220}} />
                )}
              </Avatar>
            </Paper>
          </Grid>
          <Grid
            size={{
              xs: 12,
              md: 7,
              lg: 9,
            }}>
            <Paper
              sx={{
                p: 2,
                height: 240,
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'center',
              }}>
              <Grid container>
                <Grid sx={{textAlign: 'center', wordBreak: 'break-word'}} size={8}>
                  <Typography variant="h4">
                    {(groupRequest.requester?.deleted_at ?? null) != null ? (
                      <Link
                        to={`/users/${groupRequest.requester?.id ?? ''}`}
                        sx={{textDecoration: 'line-through', color: 'inherit', fontWeight: 500}}
                        component={RouterLink}>
                        {requesterName}
                      </Link>
                    ) : (
                      <Link
                        to={`/users/${groupRequest.requester?.email.toLowerCase() ?? ''}`}
                        sx={{textDecoration: 'none', color: 'inherit', fontWeight: 500}}
                        component={RouterLink}>
                        {requesterName}
                      </Link>
                    )}
                  </Typography>
                  <Typography variant="h5">
                    {groupRequest.status == 'PENDING' ? 'is requesting' : 'requested'} the creation of
                  </Typography>
                  <Typography variant="h4" sx={{fontWeight: 500}}>
                    {groupRequest.status == 'APPROVED' ? (
                      <Link
                        to={`/groups/${titleGroupName}`}
                        sx={{textDecoration: 'none', color: 'inherit', fontWeight: 500}}
                        component={RouterLink}>
                        {titleGroupName}
                      </Link>
                    ) : (
                      requestedGroupName
                    )}
                  </Typography>
                </Grid>
                <Divider orientation="vertical" flexItem sx={{mr: '-1px'}} />
                <Grid
                  sx={{display: 'flex', flexDirection: 'column', justifyContent: 'center', textAlign: 'center'}}
                  size={4}>
                  <Typography variant="h6">Status</Typography>
                  <Typography variant="h4">
                    <b>{groupRequest.status}</b>
                  </Typography>
                </Grid>
              </Grid>
            </Paper>
          </Grid>
          <Grid size={12}>
            <Timeline sx={{[`& .${timelineOppositeContentClasses.root}`]: {flex: 0.1}}}>
              <TimelineItem>
                <TimelineOppositeContent sx={{m: 'auto 0'}} align="right">
                  <span title={groupRequest.created_at ?? undefined}>
                    {dayjs(groupRequest.created_at).startOf('second').fromNow()}
                  </span>
                </TimelineOppositeContent>
                <TimelineSeparator>
                  <TimelineConnector />
                  <TimelineDot color="primary">
                    <GroupRequestIcon />
                  </TimelineDot>
                  <TimelineConnector />
                </TimelineSeparator>
                <TimelineContent>
                  <Paper sx={{p: 2, my: 1}}>
                    <Typography variant="body1">
                      {(groupRequest.requester?.deleted_at ?? null) != null ? (
                        <Link
                          to={`/users/${groupRequest.requester?.id}`}
                          sx={{textDecoration: 'line-through', color: 'inherit'}}
                          component={RouterLink}>
                          <b>{groupRequest.requester?.email.toLowerCase()}</b>
                        </Link>
                      ) : (
                        <Link
                          to={`/users/${groupRequest.requester?.email.toLowerCase()}`}
                          sx={{textDecoration: 'none', color: 'inherit'}}
                          component={RouterLink}>
                          <b>{groupRequest.requester?.email.toLowerCase()}</b>
                        </Link>
                      )}
                      {groupRequest.status == 'PENDING' ? ' is requesting ' : ' requested '}
                      {'the creation of group '}
                      {groupRequest.status == 'APPROVED' ? (
                        <Link
                          to={`/groups/${requestedGroupName}`}
                          sx={{textDecoration: 'none', color: 'inherit', fontWeight: 500}}
                          component={RouterLink}>
                          <b>{requestedGroupName}</b>
                        </Link>
                      ) : (
                        <b>{requestedGroupName}</b>
                      )}
                    </Typography>
                    <Typography variant="body2" sx={{pt: 1}}>
                      <b>Reason:</b> {groupRequest.request_reason ? groupRequest.request_reason : 'No reason given'}
                    </Typography>
                    {groupRequest.access_reason ? (
                      <Typography variant="body2" sx={{pt: 1}}>
                        <b>Access justification:</b> {groupRequest.access_reason}
                      </Typography>
                    ) : null}
                  </Paper>
                  <Paper sx={{p: 2, mt: 1, mb: 0}}>
                    <Typography variant="h6" gutterBottom>
                      Requested Details
                    </Typography>
                    <Grid container spacing={1}>
                      <Grid size={12}>
                        <Typography variant="body2">
                          <b>Name:</b> {groupRequest.requested_group_name ?? '—'}
                        </Typography>
                      </Grid>
                      <Grid size={12}>
                        <Typography variant="body2">
                          <b>Type:</b> {GROUP_TYPE_ID_TO_LABELS[requestedGroupType] ?? requestedGroupType}
                        </Typography>
                      </Grid>
                      {requestedAppData && (
                        <Grid
                          size={{
                            xs: 12,
                            sm: 6,
                          }}>
                          <Typography variant="body2">
                            <b>App:</b> {requestedAppData.name}
                          </Typography>
                        </Grid>
                      )}
                      <Grid size={12}>
                        <Typography variant="body2">
                          <b>Description:</b> {groupRequest.requested_group_description ?? '—'}
                        </Typography>
                      </Grid>
                      {groupRequest.requested_ownership_ending_at && (
                        <Grid
                          size={{
                            xs: 12,
                            sm: 6,
                          }}>
                          <Typography variant="body2">
                            <b>Ownership Ending:</b>{' '}
                            {dayjs(groupRequest.requested_ownership_ending_at).startOf('second').fromNow()}
                          </Typography>
                        </Grid>
                      )}
                      {requestedMembers.users.length + requestedMembers.roles.length > 0 &&
                        groupRequest.requested_membership_ending_at && (
                          <Grid
                            size={{
                              xs: 12,
                              sm: 6,
                            }}>
                            <Typography variant="body2">
                              <b>Membership Ending:</b>{' '}
                              {dayjs(groupRequest.requested_membership_ending_at).startOf('second').fromNow()}
                            </Typography>
                          </Grid>
                        )}
                      {requestedOwners.users.length +
                        requestedOwners.roles.length +
                        departed.ownerUsers +
                        departed.ownerRoles >
                        0 && (
                        <Grid size={12}>
                          <Stack direction="row" spacing={1} sx={{flexWrap: 'wrap', alignItems: 'center'}}>
                            <Typography variant="body2">
                              <b>Owners:</b>
                            </Typography>
                            <PrincipalChips users={requestedOwners.users} roles={requestedOwners.roles} />
                            {departed.ownerUsers + departed.ownerRoles > 0 && (
                              <Typography variant="body2" sx={{color: 'text.secondary'}}>
                                {departedLabel(departed.ownerUsers, departed.ownerRoles)}
                              </Typography>
                            )}
                          </Stack>
                        </Grid>
                      )}
                      {requestedMembers.users.length +
                        requestedMembers.roles.length +
                        departed.memberUsers +
                        departed.memberRoles >
                        0 && (
                        <Grid size={12}>
                          <Stack direction="row" spacing={1} sx={{flexWrap: 'wrap', alignItems: 'center'}}>
                            <Typography variant="body2">
                              <b>Members:</b>
                            </Typography>
                            <PrincipalChips users={requestedMembers.users} roles={requestedMembers.roles} />
                            {departed.memberUsers + departed.memberRoles > 0 && (
                              <Typography variant="body2" sx={{color: 'text.secondary'}}>
                                {departedLabel(departed.memberUsers, departed.memberRoles)}
                              </Typography>
                            )}
                          </Stack>
                        </Grid>
                      )}
                      {requestedTagNames.length > 0 && (
                        <Grid size={12}>
                          <Stack
                            direction="row"
                            spacing={1}
                            sx={{
                              flexWrap: 'wrap',
                              alignItems: 'center',
                            }}>
                            <Typography variant="body2">
                              <b>Tags:</b>
                            </Typography>
                            {requestedTags.map((tag) => (
                              <Chip key={tag.id} label={tag.name} size="small" />
                            ))}
                          </Stack>
                        </Grid>
                      )}
                      {requestPluginId && (
                        <Grid size={12}>
                          <PluginConfigDisplay
                            label="Plugin Configuration"
                            pluginId={requestPluginId}
                            configuration={
                              pluginDataEntry(groupRequest.requested_plugin_data, requestPluginId)?.configuration ?? {}
                            }
                          />
                        </Grid>
                      )}
                    </Grid>
                  </Paper>
                </TimelineContent>
              </TimelineItem>
              <TimelineItem>
                <TimelineOppositeContent sx={{m: 'auto 0'}} align="right">
                  {groupRequest.resolved_at != null ? (
                    <span title={groupRequest.resolved_at}>
                      {dayjs(groupRequest.resolved_at).startOf('second').fromNow()}
                    </span>
                  ) : null}
                </TimelineOppositeContent>
                <TimelineSeparator>
                  <TimelineConnector />
                  {groupRequest.status == 'PENDING' ? (
                    <TimelineDot color="primary">
                      <PendingIcon />
                    </TimelineDot>
                  ) : groupRequest.status == 'APPROVED' ? (
                    <TimelineDot color="success">
                      <ApprovedIcon />
                    </TimelineDot>
                  ) : (
                    <TimelineDot color="error">
                      <RejectedIcon />
                    </TimelineDot>
                  )}
                  <TimelineConnector />
                </TimelineSeparator>
                <TimelineContent>
                  {groupRequest.status == 'PENDING' ? (
                    canResolve ? (
                      <Box sx={{my: 2}}>
                        <Paper sx={{p: 2}}>
                          <Typography variant="body1">
                            {ownRequest ? (
                              <>
                                Request is <b>pending</b>. You may withdraw your request by rejecting it below.
                              </>
                            ) : (
                              <>
                                Request is <b>pending</b>. Review and adjust the group details below, then approve or
                                reject.
                              </>
                            )}
                          </Typography>
                        </Paper>
                        <Paper sx={{p: 2, mt: 1}}>
                          <FormContainer<ResolveRequestForm>
                            defaultValues={defaultFormValues}
                            onSuccess={(formData) => submit(formData)}>
                            {requestError != '' ? (
                              <Alert severity="error" sx={{my: 1}}>
                                {requestError}
                              </Alert>
                            ) : null}
                            <ConstraintsUnavailableAlert constraints={tagConstraints} action="approval" />
                            {canApprove && (
                              <DepartedPrincipalsWarning
                                places={departedPlaces}
                                hint="Edit those pickers to approve without them, or reject the request."
                              />
                            )}
                            {canApprove && (
                              <>
                                <Typography variant="h6" sx={{mb: 1}}>
                                  Group Details
                                </Typography>
                                <Grid
                                  container
                                  spacing={2}
                                  sx={{
                                    alignItems: 'center',
                                  }}>
                                  <Grid size={6}>
                                    <FormControl size="small" margin="normal" fullWidth>
                                      <SelectElement
                                        label="Type"
                                        name="resolved_group_type"
                                        options={GROUP_TYPE_OPTIONS}
                                        onChange={(value: string) => {
                                          setGroupType(value);
                                          setAppName('');
                                          setResolvedAppId(null);
                                        }}
                                        required
                                        // `readOnly`, not `disabled`: react-hook-form omits a
                                        // disabled field from the submitted data, and rhf-mui
                                        // forwards `SelectElement`'s `disabled` into
                                        // `useController`. `submit` derives the resolved group
                                        // name and app id from this type, so dropping it resolves
                                        // the request to an unprefixed, app-less group.
                                        slotProps={{select: {readOnly: !admin}}}
                                      />
                                    </FormControl>
                                  </Grid>
                                  {groupType == 'app_group' ? (
                                    <Grid size={6}>
                                      <FormControl margin="normal" fullWidth required>
                                        <AutocompleteElement<(typeof appSearchOptions)[number]>
                                          label="App"
                                          name="resolved_app"
                                          options={appSearchOptions}
                                          required
                                          // Show the app the form holds. rhf-mui otherwise displays the entry of
                                          // `options` matching the form value, and `options` is a search this field's
                                          // input drives: the requested app can fall past the first page and render
                                          // blank, and an in-flight search empties it, resetting the input mid-typing.
                                          transform={{input: (app?: AppDetail | null) => app ?? null}}
                                          autocompleteProps={{
                                            getOptionLabel: (option: AppDetail) => option.name,
                                            isOptionEqualToValue: (option: AppDetail, value: AppDetail) =>
                                              option.id == value?.id,
                                            onInputChange: (_event: React.SyntheticEvent, newInputValue: string) =>
                                              setAppSearchInput(newInputValue),
                                            onChange: (_event: React.SyntheticEvent, value: AppDetail | null) => {
                                              setAppName(value?.name ?? '');
                                              setResolvedAppId(value?.id ?? null);
                                            },
                                            // `readOnly`, not `disabled`: react-hook-form clears a disabled field's value, and
                                            // rhf-mui forwards `autocompleteProps.disabled` into `useController`, so disabling
                                            // this would drop the app from the submitted form.
                                            readOnly: !admin,
                                          }}
                                        />
                                      </FormControl>
                                    </Grid>
                                  ) : null}
                                </Grid>
                                <FormControl margin="normal" fullWidth>
                                  <Box sx={{display: 'flex', flexDirection: 'row', alignItems: 'center'}}>
                                    {groupType == 'app_group' || groupType == 'role_group' ? (
                                      <Box sx={{mx: 1}}>
                                        <Typography noWrap variant="h6">
                                          {groupType == 'role_group'
                                            ? ROLE_GROUP_PREFIX
                                            : APP_GROUP_PREFIX +
                                              (appName == '' ? '<AppDetail>' : appName) +
                                              APP_NAME_APP_GROUP_SEPARATOR}
                                        </Typography>
                                      </Box>
                                    ) : null}
                                    <TextFieldElement
                                      fullWidth
                                      label="Name"
                                      name="resolved_group_name"
                                      variant="outlined"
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
                                        if (error?.message != '') return error?.message ?? '';
                                        if (error.type == 'maxLength')
                                          return 'Name can be at most 255 characters in length';
                                        if (error.type == 'pattern')
                                          return (
                                            accessConfig.NAME_VALIDATION_ERROR +
                                            ' Regex to match: ' +
                                            accessConfig.NAME_VALIDATION_PATTERN
                                          );
                                        return '';
                                      }}
                                      required
                                    />
                                  </Box>
                                </FormControl>
                                <FormControl margin="normal" fullWidth>
                                  <TextFieldElement
                                    label="Description"
                                    name="resolved_group_description"
                                    multiline
                                    rows={4}
                                    rules={{maxLength: 1024}}
                                    parseError={(error) => {
                                      if (error?.message != '') return error?.message ?? '';
                                      if (error.type == 'maxLength')
                                        return 'Description can be at most 1024 characters in length';
                                      return '';
                                    }}
                                  />
                                </FormControl>
                                {/* Top-aligned, not centred: the Tags column grows when the
                                    app contributes tags of its own, and centring would drop the
                                    duration field below the field beside it. */}
                                <Grid
                                  container
                                  columnSpacing={2}
                                  rowSpacing={0}
                                  sx={{
                                    alignItems: 'flex-start',
                                  }}>
                                  {ownershipTimeLimit != null && (
                                    <Grid size={12}>
                                      <Typography
                                        variant="subtitle2"
                                        sx={{
                                          color: 'text.accent',
                                          pt: 1,
                                        }}>
                                        {'Ownership is limited to ' +
                                          timeLimitLabel(ownershipTimeLimit) +
                                          ' by a tag constraint.'}
                                      </Typography>
                                    </Grid>
                                  )}
                                  <Grid size={6}>
                                    <AccessEndingField
                                      name="resolved_ownership_ending_at"
                                      label="Ownership Ending At"
                                      timeLimit={ownershipTimeLimit}
                                      constraintsBlocked={tagConstraints.blocked}
                                      setUntil={setOwnershipUntil}
                                    />
                                  </Grid>
                                  <Grid size={6}>
                                    <FormControl margin="normal" fullWidth>
                                      <TagsField
                                        options={tagSearchOptions}
                                        selected={selectedTags}
                                        inherited={inheritedTags}
                                        onSelectedChange={setSelectedTags}
                                        onSearchChange={setTagSearchInput}
                                      />
                                    </FormControl>
                                  </Grid>
                                </Grid>
                                <Grid>
                                  {ownershipUntil == 'custom' ? (
                                    <Grid sx={{pr: 1}} size={6}>
                                      <FormControl margin="normal" fullWidth>
                                        <DatePickerElement
                                          label="Custom End Date"
                                          name="resolved_ownership_ending_at_custom"
                                          shouldDisableDate={(date: Dayjs) => date.isSameOrBefore(dayjs(), 'day')}
                                          maxDate={
                                            ownershipTimeLimit ? dayjs().add(ownershipTimeLimit, 'second') : undefined
                                          }
                                        />
                                      </FormControl>
                                    </Grid>
                                  ) : null}
                                </Grid>
                                <PrincipalsField
                                  label="Owners"
                                  users={ownerUsers}
                                  roles={ownerRoles}
                                  onUsersChange={touch('owners', setOwnerUsers)}
                                  onRolesChange={touch('owners', setOwnerRoles)}
                                  rolesDisallowed={groupType === 'role_group'}
                                  helperText={
                                    ownerUsers.length === 0 && ownerRoles.length === 0
                                      ? 'No owners will be added to the group.'
                                      : undefined
                                  }
                                />
                                <PrincipalsField
                                  label="Members"
                                  users={memberUsers}
                                  roles={memberRoles}
                                  onUsersChange={touch('members', setMemberUsers)}
                                  onRolesChange={touch('members', setMemberRoles)}
                                  rolesDisallowed={groupType === 'role_group'}
                                />
                                {namesMembers && (
                                  <Grid
                                    container
                                    columnSpacing={2}
                                    rowSpacing={0}
                                    sx={{
                                      alignItems: 'flex-start',
                                    }}>
                                    {membershipTimeLimit != null && (
                                      <Grid size={12}>
                                        <Typography
                                          variant="subtitle2"
                                          sx={{
                                            color: 'text.accent',
                                            pt: 1,
                                          }}>
                                          {'Membership is limited to ' +
                                            timeLimitLabel(membershipTimeLimit) +
                                            ' by a tag constraint.'}
                                        </Typography>
                                      </Grid>
                                    )}
                                    <Grid size={6}>
                                      <AccessEndingField
                                        name="resolved_membership_ending_at"
                                        label="Membership Ending At"
                                        timeLimit={membershipTimeLimit}
                                        constraintsBlocked={tagConstraints.blocked}
                                        setUntil={setMembershipUntil}
                                      />
                                    </Grid>
                                    <Grid size={6}>
                                      {membershipUntil == 'custom' ? (
                                        <FormControl margin="normal" fullWidth>
                                          <DatePickerElement
                                            label="Custom Membership End Date"
                                            name="resolved_membership_ending_at_custom"
                                            shouldDisableDate={(date: Dayjs) => date.isSameOrBefore(dayjs(), 'day')}
                                            maxDate={
                                              membershipTimeLimit
                                                ? dayjs().add(membershipTimeLimit, 'second')
                                                : undefined
                                            }
                                          />
                                        </FormControl>
                                      ) : null}
                                    </Grid>
                                  </Grid>
                                )}
                                {requestPluginId && (
                                  <AppGroupLifecyclePluginConfigurationForm
                                    entityType="group"
                                    selectedPluginId={requestPluginId}
                                    currentConfig={
                                      pluginDataEntry(groupRequest.requested_plugin_data, requestPluginId)
                                        ?.configuration ?? {}
                                    }
                                  />
                                )}
                                <FormControl margin="normal" fullWidth>
                                  <TextFieldElement
                                    label="Why do the owners and members need this access?"
                                    name="access_reason"
                                    multiline
                                    rows={2}
                                    rules={{maxLength: 1024}}
                                    helperText="Recorded as each grant's reason. Edit it if you change who is granted access."
                                    parseError={(error) => {
                                      if (error?.message != '') return error?.message ?? '';
                                      if (error.type == 'maxLength')
                                        return 'Justification can be at most 1024 characters in length';
                                      return '';
                                    }}
                                  />
                                </FormControl>
                                <Divider sx={{my: 2}} />
                              </>
                            )}

                            <FormControl margin="normal" fullWidth>
                              <TextFieldElement
                                label={
                                  ownRequest
                                    ? 'Why? (provide a reason)'
                                    : 'Why is this group creation approved or rejected? (provide a reason)'
                                }
                                name="reason"
                                multiline
                                rows={4}
                                rules={{maxLength: 1024}}
                                parseError={(error) => {
                                  if (error?.message != '') return error?.message ?? '';
                                  if (error.type == 'maxLength')
                                    return 'Reason can be at most 1024 characters in length';
                                  return '';
                                }}
                              />
                            </FormControl>
                            <FormControl margin="normal" style={{flexDirection: 'row'}}>
                              {canApprove && (
                                <Button
                                  variant="contained"
                                  color="success"
                                  size="large"
                                  type="submit"
                                  startIcon={<ApprovedIcon />}
                                  sx={{mx: 2}}
                                  disabled={
                                    submitting ||
                                    tagConstraints.blocked ||
                                    rolesBlocked ||
                                    departedBlocked ||
                                    ownersCleared
                                  }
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
                                sx={{mx: 2}}
                                disabled={submitting}
                                onClick={() => setApproved(false)}>
                                {'Reject'}
                              </Button>
                              {submitting ? <CircularProgress sx={{mx: 2}} size={40} /> : null}
                            </FormControl>
                          </FormContainer>
                        </Paper>
                        {ownRequest ? (
                          <RequestReviewers
                            reviewers={reviewers}
                            groupName={groupRequest.requested_group_name}
                            appName={requestedAppData?.name}
                          />
                        ) : null}
                      </Box>
                    ) : (
                      <RequestReviewers
                        reviewers={reviewers}
                        groupName={groupRequest.requested_group_name}
                        appName={requestedAppData?.name}
                      />
                    )
                  ) : (
                    <Paper sx={{p: 2, my: 2}}>
                      <Typography variant="body1">
                        {groupRequest.resolver == null ? (
                          <b>Access</b>
                        ) : (
                          <Link
                            to={`/users/${groupRequest.resolver?.email.toLowerCase()}`}
                            sx={{textDecoration: 'none', color: 'inherit'}}
                            component={RouterLink}>
                            <b>{groupRequest.resolver?.email.toLowerCase()}</b>
                          </Link>
                        )}
                        {groupRequest.status == 'APPROVED' ? (
                          <>
                            {' approved the request and created group '}
                            <Link
                              to={`/groups/${groupRequest.resolved_group_name ?? requestedGroupName}`}
                              sx={{textDecoration: 'none', color: 'inherit'}}
                              component={RouterLink}>
                              <b>{groupRequest.resolved_group_name ?? requestedGroupName}</b>
                            </Link>
                            {'.'}
                          </>
                        ) : (
                          ' rejected the request.'
                        )}
                      </Typography>
                      <Typography variant="body2" sx={{py: 1}}>
                        <b>Reason:</b>{' '}
                        {groupRequest.resolution_reason ? groupRequest.resolution_reason : 'No reason given'}
                      </Typography>
                      {groupRequest.status === 'APPROVED' && approvedDetails.length > 0 && (
                        <Box sx={{mt: 1}}>
                          <Typography variant="body1" sx={{mb: 0.5}}>
                            <b>Approved Details:</b>
                          </Typography>
                          <Grid container spacing={0.5} sx={{pl: 2}}>
                            {approvedDetails.map((field) => {
                              if (field.kind === 'tags') {
                                if (field.resolvedTags.length === 0 && field.requestedTagNames.length === 0) {
                                  return null;
                                }
                                return (
                                  <Grid key="tags" size={12}>
                                    <Stack
                                      direction="row"
                                      spacing={1}
                                      sx={{
                                        flexWrap: 'wrap',
                                        alignItems: 'center',
                                      }}>
                                      <Typography variant="body2">
                                        <b>Tags:</b>
                                      </Typography>
                                      {field.changed && (
                                        <>
                                          {requestedTags.map((tag) => (
                                            <Chip
                                              key={tag.id}
                                              label={tag.name}
                                              size="small"
                                              sx={{textDecoration: 'line-through', opacity: 0.6}}
                                            />
                                          ))}
                                          <Typography variant="body2">{'→'}</Typography>
                                        </>
                                      )}
                                      {field.resolvedTags.length > 0 ? (
                                        field.resolvedTags.map((tag) => (
                                          <Chip key={tag.id} label={tag.name} size="small" />
                                        ))
                                      ) : (
                                        <Typography variant="body2">None</Typography>
                                      )}
                                    </Stack>
                                  </Grid>
                                );
                              }
                              if (field.kind === 'principals') {
                                return (
                                  <Grid key={field.label} size={12}>
                                    <Stack direction="row" spacing={1} sx={{flexWrap: 'wrap', alignItems: 'center'}}>
                                      <Typography variant="body2">
                                        <b>{field.label}:</b>
                                      </Typography>
                                      {field.changed && (
                                        <>
                                          <PrincipalChips users={field.fromUsers} roles={field.fromRoles} struck />
                                          <Typography variant="body2">{'→'}</Typography>
                                        </>
                                      )}
                                      {field.users.length + field.roles.length > 0 ? (
                                        <PrincipalChips users={field.users} roles={field.roles} />
                                      ) : (
                                        <Typography variant="body2">None</Typography>
                                      )}
                                    </Stack>
                                  </Grid>
                                );
                              }
                              return (
                                <Grid key={field.label} size={12}>
                                  <Typography variant="body2">
                                    <b>{field.label}:</b>{' '}
                                    {field.changed ? (
                                      <>
                                        <span style={{textDecoration: 'line-through'}}>{field.from}</span>
                                        {' → '}
                                        {field.value}
                                      </>
                                    ) : (
                                      field.value
                                    )}
                                  </Typography>
                                </Grid>
                              );
                            })}
                          </Grid>
                        </Box>
                      )}
                      {groupRequest.status === 'APPROVED' && requestPluginId && (
                        <Box sx={{mt: 1}}>
                          <PluginConfigDisplay
                            label="Plugin Configuration"
                            pluginId={requestPluginId}
                            configuration={
                              pluginDataEntry(groupRequest.resolved_plugin_data, requestPluginId)?.configuration ??
                              pluginDataEntry(groupRequest.requested_plugin_data, requestPluginId)?.configuration ??
                              {}
                            }
                            previousConfiguration={
                              pluginDataEntry(groupRequest.requested_plugin_data, requestPluginId)?.configuration ?? {}
                            }
                          />
                        </Box>
                      )}
                    </Paper>
                  )}
                </TimelineContent>
              </TimelineItem>
            </Timeline>
          </Grid>
        </Grid>
      </Container>
    </React.Fragment>
  );
}
