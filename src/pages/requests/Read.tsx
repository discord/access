import React from 'react';
import {useParams, useNavigate} from 'react-router-dom';

import Container from '@mui/material/Container';
import Grid from '@mui/material/Grid';
import Box from '@mui/material/Box';
import Paper from '@mui/material/Paper';
import Typography from '@mui/material/Typography';
import AccessRequestIcon from '../../components/icons/MoreTime';

import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';

import {displayUserName, requestErrorMessage} from '../../helpers';
import {useConstraintsForGroups} from '../../constraints';
import {useCurrentUser} from '../../authentication';
import {canManageGroup} from '../../authorization';
import {
  useAccessRequestById,
  useAccessRequestReviewers,
  useAccessRequestByIdPut,
  useUsersAndGroups,
  useGroupsAndRoles,
  AccessRequestByIdPutError,
} from '../../api/apiComponents';
import {
  AccessRequestDetail,
  AccessRequestSummary,
  AppGroupDetail,
  GroupDetail,
  AuditUserGroupRow,
} from '../../api/apiSchemas';

import NotFound from '../NotFound';
import ChangeTitle from '../../tab-title';
import Loading from '../../components/Loading';
import accessConfig from '../../config/accessConfig';
import AccessHistory from '../../components/AccessHistory';
import RequestReviewers from '../../components/RequestReviewers';
import RequestHeader from '../../components/requests/RequestHeader';
import RequestTimeline from '../../components/requests/RequestTimeline';
import RequestResolution, {RequestReason} from '../../components/requests/RequestResolution';
import ResolveRequestForm, {useApprovalForm} from '../../components/requests/ResolveRequestForm';
import {GroupLink, UserLink} from '../../components/requests/RequestLinks';

dayjs.extend(RelativeTime);

// Which constraints apply to the requested group, resolved by the API rather
// than re-derived here. A requested role's applicable constraints cannot be
// read off its own tags: they depend on which of its associations propagate,
// which is the server's rule to apply.
function useRequestConstraints(accessRequest: AccessRequestDetail) {
  return useConstraintsForGroups([accessRequest.requested_group?.id]);
}

