import React from 'react';

import {Link as RouterLink, useNavigate, useParams} from 'react-router-dom';

import Box from '@mui/material/Box';
import Chip from '@mui/material/Chip';
import Container from '@mui/material/Container';
import Divider from '@mui/material/Divider';
import Grid from '@mui/material/Grid';
import Link from '@mui/material/Link';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Table from '@mui/material/Table';
import TableBody from '@mui/material/TableBody';
import TableCell from '@mui/material/TableCell';
import TableContainer from '@mui/material/TableContainer';
import TableFooter from '@mui/material/TableFooter';
import TableHead from '@mui/material/TableHead';
import TableRow from '@mui/material/TableRow';
import Typography from '@mui/material/Typography';
import useMediaQuery from '@mui/material/useMediaQuery';
import {useTheme} from '@mui/material/styles';

import DeleteIcon from '@mui/icons-material/Close';
import Disabled from '@mui/icons-material/PauseCircle';
import Enabled from '@mui/icons-material/TaskAlt';
import TagIcon from '@mui/icons-material/LocalOffer';

import {useTagById, useGroupByIdPut, useAppByIdPut, GroupByIdPutRequestBody} from '../../api/apiComponents';
import {
  AppDetail,
  AppGroupDetail,
  AppTagMapDetail,
  GroupDetail,
  OktaGroupTagMapDetail,
  TagDetail,
  UpdateAppBody,
} from '../../api/apiSchemas';

import {useCurrentUser} from '../../authentication';
import {isAccessAdmin} from '../../authorization';
import ChangeTitle from '../../tab-title';
import AddApps from './AddApps';
import AddGroups from './AddGroups';
import CreateUpdateTag from './CreateUpdate';
import NotFound from '../NotFound';
import Loading from '../../components/Loading';
import DeleteTag from './Delete';
import {EmptyListEntry} from '../../components/EmptyListEntry';
import {ConfirmIconButton} from '../../components/rows/InlineConfirm';
import MarkdownDescription from '../../components/MarkdownDescription';
import {HeaderActionBar} from '../../components/HeaderActions';
import {RowSection} from '../../components/rows/DetailRows';
import {TagConstraintRows, TaggedAppRows, TaggedGroupRows} from './TagRows';
import TagConstraintList from './TagConstraintList';
import {NO_CONSTRAINTS_NOTE, SCOPE_LABELS, byConstraintOrder, isConstraintInForce} from '../../constraintCopy';

