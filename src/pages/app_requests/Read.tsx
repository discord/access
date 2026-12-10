import React from 'react';
import {useNavigate, useParams} from 'react-router-dom';

import AppRequestIcon from '@mui/icons-material/AddBox';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Chip from '@mui/material/Chip';
import Container from '@mui/material/Container';
import Divider from '@mui/material/Divider';
import FormControl from '@mui/material/FormControl';
import Grid from '@mui/material/Grid';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import {FormContainer} from 'react-hook-form-mui';
import {DatePickerElement} from 'react-hook-form-mui/date-pickers';

import dayjs, {Dayjs} from 'dayjs';
import IsSameOrBefore from 'dayjs/plugin/isSameOrBefore';
import RelativeTime from 'dayjs/plugin/relativeTime';

import {AppRequestByIdPutError, useAppRequestById, useAppRequestByIdPut} from '../../api/apiComponents';
import {AppRequestDetail, NamedGrants, ResolveAppRequestBody} from '../../api/apiSchemas';
import {useCurrentUser} from '../../authentication';
import {canApproveAppRequest} from '../../authorization';
import {timeLimitLabel, useConstraintsForTags} from '../../constraints';
import ConstraintsUnavailableAlert from '../../components/ConstraintsUnavailableAlert';
import DepartedPrincipalsWarning, {departedIds, departedLabel} from '../../components/DepartedPrincipalsWarning';
import Loading from '../../components/Loading';
import PrincipalLink, {principalName} from '../../components/PrincipalLink';
import {PrincipalChips, pickByIds} from '../../components/Principals';
import {AccessEndingField, untilIdFor} from '../../components/AccessDuration';
import {useTagsByIds} from '../../useTagsByIds';
import {requestedDuration} from '../../components/requests/until';
import ServicePrincipalOwners from '../../components/ServicePrincipalOwners';
import ChangeTitle from '../../tab-title';
import NotFound from '../NotFound';
import {pluginDataEntry, requestErrorMessage} from '../../helpers';
import PluginConfigDisplay from '../group_requests/PluginConfigDisplay';
import RequestHeader from '../../components/requests/RequestHeader';
import RequestTimeline from '../../components/requests/RequestTimeline';
import RequestResolution, {RequestReason} from '../../components/requests/RequestResolution';
import {ReasonField, ResolveButtons} from '../../components/requests/ResolveRequestForm';
import {InlineLink} from '../../components/requests/RequestLinks';

dayjs.extend(RelativeTime);
dayjs.extend(IsSameOrBefore);

function endingLabel(endingAt: string | null | undefined): string {
  return endingAt ? dayjs(endingAt).startOf('second').fromNow() : 'Indefinite';
}

// A labelled set of principals the request names, by id.
interface NamedPrincipals {
  label: string;
  userIds: string[];
  roleIds: string[];
}

function minLimit(a: number | null, b: number | null): number | null {
  if (a == null) return b;
  if (b == null) return a;
  return Math.min(a, b);
}

// The latest custom end date an approver may pick: the tag limit from now, and no later than the requested date.
function customMaxDate(tagLimit: number | null, requestedEndingAt: string | null | undefined): Dayjs | undefined {
  const byTag = tagLimit != null ? dayjs().add(tagLimit, 'second') : undefined;
  const requested = requestedEndingAt ? dayjs(requestedEndingAt) : undefined;
  if (byTag == null) return requested;
  if (requested == null) return byTag;
  return requested.isBefore(byTag) ? requested : byTag;
}

function PrincipalsLine({label, userIds, roleIds, appRequest}: NamedPrincipals & {appRequest: AppRequestDetail}) {
  const users = pickByIds(userIds, appRequest.named_users);
  const roles = pickByIds(roleIds, appRequest.named_roles);
  const departed = departedLabel(
    departedIds(userIds, appRequest.named_users).length,
    departedIds(roleIds, appRequest.named_roles).length,
  );
  return (
    <Stack direction="row" spacing={1} sx={{flexWrap: 'wrap', alignItems: 'center'}}>
      <Typography variant="body2">
        <b>{label}:</b>
      </Typography>
      {users.length + roles.length > 0 && <PrincipalChips users={users} roles={roles} />}
      {departed !== '' && (
        <Typography variant="body2" sx={{color: 'text.secondary'}}>
          {departed}
        </Typography>
      )}
      {users.length + roles.length === 0 && departed === '' && <Typography variant="body2">None</Typography>}
    </Stack>
  );
}

