import React from 'react';
import {useParams, useNavigate} from 'react-router-dom';

import Container from '@mui/material/Container';
import Grid from '@mui/material/Grid';
import Box from '@mui/material/Box';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import RoleRequestIcon from '@mui/icons-material/WorkHistory';
import AlertIcon from '@mui/icons-material/Campaign';

import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';

import RoleMembers from './RoleMembers';
import {ownerCantAddSelf, requestErrorMessage} from '../../helpers';
import {useConstraintsForGroups} from '../../constraints';
import {useCurrentUser} from '../../authentication';
import {canManageGroup} from '../../authorization';
import {
  useRoleRequestById,
  useRoleRequestReviewers,
  useGroupById,
  useRoleRequestByIdPut,
  RoleRequestByIdPutError,
  useGroupsAndRoles,
} from '../../api/apiComponents';
import {
  AppGroupDetail,
  OktaUserGroupMemberDetail,
  GroupDetail,
  RoleRequestDetail,
  RoleRequestSummary,
  OktaGroupTagMapDetail,
  TagSummary,
} from '../../api/apiSchemas';

import NotFound from '../NotFound';
import Loading from '../../components/Loading';
import ChangeTitle from '../../tab-title';
import AccessHistory from '../../components/AccessHistory';
import RequestReviewers from '../../components/RequestReviewers';
import RequestHeader from '../../components/requests/RequestHeader';
import RequestTimeline from '../../components/requests/RequestTimeline';
import RequestResolution, {RequestReason} from '../../components/requests/RequestResolution';
import ResolveRequestForm, {useApprovalForm} from '../../components/requests/ResolveRequestForm';
import {GroupLink, UserLink} from '../../components/requests/RequestLinks';

dayjs.extend(RelativeTime);

// Unlike the other request pages, role requests offer this fixed list rather
// than the configured `ACCESS_TIME_LABELS`.
const UNTIL_ID_TO_LABELS: Record<string, string> = {
  '43200': '12 Hours',
  '432000': '5 Days',
  '1209600': 'Two Weeks',
  '2592000': '30 Days',
  '7776000': '90 Days',
  indefinite: 'Indefinite',
  custom: 'Custom',
} as const;

// Which constraints apply to the requested group, resolved by the API rather
// than re-derived here. A requested role's applicable constraints cannot be
// read off its own tags: they depend on which of its associations propagate,
// which is the server's rule to apply.
function useRequestConstraints(roleRequest: RoleRequestDetail) {
  return useConstraintsForGroups([roleRequest.requested_group?.id]);
}