export default function ReadTag() {
  const currentUser = useCurrentUser();

  const {id} = useParams();
  const navigate = useNavigate();

  const {data, isError, isLoading} = useTagById({
    pathParams: {tagId: id ?? ''},
  });

  const updateApp = useAppByIdPut({
    onSuccess: () => navigate(0),
  });

  const updateGroup = useGroupByIdPut({
    onSuccess: () => navigate(0),
  });

  // Below `md` the constraints, apps and groups are rows rather than tables at least 650px wide.
  const compact = useMediaQuery(useTheme().breakpoints.down('md'), {noSsr: true});

  if (isError) {
    return <NotFound />;
  }

  if (isLoading) {
    return <Loading />;
  }

  const tag = data ?? ({} as TagDetail);

  // Resolves once the change saves, which reloads the page. The confirm that asked shows why if it fails.
  const removeTagFromApp = (appToRemove: AppDetail, tagId: string) => {
    const app: UpdateAppBody = {
      name: appToRemove.name,
      description: appToRemove.description,
      tags_to_remove: [tagId],
    };

    return updateApp.mutateAsync({
      body: app,
      pathParams: {appId: appToRemove?.id ?? ''},
    });
  };

  // Resolves once the change saves, which reloads the page. The confirm that asked shows why if it fails.
  const removeTagFromGroup = (groupToRemove: GroupDetail, tagId: string) => {
    const group = {
      name: groupToRemove.name,
      description: groupToRemove.description,
      type: groupToRemove.type,
      tags_to_remove: [tagId],
    } as GroupByIdPutRequestBody;

    switch (groupToRemove.type) {
      case 'okta_group':
        break;
      case 'role_group':
        break;
      case 'app_group': {
        const appGroup = group as AppGroupDetail;
        appGroup.app_id = (groupToRemove as AppGroupDetail).app?.id ?? '';
        break;
      }
    }

    return updateGroup.mutateAsync({
      body: group,
      pathParams: {groupId: groupToRemove?.id ?? ''},
    });
  };

  // `?? true`, not `Boolean(...)`: the field is optional in the generated type
  // and the server default is `true`, so coercing `undefined` would describe the
  // opposite of what an older tag actually does.
  const propagateToRoles = tag.propagate_to_roles ?? true;

  // Only constraints actually in force. The tag form writes all four boolean
  // keys on every save, so a typical tag stores several switched off; listing
  // those as rows reading "No" pads the table with non-constraints. Filtered on
  // `!== false`, the same test `_constraint_entry` uses in `api/models/tag.py`:
  // only a flag can be switched off, and a falsy *number* is the tightest
  // possible limit rather than the absence of one.
  const constraintsInForce = Object.keys(tag.constraints ?? {})
    .filter((key) => isConstraintInForce(tag.constraints![key] as number | boolean))
    .sort(byConstraintOrder);

  const hasActions = tag != null && tag.deleted_at == null && isAccessAdmin(currentUser);
  return (
    <React.Fragment>
      <ChangeTitle title={`${tag.name} Tag`} />
      <Container maxWidth="lg" sx={{my: 4}}>
        {compact ? (
          <Stack sx={{gap: 2}}>
            <Paper sx={{p: 2}}>
              <Stack sx={{gap: 1}}>
                <Stack direction="row" useFlexGap sx={{gap: 1, alignItems: 'center', flexWrap: 'wrap'}}>
                  <TagIcon sx={{color: 'text.accent'}} />
                  <Typography variant="h5" component="h1" sx={{fontWeight: 500, overflowWrap: 'anywhere'}}>
                    {tag.name}
                  </Typography>
                  {tag.enabled ? (
                    <Chip color="primary" size="small" icon={<Enabled />} label="Enabled" />
                  ) : (
                    <Chip
                      size="small"
                      icon={<Disabled />}
                      label="Disabled"
                      sx={{bgcolor: (theme) => theme.palette.action.disabledBackground}}
                    />
                  )}
                </Stack>
                <MarkdownDescription description={tag.description} sx={{mx: 0, px: 0}} />
              </Stack>
              {hasActions && (
                <>
                  <Divider sx={{mt: 2, mx: -2}} />
                  <HeaderActionBar>
                    <CreateUpdateTag currentUser={currentUser} tag={tag} />
                    <DeleteTag currentUser={currentUser} tag={tag} />
                  </HeaderActionBar>
                </>
              )}
            </Paper>
            <RowSection
              title="Constraints"
              description={
                constraintsInForce.length === 0 ? (
                  NO_CONSTRAINTS_NOTE
                ) : (
                  <Chip
                    size="small"
                    label={'Scope: ' + (propagateToRoles ? SCOPE_LABELS.roles : SCOPE_LABELS.groupsOnly)}
                    color={propagateToRoles ? 'primary' : 'default'}
                    sx={{height: 'auto', py: 0.25, '& .MuiChip-label': {whiteSpace: 'normal'}}}
                  />
                )
              }>
              {constraintsInForce.length > 0 && (
                <TagConstraintRows
                  constraintKeys={constraintsInForce}
                  constraints={tag.constraints!}
                  propagateToRoles={propagateToRoles}
                />
              )}
            </RowSection>
            <RowSection
              title="Apps with Tag"
              count={tag.active_app_tags?.length ?? 0}
              actions={<AddApps currentUser={currentUser} tag={tag} />}>
              <TaggedAppRows
                tag={tag}
                items={tag.active_app_tags ?? []}
                canRemove={isAccessAdmin(currentUser)}
                onRemove={(tagMap) => removeTagFromApp(tagMap.active_app!, tag.id)}
              />
            </RowSection>
            <RowSection
              title="Groups with Tag"
              count={tag.active_group_tags?.length ?? 0}
              actions={<AddGroups currentUser={currentUser} tag={tag} />}>
              <TaggedGroupRows
                tag={tag}
                items={tag.active_group_tags ?? []}
                canRemove={isAccessAdmin(currentUser)}
                onRemove={(tagMap) => removeTagFromGroup(tagMap.active_group! as unknown as GroupDetail, tag.id)}
              />
            </RowSection>
          </Stack>
        ) : (
          <Grid container spacing={3}>
            <Grid size={12}>
              <Paper sx={{p: 2}}>
                <Stack
                  direction="column"
                  sx={{
                    gap: 2,
                  }}>
                  <Stack
                    direction="column"
                    sx={{
                      alignItems: 'center',
                      gap: 1,
                      wordBreak: 'break-word',
                    }}>
                    <Typography
                      variant="h3"
                      sx={{
                        textAlign: 'center',
                      }}>
                      {tag.name}
                    </Typography>
                    <MarkdownDescription description={tag.description} />
                    {tag.enabled ? (
                      <Box>
                        <Chip color="primary" icon={<Enabled />} label="Enabled" sx={{marginTop: '10px'}} />
                      </Box>
                    ) : (
                      <Box>
                        <Chip
                          icon={<Disabled />}
                          label="Disabled"
                          sx={{
                            marginTop: '10px',
                            bgcolor: (theme) => theme.palette.action.disabledBackground,
                          }}
                        />
                      </Box>
                    )}
                  </Stack>
                  {hasActions && (
                    <>
                      <Divider />
                      <HeaderActionBar>
                        <CreateUpdateTag currentUser={currentUser} tag={tag} />
                        <DeleteTag currentUser={currentUser} tag={tag} />
                      </HeaderActionBar>
                    </>
                  )}
                </Stack>
              </Paper>
            </Grid>
            <Grid size={12}>
              <Paper sx={{p: 2}}>
                <Stack
                  direction="row"
                  spacing={1}
                  useFlexGap
                  sx={{
                    alignItems: 'center',
                    flexWrap: 'wrap',
                  }}>
                  <Typography
                    variant="h6"
                    sx={{
                      color: 'text.accent',
                    }}>
                    Constraints
                  </Typography>
                  {constraintsInForce.length > 0 && (
                    <Chip
                      size="small"
                      label={'Scope: ' + (propagateToRoles ? SCOPE_LABELS.roles : SCOPE_LABELS.groupsOnly)}
                      color={propagateToRoles ? 'primary' : 'default'}
                    />
                  )}
                </Stack>
                {constraintsInForce.length === 0 ? (
                  // A tag that constrains nothing gets the sentence alone. A list whose
                  // only entry explains that it has no entries is worse than no list.
                  <Typography variant="body2" sx={{marginTop: '4px'}}>
                    {NO_CONSTRAINTS_NOTE}
                  </Typography>
                ) : (
                  <TagConstraintList
                    constraintKeys={constraintsInForce}
                    constraints={tag.constraints!}
                    propagateToRoles={propagateToRoles}
                  />
                )}
              </Paper>
            </Grid>
            <Grid size={12}>
              <TableContainer component={Paper}>
                <Table sx={{minWidth: 650}} size="small" aria-label="apps with tag">
                  <TableHead>
                    <TableRow>
                      <TableCell colSpan={2}>
                        <Stack direction="row" spacing={1} sx={{display: 'flex', alignItems: 'center'}}>
                          <Typography
                            variant="h6"
                            sx={{
                              color: 'text.accent',
                            }}>
                            Apps with Tag
                          </Typography>
                        </Stack>
                      </TableCell>
                      <TableCell align="right">
                        <Stack
                          direction="row"
                          spacing={1}
                          sx={{
                            justifyContent: 'flex-end',
                          }}>
                          <AddApps currentUser={currentUser} tag={tag} />
                        </Stack>
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>Name</TableCell>
                      <TableCell colSpan={2}>
                        <Grid container>
                          <Grid size={12}>
                            <Box
                              sx={{
                                display: 'flex',
                                justifyContent: 'flex-end',
                                alignItems: 'right',
                              }}>
                              <Divider sx={{mx: 2}} orientation="vertical" flexItem />
                              Total: {tag.active_app_tags ? tag.active_app_tags.length : 0}
                            </Box>
                          </Grid>
                        </Grid>
                      </TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {tag.active_app_tags && tag.active_app_tags.length > 0 ? (
                      tag.active_app_tags.map((tagMap: AppTagMapDetail) => (
                        <TableRow key={'taggedapps' + tagMap.active_app?.id}>
                          <TableCell colSpan={2}>
                            <Link
                              to={`/apps/${tagMap.active_app?.name}`}
                              sx={{
                                textDecoration: 'none',
                                color: 'inherit',
                              }}
                              component={RouterLink}>
                              {tagMap.active_app?.name}
                            </Link>
                          </TableCell>
                          <TableCell align="right">
                            {isAccessAdmin(currentUser) ? (
                              <ConfirmIconButton
                                aria-label="remove tag"
                                message={
                                  <>
                                    Remove tag <b>{tag.name}</b> from <b>{tagMap.active_app?.name}</b>?
                                  </>
                                }
                                onConfirm={() => removeTagFromApp(tagMap.active_app!, tag.id)}>
                                <DeleteIcon />
                              </ConfirmIconButton>
                            ) : null}
                          </TableCell>
                        </TableRow>
                      ))
                    ) : (
                      <EmptyListEntry cellProps={{colSpan: 3}} />
                    )}
                  </TableBody>
                  <TableFooter>
                    <TableRow />
                  </TableFooter>
                </Table>
              </TableContainer>
            </Grid>
            <Grid size={12}>
              <TableContainer component={Paper}>
                <Table sx={{minWidth: 650}} size="small" aria-label="group owners">
                  <TableHead>
                    <TableRow>
                      <TableCell colSpan={3}>
                        <Stack direction="row" spacing={1} sx={{display: 'flex', alignItems: 'center'}}>
                          <Typography
                            variant="h6"
                            sx={{
                              color: 'text.accent',
                            }}>
                            Groups with Tag
                          </Typography>
                        </Stack>
                      </TableCell>
                      <TableCell align="right">
                        <Stack
                          direction="row"
                          spacing={1}
                          sx={{
                            justifyContent: 'flex-end',
                          }}>
                          <AddGroups currentUser={currentUser} tag={tag} />
                        </Stack>
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>Name</TableCell>
                      <TableCell>Group Type</TableCell>
                      <TableCell colSpan={2}>
                        <Grid container>
                          <Grid size={3}>Direct or via App</Grid>
                          <Grid size={9}>
                            <Box
                              sx={{
                                display: 'flex',
                                justifyContent: 'flex-end',
                                alignItems: 'right',
                              }}>
                              <Divider sx={{mx: 2}} orientation="vertical" flexItem />
                              Total: {tag.active_group_tags ? tag.active_group_tags.length : 0}
                            </Box>
                          </Grid>
                        </Grid>
                      </TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {tag.active_group_tags && tag.active_group_tags.length > 0 ? (
                      tag.active_group_tags.map((tagMap: OktaGroupTagMapDetail) => (
                        <TableRow
                          key={
                            'taggedgroups' +
                            tagMap.active_group?.id +
                            (tagMap.active_app_tag_mapping ? 'app' : 'direct')
                          }>
                          <TableCell>
                            <Link
                              to={`/groups/${tagMap.active_group?.name}`}
                              sx={{
                                textDecoration: 'none',
                                color: 'inherit',
                              }}
                              component={RouterLink}>
                              {tagMap.active_group?.name}
                            </Link>
                          </TableCell>
                          <TableCell>
                            {tagMap.active_group?.type == 'role_group'
                              ? 'Role Group'
                              : tagMap.active_group?.type == 'app_group'
                                ? 'App Group'
                                : 'Group'}
                          </TableCell>
                          <TableCell>
                            {tagMap.active_app_tag_mapping ? (
                              <Chip
                                key={'group' + tagMap.active_group?.id}
                                label={(tagMap.active_group as AppGroupDetail).app?.name}
                                color="primary"
                                variant="outlined"
                              />
                            ) : (
                              <Chip key={'group' + tagMap.active_group?.id} label="Direct" color="primary" />
                            )}
                          </TableCell>
                          <TableCell align="right">
                            {isAccessAdmin(currentUser) && !tagMap.active_app_tag_mapping ? (
                              <ConfirmIconButton
                                aria-label="remove tag"
                                message={
                                  <>
                                    Remove tag <b>{tag.name}</b> from <b>{tagMap.active_group?.name}</b>?
                                  </>
                                }
                                onConfirm={() =>
                                  removeTagFromGroup(tagMap.active_group! as unknown as GroupDetail, tag.id)
                                }>
                                <DeleteIcon />
                              </ConfirmIconButton>
                            ) : null}
                          </TableCell>
                        </TableRow>
                      ))
                    ) : (
                      <EmptyListEntry cellProps={{colSpan: 4}} />
                    )}
                  </TableBody>
                  <TableFooter>
                    <TableRow />
                  </TableFooter>
                </Table>
              </TableContainer>
            </Grid>
          </Grid>
        )}
      </Container>
    </React.Fragment>
  );
}