interface ResolveRequestForm {
  resolved_ownership_ending_at?: string;
  resolved_ownership_ending_at_custom?: string;
  resolved_membership_ending_at?: string;
  resolved_membership_ending_at_custom?: string;
  reason?: string;
}

// The end date an approver's choice sends. Indefinite (or no choice) sends nothing, which keeps the
// requested end date, so Indefinite is offered only when the request has no end date. A duration
// counts from now, so it is held to the requested end date.
function approvalEndingAt(
  until: string | undefined,
  custom: string | undefined,
  requestedEndingAt: string | null | undefined,
): string | undefined {
  switch (until) {
    case undefined:
    case '':
    case 'indefinite':
      return undefined;
    case 'custom':
      return custom ? dayjs(custom).toISOString() : undefined;
    default: {
      const endingAt = dayjs().add(parseInt(until, 10), 'seconds');
      const requested = requestedEndingAt ? dayjs(requestedEndingAt) : undefined;
      return (requested && requested.isBefore(endingAt) ? requested : endingAt).toISOString();
    }
  }
}

export default function ReadAppRequest() {
  const navigate = useNavigate();
  const {id} = useParams();

  const currentUser = useCurrentUser();

  const [requestError, setRequestError] = React.useState('');
  const [approved, setApproved] = React.useState<boolean | null>(null);
  const [submitting, setSubmitting] = React.useState(false);
  const [ownershipUntil, setOwnershipUntil] = React.useState<string | null>(null);
  const [membershipUntil, setMembershipUntil] = React.useState<string | null>(null);

  const {data, isError, isLoading} = useAppRequestById({
    pathParams: {appRequestId: id ?? ''},
  });

  const appRequest: AppRequestDetail = data ?? ({} as AppRequestDetail);

  // Seeded from the request so a requested end date with no matching duration shows its custom date.
  const [untilSeededFor, setUntilSeededFor] = React.useState<string | null>(null);
  if (data != null && untilSeededFor !== data.id) {
    setUntilSeededFor(data.id);
    setOwnershipUntil(untilIdFor(data.requested_ownership_ending_at, data.created_at));
    setMembershipUntil(untilIdFor(data.requested_membership_ending_at, data.created_at));
  }

  const ownRequest = appRequest.requester != null && appRequest.requester.id == currentUser.id;
  const canApprove = data != null && canApproveAppRequest(currentUser, appRequest);
  const canResolve = canApprove || ownRequest;

  const requestedTags = useTagsByIds(appRequest.requested_app_tags ?? []).tags;
  const tagConstraints = useConstraintsForTags(appRequest.requested_app_tags ?? []);

  const appGroups = appRequest.requested_app_groups ?? [];
  const ownersGroup = appRequest.requested_owners_group;
  const hasMembers = (grants: NamedGrants | undefined) =>
    (grants?.member_user_ids ?? []).length > 0 || (grants?.member_role_ids ?? []).length > 0;
  const namesMembers = hasMembers(ownersGroup) || appGroups.some((group) => hasMembers(group.grants));

  const ownershipTimeLimit = tagConstraints.timeLimit(true);
  const membershipTimeLimit = tagConstraints.timeLimit(false);
  // The approver may shorten a requested end date but not lift it, as sending no date keeps the requested one.
  const ownershipFieldLimit = minLimit(
    ownershipTimeLimit,
    requestedDuration(appRequest.created_at, appRequest.requested_ownership_ending_at || null),
  );
  const membershipFieldLimit = minLimit(
    membershipTimeLimit,
    requestedDuration(appRequest.created_at, appRequest.requested_membership_ending_at || null),
  );

  const appOwners: NamedPrincipals = {
    label: 'App owners',
    userIds: ownersGroup?.owner_user_ids ?? [],
    roleIds: ownersGroup?.owner_role_ids ?? [],
  };
  const ownersGroupMembers: NamedPrincipals = {
    label: 'Owners group members',
    userIds: ownersGroup?.member_user_ids ?? [],
    roleIds: ownersGroup?.member_role_ids ?? [],
  };
  const groupPrincipals = appGroups.map((group) => ({
    group,
    owners: {label: 'Owners', userIds: group.grants?.owner_user_ids ?? [], roleIds: group.grants?.owner_role_ids ?? []},
    members: {
      label: 'Members',
      userIds: group.grants?.member_user_ids ?? [],
      roleIds: group.grants?.member_role_ids ?? [],
    },
  }));
  const departedCount = (principals: NamedPrincipals) =>
    departedIds(principals.userIds, appRequest.named_users).length +
    departedIds(principals.roleIds, appRequest.named_roles).length;
  const departedPlaces = [
    {where: 'app owners', count: departedCount(appOwners)},
    {where: 'owners group members', count: departedCount(ownersGroupMembers)},
    ...groupPrincipals.flatMap(({group, owners, members}) => [
      {where: `${group.name} owners`, count: departedCount(owners)},
      {where: `${group.name} members`, count: departedCount(members)},
    ]),
  ];
  const appOwnerCount = appOwners.userIds.length + appOwners.roleIds.length;
  const noAppOwnerActive = appOwnerCount > 0 && departedCount(appOwners) === appOwnerCount;

  const complete = (completedRequest: AppRequestDetail | undefined, error: AppRequestByIdPutError | null) => {
    setSubmitting(false);
    if (error != null) {
      setRequestError(requestErrorMessage(error));
    } else {
      void navigate(0);
    }
  };

  const putResolveRequest = useAppRequestByIdPut({
    onSettled: complete,
  });

  if (isError) {
    return <NotFound />;
  }

  if (isLoading) {
    return <Loading />;
  }

  const defaultFormValues: ResolveRequestForm = {
    resolved_ownership_ending_at: untilIdFor(appRequest.requested_ownership_ending_at, appRequest.created_at),
    resolved_ownership_ending_at_custom: appRequest.requested_ownership_ending_at ?? undefined,
    resolved_membership_ending_at: untilIdFor(appRequest.requested_membership_ending_at, appRequest.created_at),
    resolved_membership_ending_at_custom: appRequest.requested_membership_ending_at ?? undefined,
    reason: '',
  };

  const submit = (responseForm: ResolveRequestForm) => {
    setSubmitting(true);

    const resolveRequest: ResolveAppRequestBody = {
      approved: approved ?? false,
      reason: responseForm.reason ?? '',
    };
    if (canApprove) {
      resolveRequest.resolved_ownership_ending_at = approvalEndingAt(
        responseForm.resolved_ownership_ending_at,
        responseForm.resolved_ownership_ending_at_custom,
        appRequest.requested_ownership_ending_at,
      );
      if (namesMembers) {
        resolveRequest.resolved_membership_ending_at = approvalEndingAt(
          responseForm.resolved_membership_ending_at,
          responseForm.resolved_membership_ending_at_custom,
          appRequest.requested_membership_ending_at,
        );
      }
    }

    putResolveRequest.mutate({
      body: resolveRequest,
      pathParams: {appRequestId: appRequest.id},
    });
  };

  const requesterDisplayName = principalName(appRequest.requester, appRequest.requester_service_principal);
  const appName = appRequest.requested_app_name ?? 'Unknown App';
  const appLink = (
    <InlineLink to={`/apps/${appName}`} sx={{fontWeight: 500}}>
      {appName}
    </InlineLink>
  );

  return (
    <React.Fragment>
      <ChangeTitle title={`App Request: ${requesterDisplayName} - ${appName}`} />
      <Container maxWidth="lg" sx={{mt: 4, mb: 4}}>
        <Grid container spacing={3}>
          <RequestHeader
            status={appRequest.status}
            subject={
              <PrincipalLink
                user={appRequest.requester}
                servicePrincipal={appRequest.requester_service_principal}
                fontWeight={500}
              />
            }
            subjectNote={
              appRequest.requester_service_principal != null && (
                <Stack direction="row" sx={{justifyContent: 'center', alignItems: 'center', gap: 1, my: 1}}>
                  <Typography variant="body2" color="text.secondary">
                    Owned by
                  </Typography>
                  <ServicePrincipalOwners owners={appRequest.requester_service_principal.owners} />
                </Stack>
              )
            }
            action={<>{appRequest.status == 'PENDING' ? 'is requesting' : 'requested'} the creation of app</>}
            target={appRequest.status == 'APPROVED' ? appLink : appName}
          />
          <Grid size={12}>
            <RequestTimeline
              status={appRequest.status}
              createdAt={appRequest.created_at}
              resolvedAt={appRequest.resolved_at}
              icon={<AppRequestIcon />}
              request={
                <>
                  <Paper sx={{p: 2, my: 1}}>
                    <Typography variant="body1">
                      <b>
                        <PrincipalLink
                          user={appRequest.requester}
                          servicePrincipal={appRequest.requester_service_principal}
                          showEmail
                        />
                      </b>
                      {appRequest.status == 'PENDING' ? ' is requesting ' : ' requested '}
                      {'the creation of app '}
                      <b>{appRequest.status == 'APPROVED' ? appLink : appName}</b>
                    </Typography>
                    <RequestReason reason={appRequest.request_reason} sx={{pt: 1}} />
                    {appRequest.access_reason ? (
                      <Typography variant="body2" sx={{pt: 1}}>
                        <b>Access justification:</b> {appRequest.access_reason}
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
                          <b>Name:</b> {appName}
                        </Typography>
                      </Grid>
                      <Grid size={12}>
                        <Typography variant="body2">
                          <b>Description:</b> {appRequest.requested_app_description || 'None'}
                        </Typography>
                      </Grid>
                      <Grid size={12}>
                        <PrincipalsLine {...appOwners} appRequest={appRequest} />
                        {ownersGroupMembers.userIds.length + ownersGroupMembers.roleIds.length > 0 && (
                          <PrincipalsLine {...ownersGroupMembers} appRequest={appRequest} />
                        )}
                      </Grid>
                      {requestedTags.length > 0 && (
                        <Grid size={12}>
                          <Stack direction="row" spacing={1} sx={{flexWrap: 'wrap', alignItems: 'center'}}>
                            <Typography variant="body2">
                              <b>Tags:</b>
                            </Typography>
                            {requestedTags.map((tag) => (
                              <Chip key={tag.id} label={tag.name} size="small" />
                            ))}
                          </Stack>
                        </Grid>
                      )}
                      {appRequest.requested_app_group_lifecycle_plugin && (
                        <Grid size={12}>
                          <Typography variant="body2">
                            <b>Lifecycle plugin:</b> {appRequest.requested_app_group_lifecycle_plugin}
                          </Typography>
                          <PluginConfigDisplay
                            label="Plugin Configuration"
                            entityType="app"
                            pluginId={appRequest.requested_app_group_lifecycle_plugin}
                            configuration={
                              pluginDataEntry(
                                appRequest.requested_plugin_data,
                                appRequest.requested_app_group_lifecycle_plugin,
                              )?.configuration ?? {}
                            }
                          />
                        </Grid>
                      )}
                      <Grid size={{xs: 12, sm: 6}}>
                        <Typography variant="body2">
                          <b>Ownership Ending:</b> {endingLabel(appRequest.requested_ownership_ending_at)}
                        </Typography>
                      </Grid>
                      {namesMembers && (
                        <Grid size={{xs: 12, sm: 6}}>
                          <Typography variant="body2">
                            <b>Membership Ending:</b> {endingLabel(appRequest.requested_membership_ending_at)}
                          </Typography>
                        </Grid>
                      )}
                      <Grid size={12}>
                        <Typography variant="body2" sx={{pt: 1}}>
                          <b>Initial app groups:</b> {appGroups.length === 0 ? 'None' : null}
                        </Typography>
                      </Grid>
                      {groupPrincipals.map(({group, owners, members}) => (
                        <Grid key={group.name} size={12}>
                          <Paper variant="outlined" sx={{p: 1.5}}>
                            <Typography variant="body1" sx={{fontWeight: 500}}>
                              {group.name}
                            </Typography>
                            {group.description ? (
                              <Typography variant="body2" sx={{color: 'text.secondary', pb: 0.5}}>
                                {group.description}
                              </Typography>
                            ) : null}
                            <PrincipalsLine {...owners} appRequest={appRequest} />
                            <Box sx={{pt: 0.5}}>
                              <PrincipalsLine {...members} appRequest={appRequest} />
                            </Box>
                          </Paper>
                        </Grid>
                      ))}
                    </Grid>
                  </Paper>
                </>
              }
              resolution={
                appRequest.status == 'PENDING' ? (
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
                              Request is <b>pending</b>. Review the requested app above, optionally change the end
                              dates, then approve or reject.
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
                          {canApprove && (
                            <DepartedPrincipalsWarning
                              places={departedPlaces}
                              hint={
                                noAppOwnerActive
                                  ? 'At least one app owner must still be active to approve it.'
                                  : 'They will be skipped on approval.'
                              }
                            />
                          )}
                          {canApprove && (
                            <>
                              <ConstraintsUnavailableAlert constraints={tagConstraints} action="approval" />
                              <Grid container columnSpacing={2} rowSpacing={0} sx={{alignItems: 'flex-start'}}>
                                {ownershipTimeLimit != null && (
                                  <Grid size={12}>
                                    <Typography variant="subtitle2" sx={{color: 'text.accent', pt: 1}}>
                                      {'Ownership is limited to ' +
                                        timeLimitLabel(ownershipTimeLimit) +
                                        ' by a tag constraint.'}
                                    </Typography>
                                  </Grid>
                                )}
                                <Grid size={{xs: 12, sm: 6}}>
                                  <AccessEndingField
                                    name="resolved_ownership_ending_at"
                                    label="Ownership Ending At"
                                    timeLimit={ownershipFieldLimit}
                                    constraintsBlocked={tagConstraints.blocked}
                                    setUntil={setOwnershipUntil}
                                  />
                                </Grid>
                                <Grid size={{xs: 12, sm: 6}}>
                                  {ownershipUntil == 'custom' ? (
                                    <FormControl margin="normal" fullWidth>
                                      <DatePickerElement
                                        label="Custom End Date"
                                        name="resolved_ownership_ending_at_custom"
                                        shouldDisableDate={(date: Dayjs) => date.isSameOrBefore(dayjs(), 'day')}
                                        maxDate={customMaxDate(
                                          ownershipTimeLimit,
                                          appRequest.requested_ownership_ending_at,
                                        )}
                                      />
                                    </FormControl>
                                  ) : null}
                                </Grid>
                              </Grid>
                              {namesMembers && (
                                <Grid container columnSpacing={2} rowSpacing={0} sx={{alignItems: 'flex-start'}}>
                                  {membershipTimeLimit != null && (
                                    <Grid size={12}>
                                      <Typography variant="subtitle2" sx={{color: 'text.accent', pt: 1}}>
                                        {'Membership is limited to ' +
                                          timeLimitLabel(membershipTimeLimit) +
                                          ' by a tag constraint.'}
                                      </Typography>
                                    </Grid>
                                  )}
                                  <Grid size={{xs: 12, sm: 6}}>
                                    <AccessEndingField
                                      name="resolved_membership_ending_at"
                                      label="Membership Ending At"
                                      timeLimit={membershipFieldLimit}
                                      constraintsBlocked={tagConstraints.blocked}
                                      setUntil={setMembershipUntil}
                                    />
                                  </Grid>
                                  <Grid size={{xs: 12, sm: 6}}>
                                    {membershipUntil == 'custom' ? (
                                      <FormControl margin="normal" fullWidth>
                                        <DatePickerElement
                                          label="Custom Membership End Date"
                                          name="resolved_membership_ending_at_custom"
                                          shouldDisableDate={(date: Dayjs) => date.isSameOrBefore(dayjs(), 'day')}
                                          maxDate={customMaxDate(
                                            membershipTimeLimit,
                                            appRequest.requested_membership_ending_at,
                                          )}
                                        />
                                      </FormControl>
                                    ) : null}
                                  </Grid>
                                </Grid>
                              )}
                              <Divider sx={{my: 2}} />
                            </>
                          )}
                          <ReasonField
                            label={
                              ownRequest
                                ? 'Why? (provide a reason)'
                                : 'Why is this app creation approved or rejected? (provide a reason)'
                            }
                          />
                          <ResolveButtons
                            canApprove={canApprove}
                            approveDisabled={tagConstraints.blocked || noAppOwnerActive}
                            submitting={submitting}
                            setApproved={setApproved}
                            rejectLabel={ownRequest ? 'Withdraw' : 'Reject'}
                          />
                        </FormContainer>
                      </Paper>
                    </Box>
                  ) : (
                    <Paper sx={{p: 2, my: 2}}>
                      <Typography variant="body1">
                        Request is <b>pending</b> and can be reviewed by Access admins.
                      </Typography>
                    </Paper>
                  )
                ) : (
                  <RequestResolution
                    resolver={appRequest.resolver}
                    resolverServicePrincipal={appRequest.resolver_service_principal}
                    outcome={
                      appRequest.status == 'APPROVED' ? (
                        <>
                          {' approved the request and created app '}
                          <b>{appLink}</b>
                          {'.'}
                        </>
                      ) : (
                        ' rejected the request.'
                      )
                    }
                    reason={appRequest.resolution_reason}
                    reasonSx={{py: 1}}>
                    {appRequest.status == 'APPROVED' && (
                      <>
                        <Typography variant="body2">
                          <b>Ownership Ending:</b> {endingLabel(appRequest.resolved_ownership_ending_at)}
                        </Typography>
                        {namesMembers && (
                          <Typography variant="body2">
                            <b>Membership Ending:</b> {endingLabel(appRequest.resolved_membership_ending_at)}
                          </Typography>
                        )}
                      </>
                    )}
                  </RequestResolution>
                )
              }
            />
          </Grid>
        </Grid>
      </Container>
    </React.Fragment>
  );
}
