import React from 'react';
import {Link as RouterLink, useNavigate, useParams} from 'react-router-dom';

import ApprovedIcon from '@mui/icons-material/CheckCircleOutlineOutlined';
import DeletionRequestIcon from '@mui/icons-material/DeleteSweep';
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
import CircularProgress from '@mui/material/CircularProgress';
import Container from '@mui/material/Container';
import Divider from '@mui/material/Divider';
import FormControl from '@mui/material/FormControl';
import Grid from '@mui/material/Grid';
import Link from '@mui/material/Link';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import {FormContainer, TextFieldElement} from 'react-hook-form-mui';

import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';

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

dayjs.extend(RelativeTime);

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
                alt={deletionRequest.status}
                sx={{
                  bgcolor:
                    deletionRequest.status == 'PENDING'
                      ? 'primary.main'
                      : deletionRequest.status == 'APPROVED'
                        ? 'success.main'
                        : 'error.main',
                  width: 220,
                  height: 220,
                }}
                variant={'rounded'}>
                {deletionRequest.status == 'PENDING' ? (
                  <PendingIcon sx={{width: 220, height: 220}} />
                ) : deletionRequest.status == 'APPROVED' ? (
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
                    <PrincipalLink
                      user={deletionRequest.requester}
                      servicePrincipal={deletionRequest.requester_service_principal}
                      fontWeight={500}
                    />
                  </Typography>
                  {deletionRequest.requester_service_principal != null && (
                    <Stack direction="row" sx={{justifyContent: 'center', alignItems: 'center', gap: 1, my: 1}}>
                      <Typography variant="body2" color="text.secondary">
                        Owned by
                      </Typography>
                      <ServicePrincipalOwners owners={deletionRequest.requester_service_principal.owners} />
                    </Stack>
                  )}
                  <Typography variant="h5">
                    {deletionRequest.status == 'PENDING' ? 'is requesting' : 'requested'} the deletion of the {kind}
                  </Typography>
                  <Typography variant="h4">
                    <TargetLink deletionRequest={deletionRequest} fontWeight={500} />
                  </Typography>
                </Grid>
                <Divider orientation="vertical" flexItem sx={{mr: '-1px'}} />
                <Grid
                  sx={{display: 'flex', flexDirection: 'column', justifyContent: 'center', textAlign: 'center'}}
                  size={4}>
                  <Typography variant="h6">Status</Typography>
                  <Typography variant="h4">
                    <b>{deletionRequest.status}</b>
                  </Typography>
                </Grid>
              </Grid>
            </Paper>
          </Grid>
          <Grid size={12}>
            <Timeline sx={{[`& .${timelineOppositeContentClasses.root}`]: {flex: 0.1}}}>
              <TimelineItem>
                <TimelineOppositeContent sx={{m: 'auto 0'}} align="right">
                  <span title={deletionRequest.created_at ?? undefined}>
                    {dayjs(deletionRequest.created_at).startOf('second').fromNow()}
                  </span>
                </TimelineOppositeContent>
                <TimelineSeparator>
                  <TimelineConnector />
                  <TimelineDot color="primary">
                    <DeletionRequestIcon />
                  </TimelineDot>
                  <TimelineConnector />
                </TimelineSeparator>
                <TimelineContent>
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
                    <Typography variant="body2" sx={{pt: 1}}>
                      <b>Reason:</b>{' '}
                      {deletionRequest.request_reason ? deletionRequest.request_reason : 'No reason given'}
                    </Typography>
                  </Paper>
                </TimelineContent>
              </TimelineItem>
              <TimelineItem>
                <TimelineOppositeContent sx={{m: 'auto 0'}} align="right">
                  {deletionRequest.resolved_at != null ? (
                    <span title={deletionRequest.resolved_at}>
                      {dayjs(deletionRequest.resolved_at).startOf('second').fromNow()}
                    </span>
                  ) : null}
                </TimelineOppositeContent>
                <TimelineSeparator>
                  <TimelineConnector />
                  {deletionRequest.status == 'PENDING' ? (
                    <TimelineDot color="primary">
                      <PendingIcon />
                    </TimelineDot>
                  ) : deletionRequest.status == 'APPROVED' ? (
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
                  {deletionRequest.status == 'PENDING' ? (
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
                              <FormControl margin="normal" fullWidth>
                                <TextFieldElement
                                  label={
                                    ownRequest
                                      ? 'Why? (provide a reason)'
                                      : `Why is this ${kind} deletion approved or rejected? (provide a reason)`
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
                                    disabled={submitting}
                                    onClick={() => (approved.current = true)}>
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
                                  onClick={() => (approved.current = false)}>
                                  {ownRequest ? 'Withdraw' : 'Reject'}
                                </Button>
                                {submitting ? <CircularProgress sx={{mx: 2}} size={40} /> : null}
                              </FormControl>
                            </FormContainer>
                          </Paper>
                        </Box>
                      ) : null}
                      {!canApprove ? (
                        <RequestReviewers reviewers={reviewers} groupName={group?.name} appName={appName} />
                      ) : null}
                    </>
                  ) : (
                    <Paper sx={{p: 2, my: 2}}>
                      <Typography variant="body1">
                        {deletionRequest.resolver_service_principal != null || deletionRequest.resolver != null ? (
                          <b>
                            <PrincipalLink
                              user={deletionRequest.resolver}
                              servicePrincipal={deletionRequest.resolver_service_principal}
                              showEmail
                            />
                          </b>
                        ) : (
                          <b>Access</b>
                        )}
                        {deletionRequest.status == 'APPROVED' ? (
                          <>
                            {` approved the request and deleted the ${kind} `}
                            <b>
                              <TargetLink deletionRequest={deletionRequest} />
                            </b>
                            {'.'}
                          </>
                        ) : (
                          ' rejected the request.'
                        )}
                      </Typography>
                      <Typography variant="body2" sx={{pt: 1}}>
                        <b>Reason:</b>{' '}
                        {deletionRequest.resolution_reason ? deletionRequest.resolution_reason : 'No reason given'}
                      </Typography>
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
