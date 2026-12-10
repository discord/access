import React from 'react';
import {Link as RouterLink, useNavigate, useParams} from 'react-router-dom';

import DeletionRequestIcon from '@mui/icons-material/DeleteSweep';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Container from '@mui/material/Container';
import Grid from '@mui/material/Grid';
import Link from '@mui/material/Link';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import {FormContainer} from 'react-hook-form-mui';

import {
  DeletionRequestByIdPutError,
  useAppGroupsById,
  useDeletionRequestById,
  useDeletionRequestByIdPut,
  useDeletionRequestReviewers,
} from '../../api/apiComponents';
import {AppGroupRef, AppSummary, DeletionRequestDetail} from '../../api/apiSchemas';
import {useCurrentUser} from '../../authentication';
import {canApproveDeletionRequest} from '../../authorization';
import Loading from '../../components/Loading';
import PrincipalLink, {principalName} from '../../components/PrincipalLink';
import RequestReviewers from '../../components/RequestReviewers';
import ServicePrincipalOwners from '../../components/ServicePrincipalOwners';
import ChangeTitle from '../../tab-title';
import NotFound from '../NotFound';
import {requestErrorMessage} from '../../helpers';
import TargetLink, {targetKind, targetName} from './target';
import RequestHeader from '../../components/requests/RequestHeader';
import RequestTimeline from '../../components/requests/RequestTimeline';
import RequestResolution, {RequestReason} from '../../components/requests/RequestResolution';
import {ReasonField, ResolveButtons} from '../../components/requests/ResolveRequestForm';

interface ResolveRequestForm {
  reason?: string;
}

// The most groups the endpoint returns in one page.
const APP_GROUPS_LISTED = 10;

function counted(count: number, noun: string): string {
  return `${count} ${noun}${count == 1 ? '' : 's'}`;
}

// Approving an app's deletion deletes every group in it, including groups people added after a
// service created the app, so the approver sees which ones before committing to it.
function AppApprovalWarning({app}: {app: AppSummary}) {
  const {data} = useAppGroupsById({pathParams: {appId: app.id}, queryParams: {size: APP_GROUPS_LISTED}});
  if (data == null) {
    return (
      <>Approving deletes this app and all of its groups right away, ending every membership and ownership in them.</>
    );
  }
  const unlisted = data.total - data.items.length;
  return (
    <>
      Approving deletes this app and {data.total == 1 ? 'its one group' : `all ${data.total} of its groups`} right away,
      ending every membership and ownership in them:
      <Box component="ul" sx={{my: 0.5, pl: 2.5}}>
        {data.items.map((group) => (
          <li key={group.id}>
            <Link to={`/groups/${group.name}`} component={RouterLink}>
              {group.name}
            </Link>{' '}
            ({counted(group.member_count ?? 0, 'member')}, {counted(group.owner_count ?? 0, 'owner')})
          </li>
        ))}
      </Box>
      {unlisted > 0 ? (
        <>
          and {unlisted} more on the{' '}
          <Link to={`/apps/${app.name}`} component={RouterLink}>
            app's page
          </Link>
          .
        </>
      ) : null}
    </>
  );
}

// What approving deletes, spelled out before the approver commits to it.
function ApprovalWarning({deletionRequest}: {deletionRequest: DeletionRequestDetail}) {
  if (deletionRequest.group == null && deletionRequest.app != null) {
    return <AppApprovalWarning app={deletionRequest.app} />;
  }
  return (
    <>Approving deletes this {targetKind(deletionRequest)} right away, ending every membership and ownership in it.</>
  );
}