export default function ReadRoleRequest() {
  const navigate = useNavigate();
  const {id} = useParams();

  const currentUser = useCurrentUser();

  const [requestError, setRequestError] = React.useState('');
  const [submitting, setSubmitting] = React.useState(false);

  const {data, isError, isLoading} = useRoleRequestById({
    pathParams: {roleRequestId: id ?? ''},
  });

  const roleRequest = data ?? ({} as RoleRequestDetail);

  const ownRequest = roleRequest.requester?.id == currentUser.id;

  // Check to see if current user is a blocked group owner
  const ownedGroup = currentUser.active_group_ownerships
    ?.map((group: OktaUserGroupMemberDetail) => group.active_group!.id)
    .includes(roleRequest.requested_group?.id ?? '');
  const roleMembers =
    roleRequest.requester_role?.active_user_memberships?.map(
      (user: OktaUserGroupMemberDetail) => user.active_user!.id,
    ) ?? [];
  const tags: TagSummary[] = (roleRequest.requested_group?.active_group_tags ?? []).reduce(
    (out: TagSummary[], t: OktaGroupTagMapDetail) => {
      if (t.active_tag) {
        out.push(t.active_tag);
        return out;
      } else {
        return out;
      }
    },
    new Array<TagSummary>(),
  );
  // Deliberately read from the group's own tags rather than the constraints
  // endpoint. This is the role-to-group direction, where nothing propagates —
  // the target of a role request is never itself a role — so the group's own
  // tags are the whole answer and both sources agree. Answering synchronously
  // costs no request and spares the approver a render with the controls
  // withheld while a fetch that could not change the answer settles.
  const tagged =
    (ownerCantAddSelf(tags, false) && !roleRequest.request_ownership) ||
    (ownerCantAddSelf(tags, true) && roleRequest.request_ownership);
  const blocked = ownedGroup && roleMembers.includes(currentUser.id) && tagged;
  const manager = canManageGroup(currentUser, roleRequest.requested_group as GroupDetail | undefined);
  const requestedGroupManager = manager && !blocked;

  const complete = (completedAccessRequest: RoleRequestSummary | undefined, error: RoleRequestByIdPutError | null) => {
    setSubmitting(false);
    if (error != null) {
      setRequestError(requestErrorMessage(error));
    } else {
      void navigate(0);
    }
  };

  const putResolveRequest = useRoleRequestByIdPut({
    onSettled: complete,
  });

  const {data: groupData} = useGroupById(
    {
      pathParams: {groupId: roleRequest.requested_group?.id ?? ''},
    },
    {
      enabled: roleRequest.requested_group != null && (!requestedGroupManager || ownRequest),
    },
  );

  const group = groupData ?? ({} as GroupDetail);

  const constraints = useRequestConstraints(roleRequest);
  const ownership = !!roleRequest.request_ownership;
  const approval = useApprovalForm({
    createdAt: roleRequest.created_at,
    endingAt: roleRequest.request_ending_at,
    ownership,
    constraints,
    untilLabels: UNTIL_ID_TO_LABELS,
  });

  const {data: reviewers} = useRoleRequestReviewers(
    {pathParams: {roleRequestId: roleRequest.id}},
    {enabled: roleRequest.status == 'PENDING' && (!requestedGroupManager || ownRequest)},
  );

  // Fetch role/group audit data for the requester role and requested group
  const {data: groupRoleAuditsData} = useGroupsAndRoles({
    queryParams: {
      role_id: roleRequest.requester_role?.id ?? '',
      group_id: roleRequest.requested_group?.id ?? '',
      size: 50,
      order_by: 'created_at',
      order_desc: true,
    },
  });
  const groupRoleAudits = groupRoleAuditsData?.items ?? [];

  if (isError) {
    return <NotFound />;
  }

  if (isLoading) {
    return <Loading />;
  }

  const pending = roleRequest.status == 'PENDING';
  const role = roleRequest.requester_role;
  const requestedGroup = roleRequest.requested_group;

  return (
    <React.Fragment>
      <ChangeTitle
        title={`Request: ${role!.name} ${roleRequest.request_ownership ? 'ownership of' : 'membership to'} ${requestedGroup!.name}`}
      />
      <Container maxWidth="lg" sx={{mt: 4, mb: 4}}>
        <Grid container spacing={3}>
          <RequestHeader
            summarySx={{position: 'relative'}}
            status={roleRequest.status}
            subject={
              <GroupLink group={role} sx={{fontWeight: 500}}>
                {role?.name ?? ''}
              </GroupLink>
            }
            action={
              <>
                is requesting
                {roleRequest.request_ownership ? (
                  <>
                    <Box component="span" sx={{color: 'primary.main', fontWeight: 'bold'}}>
                      <> ownership </>
                    </Box>{' '}
                    of
                  </>
                ) : (
                  ' membership to '
                )}
              </>
            }
            target={
              <GroupLink group={requestedGroup} sx={{fontWeight: 500}}>
                {requestedGroup?.name ?? ''}
              </GroupLink>
            }
          />
          {/* Access History Section */}
          <Grid size={12}>
            <AccessHistory
              subjectType="role"
              subjectName={role?.name ?? ''}
              groupName={requestedGroup?.name ?? ''}
              auditHistory={groupRoleAudits}
            />
          </Grid>
          <Grid size={12}>
            <RequestTimeline
              status={roleRequest.status}
              createdAt={roleRequest.created_at}
              resolvedAt={roleRequest.resolved_at}
              icon={<RoleRequestIcon />}
              request={
                <>
                  <Paper sx={{p: 2, my: 1}}>
                    <Typography variant="body1">
                      <UserLink user={roleRequest.requester}>
                        <b>{roleRequest.requester?.email.toLowerCase()}</b>
                      </UserLink>
                      {pending ? ' is requesting that ' : ' requested that '}
                      <GroupLink group={role}>
                        <b>{role?.name}</b>
                      </GroupLink>{' '}
                      {roleRequest.request_ownership ? 'is added as an owner of ' : 'is added as a member of '}
                      <GroupLink group={requestedGroup}>
                        <b>{requestedGroup?.name}</b>
                      </GroupLink>{' '}
                      ending{' '}
                      <b>
                        {roleRequest.request_ending_at == null
                          ? 'never'
                          : dayjs(roleRequest.request_ending_at).startOf('second').fromNow()}
                      </b>
                      {'.'}
                    </Typography>
                    <RequestReason reason={roleRequest.request_reason} sx={{pt: 1}} />
                  </Paper>
                  {manager && blocked ? (
                    <Paper sx={{p: 2}}>
                      <Stack
                        direction="row"
                        sx={{
                          alignItems: 'center',
                          gap: 2,
                        }}>
                        <AlertIcon fontSize="large" sx={{color: 'primary.main'}} />
                        <Typography
                          variant="body1"
                          sx={{
                            display: 'inline',
                          }}>
                          <b>
                            While you own group {group.name}, you are blocked from responding to this request by group
                            tags. The request has been forwarded to other group owners, app owners, or Access admins.
                          </b>
                        </Typography>
                      </Stack>
                    </Paper>
                  ) : (
                    <>
                      <Paper sx={{p: 2}}>
                        <RoleMembers
                          rows={roleRequest.requester_role?.active_user_memberships ?? []}
                          roleName={roleRequest.requester_role?.name ?? ''}
                          groupName={roleRequest.requested_group?.name ?? ''}
                          owner={roleRequest.request_ownership ?? false}
                        />
                        <Typography
                          variant="body1"
                          sx={{
                            display: 'inline',
                            pl: 1,
                          }}>
                          If approved, everyone who is a member of the role will be added to the group.
                        </Typography>
                      </Paper>
                    </>
                  )}
                </>
              }
              resolution={
                pending ? (
                  <>
                    {requestedGroupManager || ownRequest ? (
                      <ResolveRequestForm
                        approval={approval}
                        ownRequest={ownRequest}
                        error={requestError}
                        errorSx={{my: 1}}
                        submitting={submitting}
                        onError={setRequestError}
                        onSubmit={(body) => {
                          setSubmitting(true);
                          putResolveRequest.mutate({body, pathParams: {roleRequestId: roleRequest.id}});
                        }}
                      />
                    ) : null}{' '}
                    {!requestedGroupManager || ownRequest ? (
                      <RequestReviewers
                        reviewers={reviewers}
                        groupName={requestedGroup?.name}
                        appName={((requestedGroup ?? {}) as AppGroupDetail).app?.name}
                      />
                    ) : null}
                  </>
                ) : (
                  <RequestResolution
                    resolver={roleRequest.resolver}
                    outcome={
                      roleRequest.status == 'APPROVED' ? (
                        <>
                          {' approved the request ending '}
                          <b>
                            {roleRequest.approval_ending_at == null
                              ? 'never'
                              : dayjs(roleRequest.approval_ending_at).startOf('second').fromNow()}
                          </b>
                        </>
                      ) : (
                        ' rejected the request '
                      )
                    }
                    reason={roleRequest.resolution_reason}
                  />
                )
              }
            />
          </Grid>
        </Grid>
      </Container>
    </React.Fragment>
  );
}