export default function ReadRequest() {
  const navigate = useNavigate();
  const {id} = useParams();

  const currentUser = useCurrentUser();

  const [requestError, setRequestError] = React.useState('');
  const [submitting, setSubmitting] = React.useState(false);

  const {data, isError, isLoading} = useAccessRequestById({
    pathParams: {accessRequestId: id ?? ''},
  });

  const accessRequest = data ?? ({} as AccessRequestDetail);

  const ownRequest = accessRequest.requester?.id == currentUser.id;

  const requestedGroupManager = canManageGroup(currentUser, accessRequest.requested_group as GroupDetail | undefined);

  const complete = (
    completedAccessRequest: AccessRequestSummary | undefined,
    error: AccessRequestByIdPutError | null,
  ) => {
    setSubmitting(false);
    if (error != null) {
      setRequestError(requestErrorMessage(error));
    } else {
      void navigate(0);
    }
  };

  const putResolveRequest = useAccessRequestByIdPut({
    onSettled: complete,
  });

  const constraints = useRequestConstraints(accessRequest);
  const ownership = !!accessRequest.request_ownership;
  const approval = useApprovalForm({
    createdAt: accessRequest.created_at,
    endingAt: accessRequest.request_ending_at,
    ownership,
    constraints,
    untilLabels: accessConfig.ACCESS_TIME_LABELS,
  });

  const {data: reviewers} = useAccessRequestReviewers(
    {pathParams: {accessRequestId: accessRequest.id}},
    {enabled: accessRequest.status == 'PENDING' && (!requestedGroupManager || ownRequest)},
  );

  const {data: userGroupAudits} = useUsersAndGroups({
    queryParams: {
      user_id: accessRequest.requester?.id ?? '',
      group_id: accessRequest.requested_group?.id ?? '',
      size: 50,
      order_by: 'created_at',
      order_desc: true,
    },
  });

  const {data: groupRoleAudits} = useGroupsAndRoles({
    queryParams: {
      group_id: accessRequest.requested_group?.id ?? '',
      size: 50,
      order_by: 'created_at',
      order_desc: true,
    },
  });

  if (isError) {
    return <NotFound />;
  }

  if (isLoading) {
    return <Loading />;
  }

  // Filter audit data for the specific group and user
  const userGroupHistory =
    userGroupAudits?.items?.filter(
      (audit: AuditUserGroupRow) =>
        audit.group?.id === accessRequest.requested_group?.id && audit.user?.id === accessRequest.requester?.id,
    ) ?? [];

  // Get alternative role mappings for this group
  const alternativeRoleMappings = groupRoleAudits?.items ?? [];

  const pending = accessRequest.status == 'PENDING';
  const group = accessRequest.requested_group;

  return (
    <React.Fragment>
      <ChangeTitle
        title={`Request: ${displayUserName(accessRequest.requester)} ${accessRequest.request_ownership ? 'ownership of' : 'membership to'} ${group!.name}`}
      />
      <Container maxWidth="lg" sx={{mt: 4, mb: 4}}>
        <Grid container spacing={3}>
          <RequestHeader
            summarySx={{position: 'relative'}}
            status={accessRequest.status}
            subject={
              <UserLink user={accessRequest.requester} sx={{fontWeight: 500}}>
                {displayUserName(accessRequest.requester)}
              </UserLink>
            }
            action={
              <>
                {pending ? 'is requesting' : 'requested'}{' '}
                {accessRequest.request_ownership ? (
                  <>
                    <Box component="span" sx={{color: 'primary.main', fontWeight: 'bold'}}>
                      ownership
                    </Box>{' '}
                    of
                  </>
                ) : (
                  'membership to'
                )}
              </>
            }
            target={
              <GroupLink group={group} sx={{fontWeight: 500}}>
                {group?.name ?? ''}
              </GroupLink>
            }
          />

          {/* Historical Access Information Section */}
          <Grid size={12}>
            <AccessHistory
              subjectType="user"
              subjectName={displayUserName(accessRequest.requester)}
              groupName={group?.name ?? ''}
              auditHistory={userGroupHistory}
              alternativeRoleMappings={alternativeRoleMappings}
            />
          </Grid>

          <Grid size={12}>
            <RequestTimeline
              status={accessRequest.status}
              createdAt={accessRequest.created_at}
              resolvedAt={accessRequest.resolved_at}
              icon={<AccessRequestIcon />}
              request={
                <Paper sx={{p: 2, my: 2}}>
                  <Typography variant="body1">
                    <UserLink user={accessRequest.requester}>
                      <b>{accessRequest.requester?.email.toLowerCase()}</b>
                    </UserLink>
                    {pending ? ' is requesting ' : ' requested '}
                    {accessRequest.request_ownership ? 'ownership of ' : 'membership to '}
                    <GroupLink group={group}>
                      <b>{group?.name}</b>
                    </GroupLink>{' '}
                    ending{' '}
                    <b>
                      {accessRequest.request_ending_at == null
                        ? 'never'
                        : dayjs(accessRequest.request_ending_at).startOf('second').fromNow()}
                    </b>
                  </Typography>
                  <RequestReason reason={accessRequest.request_reason} />
                </Paper>
              }
              resolution={
                pending ? (
                  <>
                    {requestedGroupManager || ownRequest ? (
                      <ResolveRequestForm
                        approval={approval}
                        ownRequest={ownRequest}
                        error={requestError}
                        submitting={submitting}
                        onError={setRequestError}
                        onSubmit={(body) => {
                          setSubmitting(true);
                          putResolveRequest.mutate({body, pathParams: {accessRequestId: accessRequest.id}});
                        }}
                        sx={{my: 2}}
                      />
                    ) : null}{' '}
                    {!requestedGroupManager || ownRequest ? (
                      <RequestReviewers
                        reviewers={reviewers}
                        groupName={group?.name}
                        appName={((group ?? {}) as AppGroupDetail).app?.name}
                      />
                    ) : null}
                  </>
                ) : (
                  <RequestResolution
                    resolver={accessRequest.resolver}
                    outcome={
                      accessRequest.status == 'APPROVED' ? (
                        <>
                          {' approved the request ending '}
                          <b>
                            {accessRequest.approval_ending_at == null
                              ? 'never'
                              : dayjs(accessRequest.approval_ending_at).startOf('second').fromNow()}
                          </b>
                        </>
                      ) : (
                        ' rejected the request '
                      )
                    }
                    reason={accessRequest.resolution_reason}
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