export default function ReadDeletionRequest() {
  const navigate = useNavigate();
  const {id} = useParams();

  const currentUser = useCurrentUser();

  const [requestError, setRequestError] = React.useState('');
  // A ref rather than state, so submit reads the button pressed even before React re-renders.
  const approved = React.useRef(false);
  const [submitting, setSubmitting] = React.useState(false);

  const {data, isError, isLoading} = useDeletionRequestById({
    pathParams: {deletionRequestId: id ?? ''},
  });

  const deletionRequest: DeletionRequestDetail = data ?? ({} as DeletionRequestDetail);

  const ownRequest = deletionRequest.requester != null && deletionRequest.requester.id == currentUser.id;
  const canApprove = data != null && canApproveDeletionRequest(currentUser, deletionRequest);
  const canResolve = canApprove || ownRequest;

  const {data: reviewers} = useDeletionRequestReviewers(
    {pathParams: {deletionRequestId: deletionRequest.id}},
    {enabled: deletionRequest.status == 'PENDING' && (!canApprove || ownRequest)},
  );

  const complete = (completedRequest: DeletionRequestDetail | undefined, error: DeletionRequestByIdPutError | null) => {
    setSubmitting(false);
    if (error != null) {
      setRequestError(requestErrorMessage(error));
    } else {
      void navigate(0);
    }
  };

  const putResolveRequest = useDeletionRequestByIdPut({
    onSettled: complete,
  });

  if (isError) {
    return <NotFound />;
  }

  if (isLoading) {
    return <Loading />;
  }

  const submit = (responseForm: ResolveRequestForm) => {
    setSubmitting(true);
    putResolveRequest.mutate({
      body: {approved: approved.current, reason: responseForm.reason ?? ''},
      pathParams: {deletionRequestId: deletionRequest.id},
    });
  };

  const requesterDisplayName = principalName(deletionRequest.requester, deletionRequest.requester_service_principal);
  const kind = targetKind(deletionRequest);
  const group = deletionRequest.group;
  const appName = group?.type == 'app_group' ? (group as AppGroupRef).app?.name : deletionRequest.app?.name;
  const description = group != null ? group.description : deletionRequest.app?.description;

  return (
    <React.Fragment>
      <ChangeTitle title={`Deletion Request: ${requesterDisplayName} - ${targetName(deletionRequest)}`} />
      <Container maxWidth="lg" sx={{mt: 4, mb: 4}}>
        <Grid container spacing={3}>
          <RequestHeader
            status={deletionRequest.status}
            subject={
              <PrincipalLink
                user={deletionRequest.requester}
                servicePrincipal={deletionRequest.requester_service_principal}
                fontWeight={500}
              />
            }
            subjectNote={
              deletionRequest.requester_service_principal != null && (
                <Stack direction="row" sx={{justifyContent: 'center', alignItems: 'center', gap: 1, my: 1}}>
                  <Typography variant="body2" color="text.secondary">
                    Owned by
                  </Typography>
                  <ServicePrincipalOwners owners={deletionRequest.requester_service_principal.owners} />
                </Stack>
              )
            }
            action={
              <>
                {deletionRequest.status == 'PENDING' ? 'is requesting' : 'requested'} the deletion of the {kind}
              </>
            }
            target={<TargetLink deletionRequest={deletionRequest} fontWeight={500} />}
          />
          <Grid size={12}>
            <RequestTimeline
              status={deletionRequest.status}
              createdAt={deletionRequest.created_at}
              resolvedAt={deletionRequest.resolved_at}
              icon={<DeletionRequestIcon />}
              request={
                <Paper sx={{p: 2, my: 2}}>
                  <Typography variant="body1">
                    <b>
                      <PrincipalLink
                        user={deletionRequest.requester}
                        servicePrincipal={deletionRequest.requester_service_principal}
                        showEmail
                      />
                    </b>
                    {deletionRequest.status == 'PENDING' ? ' is requesting ' : ' requested '}
                    {`the deletion of the ${kind} `}
                    <b>
                      <TargetLink deletionRequest={deletionRequest} />
                    </b>
                  </Typography>
                  {group?.type == 'app_group' && appName ? (
                    <Typography variant="body2" sx={{pt: 1}}>
                      <b>App:</b> {appName}
                    </Typography>
                  ) : null}
                  {description ? (
                    <Typography variant="body2" sx={{pt: 1}}>
                      <b>Description:</b> {description}
                    </Typography>
                  ) : null}
                  <RequestReason reason={deletionRequest.request_reason} sx={{pt: 1}} />
                </Paper>
              }
              resolution={
                deletionRequest.status == 'PENDING' ? (
                  <>
                    {canResolve ? (
                      <Box sx={{my: 2}}>
                        <Paper sx={{p: 2}}>
                          <Typography variant="body1">
                            {ownRequest ? (
                              <>
                                Request is <b>pending</b>. You may withdraw your request below.
                              </>
                            ) : (
                              <>
                                Request is <b>pending</b>. Approve to delete the {kind}, or reject to keep it.
                              </>
                            )}
                          </Typography>
                        </Paper>
                        <Paper sx={{p: 2, mt: 1}}>
                          <FormContainer<ResolveRequestForm>
                            defaultValues={{reason: ''}}
                            onSuccess={(formData) => submit(formData)}>
                            {requestError != '' ? (
                              <Alert severity="error" sx={{my: 1}}>
                                {requestError}
                              </Alert>
                            ) : null}
                            {canApprove ? (
                              <Alert severity="warning" sx={{my: 1}}>
                                <ApprovalWarning deletionRequest={deletionRequest} />
                              </Alert>
                            ) : null}
                            <ReasonField
                              label={
                                ownRequest
                                  ? 'Why? (provide a reason)'
                                  : `Why is this ${kind} deletion approved or rejected? (provide a reason)`
                              }
                            />
                            <ResolveButtons
                              canApprove={canApprove}
                              approveDisabled={false}
                              submitting={submitting}
                              setApproved={(value) => (approved.current = value)}
                              rejectLabel={ownRequest ? 'Withdraw' : 'Reject'}
                            />
                          </FormContainer>
                        </Paper>
                      </Box>
                    ) : null}
                    {!canApprove ? (
                      <RequestReviewers reviewers={reviewers} groupName={group?.name} appName={appName} />
                    ) : null}
                  </>
                ) : (
                  <RequestResolution
                    resolver={deletionRequest.resolver}
                    resolverServicePrincipal={deletionRequest.resolver_service_principal}
                    outcome={
                      deletionRequest.status == 'APPROVED' ? (
                        <>
                          {` approved the request and deleted the ${kind} `}
                          <b>
                            <TargetLink deletionRequest={deletionRequest} />
                          </b>
                          {'.'}
                        </>
                      ) : (
                        ' rejected the request.'
                      )
                    }
                    reason={deletionRequest.resolution_reason}
                    reasonSx={{pt: 1}}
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
