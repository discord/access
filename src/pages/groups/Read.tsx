import React from 'react';
import {Link as RouterLink, useParams, useNavigate} from 'react-router-dom';

import Box from '@mui/material/Box';
import Chip from '@mui/material/Chip';
import Container from '@mui/material/Container';
import Divider from '@mui/material/Divider';
import Grid from '@mui/material/Grid';
import IconButton from '@mui/material/IconButton';
import Link from '@mui/material/Link';
import Pagination from '@mui/material/Pagination';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Table from '@mui/material/Table';
import TableBody from '@mui/material/TableBody';
import TableCell from '@mui/material/TableCell';
import TableContainer from '@mui/material/TableContainer';
import TableHead from '@mui/material/TableHead';
import TableRow from '@mui/material/TableRow';
import TableFooter from '@mui/material/TableFooter';
import Typography from '@mui/material/Typography';
import useMediaQuery from '@mui/material/useMediaQuery';
import {useTheme} from '@mui/material/styles';

import AuditGroupIcon from '@mui/icons-material/History';
import AuditRoleIcon from '@mui/icons-material/Diversity2';
import IdpLinkButton from '../../components/IdpLinkButton';
import {idpGroupUrl} from '../../config/idpLink';
import DeleteIcon from '@mui/icons-material/Close';
import GroupIcon from '@mui/icons-material/People';
import TagIcon from '@mui/icons-material/LocalOffer';

import {useCurrentUser} from '../../authentication';
import ChangeTitle from '../../tab-title';
import CreateUpdateGroup from './CreateUpdate';
import DeleteGroup from './Delete';
import AddUsers from './AddUsers';
import AddRoles from './AddRoles';
import ExternallyManaged from './ExternallyManaged';
import AddGroups from '../roles/AddGroups';
import CreateRequest from '../requests/Create';
import RemoveGroupsDialog, {RemoveGroupsDialogParameters} from '../roles/RemoveGroups';
import RemoveOwnDirectAccessDialog, {RemoveOwnDirectAccessDialogParameters} from './RemoveOwnDirectAccess';
import NotFound from '../NotFound';
import Loading from '../../components/Loading';
import Ending from '../../components/Ending';
import MarkdownDescription from '../../components/MarkdownDescription';
import {groupBy, displayGroupType, displayUserName, pluginDataEntry} from '../../helpers';
import {
  useAppById,
  useAppGroupLifecyclePluginGroupStatusProps,
  useAppGroupsById,
  useGroupById,
  useGroupMemberDetailsById,
  useGroupMembersByIdPut,
} from '../../api/apiComponents';
import {
  isPluginStatusPending,
  RECONCILE_POLL_INTERVAL_MS,
  RECONCILE_POLL_WINDOW_MS,
} from '../../components/pluginStatus';
import {
  AppDetail,
  GroupDetail,
  OktaGroupTagMapDetail,
  OktaUserGroupMemberDetail,
  RoleGroupMapDetail,
  AppGroupDetail,
  RoleGroupDetail,
  GroupMember,
} from '../../api/apiSchemas';
import {
  canManageGroup,
  canManageGroupOwnership,
  isAccessAdmin,
  isExternallyManagedRole,
  managesOwnership,
} from '../../authorization';
import {EmptyListEntry} from '../../components/EmptyListEntry';
import {Diversity3 as RoleIcon} from '@mui/icons-material';
import AppLinkButton from './AppLinkButton';
import AvatarButton from '../../components/AvatarButton';
import MembershipChip, {removeDirectAccessMessage} from '../../components/MembershipChip';
import {ConfirmIconButton} from '../../components/rows/InlineConfirm';
import AppGroupLifecyclePluginData from '../../components/AppGroupLifecyclePluginData';
import EffectiveConstraints from '../../components/EffectiveConstraints';
import DebouncedSearchField from '../../components/DebouncedSearchField';
import {HeaderAction, HeaderActionBar} from '../../components/HeaderActions';
import {MemberRows} from './MemberRows';
import {MemberRemovalHandlers} from '../../components/rows/AccessPathLine';
import {RowSection} from '../../components/rows/DetailRows';
import {TagChip} from '../../components/rows/RowChips';
import {countOf} from '../../components/AddDialogLayout';
import {RoleGroupRows} from '../roles/RoleGroupRows';

function sortGroupMembers(
  [, aUsers]: [string, Array<OktaUserGroupMemberDetail>],
  [, bUsers]: [string, Array<OktaUserGroupMemberDetail>],
): number {
  // compare using the email of the user for the membership list
  const aEmail = aUsers[0].active_user?.email ?? '';
  const bEmail = bUsers[0].active_user?.email ?? '';
  return aEmail.localeCompare(bEmail);
}

function sortOktaUserGroupMembers(aMember: OktaUserGroupMemberDetail, bMember: OktaUserGroupMemberDetail): number {
  // compare using the name of the active role group, treating no active role group as the first element
  const aName = aMember.active_role_group_mapping?.active_role_group?.name ?? '';
  const bName = bMember.active_role_group_mapping?.active_role_group?.name ?? '';
  return aName.localeCompare(bName);
}

function sortRoleGroups(
  [, aGroups]: [string, Array<RoleGroupMapDetail>],
  [, bGroups]: [string, Array<RoleGroupMapDetail>],
): number {
  const aName = aGroups[0].active_group?.name ?? '';
  const bName = bGroups[0].active_group?.name ?? '';
  return aName.localeCompare(bName);
}

export default function ReadGroup() {
  const currentUser = useCurrentUser();
  const theme = useTheme();

  const {id} = useParams();
  const navigate = useNavigate();

  const [removeGroupsFromRoleDialogOpen, setRemoveGroupsFromRoleDialogOpen] = React.useState(false);
  const [removeGroupsFromRoleDialogParameters, setRemoveGroupsFromRoleDialogParameters] =
    React.useState<RemoveGroupsDialogParameters>({} as RemoveGroupsDialogParameters);

  const [removeOwnDirectAccessDialogOpen, setRemoveOwnDirectAccessDialogOpen] = React.useState(false);
  const [removeOwnDirectAccessDialogParameters, setRemoveOwnDirectAccessDialogParameters] =
    React.useState<RemoveOwnDirectAccessDialogParameters>({} as RemoveOwnDirectAccessDialogParameters);

  // App-group lifecycle hooks run in a background task after the response, so a group that was
  // just created or edited gets here before its plugin has reported anything. Poll until it does.
  //
  // State, not a ref: the signal is derived from data fetched further down this component, so it
  // is only known after the first render. react-query re-reads refetchInterval when its options
  // change, and a ref mutation does not re-render — so a ref here would set the flag and never be
  // looked at again.
  const [reconcilePollInterval, setReconcilePollInterval] = React.useState<number | false>(false);
  const reconcilePollStartedAtRef = React.useRef<number | null>(null);

  const {data, isError, isLoading} = useGroupById(
    {
      pathParams: {groupId: id ?? ''},
    },
    {
      refetchInterval: reconcilePollInterval,
    },
  );

  const group = data ?? ({} as GroupDetail);

  const {data: appData} = useAppById(
    {
      pathParams: {
        appId: ((group ?? {}) as AppGroupDetail).app?.id ?? '',
      },
    },
    {
      enabled: group.type == 'app_group',
    },
  );

  const app = appData ?? ({} as AppDetail);

  const lifecyclePluginId = app?.app_group_lifecycle_plugin ?? '';
  const {data: lifecycleStatusProperties} = useAppGroupLifecyclePluginGroupStatusProps(
    {pathParams: {pluginId: lifecyclePluginId}},
    {enabled: !!lifecyclePluginId},
  );

  const reconcilePending = isPluginStatusPending(
    lifecycleStatusProperties,
    pluginDataEntry((group as AppGroupDetail).plugin_data, lifecyclePluginId)?.status,
  );

  // Restart the window when the page moves to a different group.
  React.useEffect(() => {
    reconcilePollStartedAtRef.current = null;
  }, [id]);

  React.useEffect(() => {
    if (!reconcilePending) {
      reconcilePollStartedAtRef.current = null;
      setReconcilePollInterval(false);
      return;
    }
    reconcilePollStartedAtRef.current ??= Date.now();
    // Bounded, and `data` is a dependency so each completed poll re-checks the window and the
    // polling stops on its own. Re-setting the same value is a no-op render, so this can't loop.
    const withinWindow = Date.now() - reconcilePollStartedAtRef.current < RECONCILE_POLL_WINDOW_MS;
    setReconcilePollInterval(withinWindow ? RECONCILE_POLL_INTERVAL_MS : false);
  }, [reconcilePending, data]);

  // Owners and members are no longer inlined on the group payload. Owners (and
  // the app's owner groups, for app groups) are small and fetched whole;
  // members are paginated so a large group can't materialize every row at once.
  const {data: appOwnerGroupsData} = useAppGroupsById(
    {
      pathParams: {appId: ((group ?? {}) as AppGroupDetail).app?.id ?? ''},
      queryParams: {owner: true},
    },
    {
      enabled: group.type == 'app_group',
    },
  );

  // Owners are few and rendered un-paginated, so fetch them whole (a large
  // `size`) rather than letting the default page size silently cap them.
  const {data: groupOwnerData} = useGroupMemberDetailsById(
    {
      pathParams: {groupId: id ?? ''},
      queryParams: {owner: true, size: 100},
    },
    {
      enabled: id != null,
    },
  );

  // App owners = the owners of the app's owner group. The app-groups payload
  // only carries counts now, so fetch that group's owners explicitly (apps have
  // a single App-<name>-Owners group).
  const appOwnerGroupId = appOwnerGroupsData?.items?.[0]?.id ?? '';
  const {data: appOwnerMemberData} = useGroupMemberDetailsById(
    {pathParams: {groupId: appOwnerGroupId}, queryParams: {owner: true, size: 100}},
    {enabled: appOwnerGroupId !== ''},
  );

  // Members page MEMBER_PAGE_SIZE at a time via the page-number control below.
  const [memberPage, setMemberPage] = React.useState(1);
  // Member search is computed server-side (member-details `q` param) so a large
  // paginated group can be searched by name/email without loading every row.
  const [memberSearchQuery, setMemberSearchQuery] = React.useState('');
  // Below `md` the owner and member tables, at least 650px wide, become rows.
  const compact = useMediaQuery(theme.breakpoints.down('md'), {noSsr: true});
  // Reset page and search when the group changes (component is reused across
  // /groups/:id and /roles/:id), and when the layout crosses `md`, where the
  // search field is a different one that starts empty.
  React.useEffect(() => {
    setMemberPage(1);
    setMemberSearchQuery('');
  }, [id, compact]);
  // A new search returns a different, usually smaller result set, so jump back
  // to the first page rather than stranding the user on a now-empty page. The
  // search field is uncontrolled and only emits on keystrokes, so this can't
  // reset the page out from under someone paging through results.
  const handleMemberSearchChange = React.useCallback((q: string) => {
    setMemberSearchQuery(q);
    setMemberPage(1);
  }, []);
  const {data: groupMemberData} = useGroupMemberDetailsById(
    {
      pathParams: {groupId: id ?? ''},
      queryParams: Object.assign(
        {owner: false, page: memberPage, size: 100},
        memberSearchQuery ? {q: memberSearchQuery} : null,
      ),
    },
    {enabled: id != null},
  );
  // The header counts every member, whatever the member search shows. With no search, on the first
  // page, these are the list's own variables, so the count costs no request of its own.
  const {data: everyMemberData} = useGroupMemberDetailsById(
    {
      pathParams: {groupId: id ?? ''},
      queryParams: {owner: false, page: 1, size: 100},
    },
    {enabled: id != null},
  );

  const putGroupUsers = useGroupMembersByIdPut({
    onSuccess: () => navigate(0),
  });

  if (isError) {
    return <NotFound />;
  }

  if (isLoading) {
    return <Loading />;
  }

  const appOwnershipsArray = appOwnerMemberData?.items ?? [];
  // set of app owner ids
  const appOwnershipSet: Set<string> = appOwnershipsArray.reduce(
    (out: Set<string>, user: OktaUserGroupMemberDetail) => {
      out.add(user.active_user!.id);
      return out;
    },
    new Set<string>(),
  );

  const groupOwnershipRows = groupOwnerData?.items ?? [];
  const directRoleOwnerships: Set<string> = groupOwnershipRows.reduce(
    (out: Set<string>, user: OktaUserGroupMemberDetail) => {
      out.add(user.active_user!.id);
      return out;
    },
    new Set<string>(),
  );

  const allOwnerships: Set<OktaUserGroupMemberDetail> = new Set(groupOwnershipRows);
  appOwnershipsArray.forEach((user: OktaUserGroupMemberDetail) => {
    if (!directRoleOwnerships.has(user.active_user!.id)) {
      allOwnerships.add(user);
    }
  });

  const ownerships = groupBy(Array.from(allOwnerships), (m: OktaUserGroupMemberDetail) => m.active_user?.id);

  const memberships = groupBy(groupMemberData?.items ?? [], (m: OktaUserGroupMemberDetail) => m.active_user?.id);
  const totalMemberRows = groupMemberData?.total ?? 0;
  const memberPageCount = groupMemberData?.pages ?? 0;

  let role_associated_group_owners: Record<string, RoleGroupMapDetail[]> = {};
  let role_associated_group_members: Record<string, RoleGroupMapDetail[]> = {};
  if (group.type == 'role_group') {
    role_associated_group_owners = groupBy(
      (group as RoleGroupDetail).active_role_associated_group_owner_mappings,
      (g) => g.active_group?.id,
    );
    role_associated_group_members = groupBy(
      (group as RoleGroupDetail).active_role_associated_group_member_mappings,
      (g) => g.active_group?.id,
    );
  }

  const groupOwner = group.is_managed && canManageGroup(currentUser, group);
  // Owners of an externally managed role are managed in Access even though its members are not.
  const ownershipManager = canManageGroupOwnership(currentUser, group);

  // Resolves once the removal saves, which reloads the page. The confirm that asked shows why if it fails.
  const removeDirectUserFromGroup = (userId: string, owner: boolean) => {
    const groupUsers: GroupMember = {
      members_to_add: [],
      members_to_remove: [],
      owners_to_add: [],
      owners_to_remove: [],
    };

    if (owner) {
      groupUsers.owners_to_remove = [userId];
    } else {
      groupUsers.members_to_remove = [userId];
    }

    return putGroupUsers.mutateAsync({
      body: groupUsers,
      pathParams: {groupId: group.id ?? ''},
    });
  };

  const removeGroupFromRole = (removeGroup: GroupDetail, fromRole: RoleGroupDetail, owner: boolean) => {
    setRemoveGroupsFromRoleDialogParameters({
      group: removeGroup,
      role: fromRole,
      owner: owner,
    });
    setRemoveGroupsFromRoleDialogOpen(true);
  };

  const removeOwnDirectAccess = (id: string, fromGroup: GroupDetail, owner: boolean) => {
    setRemoveOwnDirectAccessDialogParameters({
      userId: id,
      group: fromGroup,
      owner: owner,
    });
    setRemoveOwnDirectAccessDialogOpen(true);
  };

  const removalHandlers = (owner: boolean): MemberRemovalHandlers => ({
    onRemoveRole: (roleGroup) => removeGroupFromRole(group, roleGroup, owner),
    onRemoveOwnDirect: (userId) => removeOwnDirectAccess(userId, group, owner),
    onRemoveDirect: (userId) => removeDirectUserFromGroup(userId, owner),
  });

  const headerActions = (
    <>
      <CreateUpdateGroup currentUser={currentUser} group={group} />
      <DeleteGroup currentUser={currentUser} group={group} />
      <HeaderAction
        label={group.type == 'role_group' ? 'Users audit' : 'Audit'}
        aria-label="audit"
        icon={<AuditGroupIcon />}
        to={`/groups/${id}/audit`}
      />
      {group.type == 'role_group' ? (
        <HeaderAction label="Role audit" aria-label="audit" icon={<AuditRoleIcon />} to={`/roles/${id}/audit`} />
      ) : null}
      {isAccessAdmin(currentUser) && <IdpLinkButton url={idpGroupUrl(group.id)} />}
    </>
  );

  const groupCount = new Set([
    ...Object.keys(role_associated_group_owners),
    ...Object.keys(role_associated_group_members),
  ]).size;
  const summary = [
    displayGroupType(group),
    ...(group.type == 'role_group' ? [countOf(groupCount, 'group', 'groups')] : []),
    countOf(Object.keys(ownerships).length, 'owner', 'owners'),
    countOf(everyMemberData?.total ?? 0, 'member', 'members'),
  ].join(' · ');

  return (
    <React.Fragment>
      <ChangeTitle title={group.name} />
      <Container maxWidth="lg" sx={{my: 4}}>
        <Grid container spacing={3}>
          <Grid size={12}>
            {compact ? (
              <Paper sx={{p: 2}}>
                <Stack sx={{gap: 1}}>
                  <Typography variant="h5" component="h1" sx={{fontWeight: 500, overflowWrap: 'anywhere'}}>
                    {group.deleted_at != null ? (
                      <>
                        <s>{group.name}</s> is Deleted
                      </>
                    ) : (
                      group.name
                    )}
                  </Typography>
                  <Typography variant="body2" sx={{color: 'text.secondary'}}>
                    {summary}
                  </Typography>
                  <MarkdownDescription description={group.description} sx={{mx: 0, px: 0}} />
                  {(group.active_group_tags ?? []).length > 0 && (
                    <Stack direction="row" useFlexGap sx={{gap: 0.5, flexWrap: 'wrap'}}>
                      {group.active_group_tags?.map((tagMap: OktaGroupTagMapDetail) => (
                        <TagChip
                          key={'tag' + tagMap.active_tag!.id}
                          name={tagMap.active_tag!.name}
                          fromApp={tagMap.active_app_tag_mapping != null}
                          enabled={tagMap.active_tag!.enabled}
                          onClick={() => void navigate(`/tags/${tagMap.active_tag!.name}`)}
                        />
                      ))}
                    </Stack>
                  )}
                  {(group.type == 'app_group' || !group.is_managed) && (
                    <Stack direction="row" sx={{gap: 1}}>
                      {group.type == 'app_group' && <AppLinkButton group={group} />}
                      {!group.is_managed && <ExternallyManaged group={group} />}
                    </Stack>
                  )}
                </Stack>
                <Divider sx={{mt: 2, mx: -2}} />
                <HeaderActionBar>{headerActions}</HeaderActionBar>
              </Paper>
            ) : (
              <Paper sx={{p: 2}}>
                <Stack
                  direction="column"
                  sx={{
                    gap: 2,
                  }}>
                  <Stack
                    direction={{sm: 'column', md: 'row-reverse'}}
                    sx={{
                      gap: 1,
                    }}>
                    <Stack
                      direction={{sm: 'row', md: 'column'}}
                      sx={{
                        gap: 2,
                        justifyContent: 'center',
                      }}>
                      <AvatarButton
                        icon={group.type === 'role_group' ? <RoleIcon /> : <GroupIcon />}
                        text={displayGroupType(group)}
                      />
                      {group.type == 'app_group' && <AppLinkButton group={group} />}
                      {!group.is_managed && <ExternallyManaged group={group} />}
                    </Stack>
                    <Stack
                      direction="column"
                      sx={{
                        alignItems: 'center',
                        justifyContent: 'center',
                        gap: 1,
                        flexGrow: 1,
                        paddingLeft: {sm: 0, md: '100px'},
                        wordBreak: 'break-word',
                      }}>
                      <Typography variant="h3" align="center">
                        {group.deleted_at != null ? (
                          <>
                            <s>{group.name}</s> is Deleted
                          </>
                        ) : (
                          group.name
                        )}
                      </Typography>
                      <MarkdownDescription description={group.description} />
                      <Box>
                        {group.active_group_tags?.map((tagMap: OktaGroupTagMapDetail) => (
                          <Chip
                            key={'tag' + tagMap.active_tag!.id}
                            label={tagMap.active_tag!.name}
                            color="primary"
                            onClick={() => void navigate(`/tags/${tagMap.active_tag!.name}`)}
                            variant={tagMap.active_app_tag_mapping ? 'outlined' : 'filled'}
                            icon={<TagIcon />}
                            sx={{
                              margin: '10px 2px 0 2px',
                              bgcolor: (theme) =>
                                tagMap.active_tag!.enabled ? 'primary' : theme.palette.action.disabled,
                            }}
                          />
                        ))}
                      </Box>
                    </Stack>
                  </Stack>
                  <Divider />
                  <HeaderActionBar>{headerActions}</HeaderActionBar>
                </Stack>
              </Paper>
            )}
          </Grid>
          {/* The panel renders nothing when nothing applies, but the grid item
              around it still costs its own 24px of padding -- a gap on every
              group with no constraints, which is most of them. Hence the
              condition here as well as inside the component. */}
          {(group.effective_constraints ?? []).length > 0 && (
            <Grid size={12}>
              <EffectiveConstraints constraints={group.effective_constraints ?? []} />
            </Grid>
          )}
          {group.type === 'app_group' && app?.app_group_lifecycle_plugin && (
            <Grid size={12}>
              <AppGroupLifecyclePluginData
                entityType="group"
                pluginId={app.app_group_lifecycle_plugin}
                currentConfig={pluginDataEntry(group?.plugin_data, app.app_group_lifecycle_plugin)?.configuration || {}}
                currentStatus={pluginDataEntry(group?.plugin_data, app.app_group_lifecycle_plugin)?.status || {}}
              />
            </Grid>
          )}
          {group.type == 'role_group' && compact ? (
            <>
              <Grid size={12}>
                <RowSection
                  title="Groups Owned by Role Membership"
                  count={Object.keys(role_associated_group_owners).length}
                  actions={<AddGroups currentUser={currentUser} group={group} owner={true} />}>
                  <RoleGroupRows
                    role={group}
                    owner={true}
                    groups={Object.entries(role_associated_group_owners).sort(sortRoleGroups)}
                    canRemove={(roleGroup) => ownershipManager || canManageGroup(currentUser, roleGroup)}
                    onRemove={(roleGroup) => removeGroupFromRole(roleGroup, group, true)}
                  />
                </RowSection>
              </Grid>
              <Grid size={12}>
                <RowSection
                  title="Groups with Members granted by Role Membership"
                  count={Object.keys(role_associated_group_members).length}
                  actions={<AddGroups currentUser={currentUser} group={group} owner={false} />}>
                  <RoleGroupRows
                    role={group}
                    owner={false}
                    groups={Object.entries(role_associated_group_members).sort(sortRoleGroups)}
                    canRemove={(roleGroup) => ownershipManager || canManageGroup(currentUser, roleGroup)}
                    onRemove={(roleGroup) => removeGroupFromRole(roleGroup, group, false)}
                  />
                </RowSection>
              </Grid>
            </>
          ) : group.type == 'role_group' ? (
            <>
              <Grid size={{xs: 12, md: 6}}>
                <TableContainer component={Paper}>
                  <Table sx={{minWidth: 325}} size="small" aria-label="groups owned by role membership">
                    <TableHead>
                      <TableRow>
                        <TableCell>
                          <Typography
                            variant="h6"
                            sx={{
                              color: 'text.accent',
                            }}>
                            Groups Owned by Role Membership
                          </Typography>
                        </TableCell>
                        <TableCell align="right" colSpan={2}>
                          <AddGroups currentUser={currentUser} group={group} owner={true} />
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>Name</TableCell>
                        <TableCell colSpan={2}>
                          <Grid container>
                            <Grid size={2}>Ending</Grid>
                            <Grid size={10}>
                              <Box
                                sx={{
                                  display: 'flex',
                                  justifyContent: 'flex-end',
                                  alignItems: 'right',
                                }}>
                                <Divider sx={{mx: 2}} orientation="vertical" flexItem />
                                Total: {Object.keys(role_associated_group_owners).length}
                              </Box>
                            </Grid>
                          </Grid>
                        </TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {Object.keys(role_associated_group_owners).length > 0 ? (
                        Object.entries(role_associated_group_owners)
                          .sort(sortRoleGroups)
                          .map(([groupId, groups]: [string, Array<RoleGroupMapDetail>]) => (
                            <TableRow key={'roleownersgroups' + groupId}>
                              <TableCell>
                                <Link
                                  to={`/groups/${groups[0].active_group?.name}`}
                                  sx={{
                                    textDecoration: 'none',
                                    color: 'inherit',
                                    '&:hover': {
                                      color: (theme) => theme.palette.primary.main,
                                    },
                                  }}
                                  component={RouterLink}>
                                  {groups[0].active_group?.name}
                                </Link>
                              </TableCell>
                              <TableCell>
                                <Ending memberships={groups} />
                              </TableCell>
                              {ownershipManager ||
                              canManageGroup(currentUser, groups[0].active_group as GroupDetail | undefined) ? (
                                <TableCell>
                                  <IconButton
                                    size="small"
                                    onClick={() =>
                                      removeGroupFromRole(
                                        (groups[0].active_group as GroupDetail | undefined) ?? ({} as GroupDetail),
                                        group,
                                        true,
                                      )
                                    }>
                                    <DeleteIcon />
                                  </IconButton>
                                </TableCell>
                              ) : null}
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
              <Grid size={{xs: 12, md: 6}}>
                <TableContainer component={Paper}>
                  <Table sx={{minWidth: 325}} size="small" aria-label="groups with members granted by role membership">
                    <TableHead>
                      <TableRow>
                        <TableCell>
                          <Typography
                            variant="h6"
                            sx={{
                              color: 'text.accent',
                            }}>
                            Groups with Members granted by Role Membership
                          </Typography>
                        </TableCell>
                        <TableCell align="right" colSpan={2}>
                          <AddGroups currentUser={currentUser} group={group} owner={false} />
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>Name</TableCell>
                        <TableCell colSpan={2}>
                          <Grid container>
                            <Grid size={2}>Ending</Grid>
                            <Grid size={10}>
                              <Box
                                sx={{
                                  display: 'flex',
                                  justifyContent: 'flex-end',
                                  alignItems: 'right',
                                }}>
                                <Divider sx={{mx: 2}} orientation="vertical" flexItem />
                                Total: {Object.keys(role_associated_group_members).length}
                              </Box>
                            </Grid>
                          </Grid>
                        </TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {Object.keys(role_associated_group_members).length > 0 ? (
                        Object.entries(role_associated_group_members)
                          .sort(sortRoleGroups)
                          .map(([groupId, groups]: [string, Array<RoleGroupMapDetail>]) => (
                            <TableRow key={'rolemembergroup' + groupId}>
                              <TableCell>
                                <Link
                                  to={`/groups/${groups[0].active_group?.name}`}
                                  sx={{
                                    textDecoration: 'none',
                                    color: 'inherit',
                                    '&:hover': {
                                      color: (theme) => theme.palette.primary.main,
                                    },
                                  }}
                                  component={RouterLink}>
                                  {groups[0].active_group?.name}
                                </Link>
                              </TableCell>
                              <TableCell>
                                <Ending memberships={groups} />
                              </TableCell>
                              {ownershipManager ||
                              canManageGroup(currentUser, groups[0].active_group as GroupDetail | undefined) ? (
                                <TableCell>
                                  <IconButton
                                    size="small"
                                    onClick={() =>
                                      removeGroupFromRole(
                                        (groups[0].active_group as GroupDetail | undefined) ?? ({} as GroupDetail),
                                        group,
                                        false,
                                      )
                                    }>
                                    <DeleteIcon />
                                  </IconButton>
                                </TableCell>
                              ) : null}
                            </TableRow>
                          ))
                      ) : (
                        <TableRow key="rolemembergroup">
                          <TableCell>
                            <Typography
                              variant="body2"
                              sx={{
                                color: 'text.secondary',
                              }}>
                              None
                            </Typography>
                          </TableCell>
                        </TableRow>
                      )}
                    </TableBody>
                    <TableFooter>
                      <TableRow />
                    </TableFooter>
                  </Table>
                </TableContainer>
              </Grid>
            </>
          ) : null}
          {compact ? (
            <>
              <Grid size={12}>
                <RowSection
                  title={group.type == 'role_group' ? 'Role Owners' : 'Group Owners'}
                  count={Object.keys(ownerships).length}
                  description={
                    isExternallyManagedRole(group)
                      ? 'Can make role requests for Role and manage its owners'
                      : group.type == 'role_group'
                        ? 'Can manage description and membership of Role'
                        : 'Can manage description and membership of Group'
                  }
                  actions={
                    <>
                      <CreateRequest currentUser={currentUser} group={group} owner={true}></CreateRequest>
                      <AddUsers currentUser={currentUser} group={group} owner={true} />
                      <AddRoles currentUser={currentUser} group={group} owner={true} />
                    </>
                  }>
                  <MemberRows
                    group={group}
                    owner={true}
                    members={Object.entries(ownerships).sort(sortGroupMembers)}
                    ownMembershipIds={directRoleOwnerships}
                    appOwner={
                      group.type == 'app_group' && !(group as AppGroupDetail).is_owner
                        ? {name: app.name, userIds: appOwnershipSet}
                        : null
                    }
                    emptyText="None"
                    {...removalHandlers(true)}
                  />
                </RowSection>
              </Grid>
              <Grid size={12}>
                <RowSection
                  title={group.type == 'role_group' ? 'Role Members' : 'Group Members'}
                  count={totalMemberRows}
                  description={group.type == 'role_group' ? 'Members of Okta Group for Role' : 'Members of Okta Group'}
                  actions={
                    <>
                      <CreateRequest currentUser={currentUser} group={group} owner={false}></CreateRequest>
                      <AddUsers currentUser={currentUser} group={group} />
                      <AddRoles currentUser={currentUser} group={group} />
                    </>
                  }
                  search={
                    <DebouncedSearchField
                      key={id}
                      label="Search members"
                      onSearchChange={handleMemberSearchChange}
                      sx={{width: '100%'}}
                    />
                  }
                  footer={
                    memberPageCount > 1 ? (
                      <Box sx={{display: 'flex', justifyContent: 'center', py: 1}}>
                        <Pagination
                          count={memberPageCount}
                          page={memberPage}
                          onChange={(_, value) => setMemberPage(value)}
                          color="primary"
                          size="small"
                        />
                      </Box>
                    ) : null
                  }>
                  <MemberRows
                    group={group}
                    owner={false}
                    members={Object.entries(memberships).sort(sortGroupMembers)}
                    emptyText={memberSearchQuery ? 'No matching members' : 'None'}
                    {...removalHandlers(false)}
                  />
                </RowSection>
              </Grid>
            </>
          ) : (
            <>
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
                              {group.type == 'role_group' ? 'Role Owners' : 'Group Owners'}
                            </Typography>
                            <Typography
                              variant="body1"
                              sx={{
                                color: 'text.secondary',
                              }}>
                              {isExternallyManagedRole(group)
                                ? 'Can make role requests for Role and manage its owners'
                                : group.type == 'role_group'
                                  ? 'Can manage description and membership of Role'
                                  : 'Can manage description and membership of Group'}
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
                            <CreateRequest currentUser={currentUser} group={group} owner={true}></CreateRequest>
                            <AddUsers currentUser={currentUser} group={group} owner={true} />
                            <AddRoles currentUser={currentUser} group={group} owner={true} />
                          </Stack>
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>Name</TableCell>
                        <TableCell>Email</TableCell>
                        <TableCell>Ending</TableCell>
                        {group.type != 'role_group' ? (
                          <TableCell>
                            <Grid container>
                              <Grid size={6}>
                                {group.type == 'app_group' ? 'Direct, App Owner, or via Roles' : 'Direct or via Roles'}
                              </Grid>
                              <Grid size={6}>
                                <Box
                                  sx={{
                                    display: 'flex',
                                    justifyContent: 'flex-end',
                                    alignItems: 'right',
                                  }}>
                                  <Divider sx={{mx: 2}} orientation="vertical" flexItem />
                                  Total Owners: {Object.keys(ownerships).length}
                                </Box>
                              </Grid>
                            </Grid>
                          </TableCell>
                        ) : (
                          <TableCell>
                            <Box
                              sx={{
                                display: 'flex',
                                justifyContent: 'flex-end',
                                alignItems: 'right',
                              }}>
                              <Divider sx={{mx: 2}} orientation="vertical" flexItem />
                              Total Owners: {Object.keys(ownerships).length}
                            </Box>
                          </TableCell>
                        )}
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {Object.keys(ownerships).length > 0 ? (
                        Object.entries(ownerships)
                          .sort(sortGroupMembers)
                          .map(([userId, users]: [string, Array<OktaUserGroupMemberDetail>]) => (
                            <TableRow key={'owner' + userId}>
                              <TableCell>
                                <Link
                                  to={`/users/${users[0].active_user?.email.toLowerCase()}`}
                                  sx={{
                                    textDecoration: 'none',
                                    color: 'inherit',
                                    '&:hover': {
                                      color: (theme) => theme.palette.primary.main,
                                    },
                                  }}
                                  component={RouterLink}>
                                  {displayUserName(users[0].active_user)}
                                </Link>
                              </TableCell>
                              <TableCell>
                                <Link
                                  to={`/users/${users[0].active_user?.email.toLowerCase()}`}
                                  sx={{
                                    textDecoration: 'none',
                                    color: 'inherit',
                                    '&:hover': {
                                      color: (theme) => theme.palette.primary.main,
                                    },
                                  }}
                                  component={RouterLink}>
                                  {users[0].active_user?.email.toLowerCase()}
                                </Link>
                              </TableCell>
                              <TableCell>
                                <Ending memberships={users} />
                              </TableCell>
                              {group.type != 'role_group' ? (
                                <TableCell>
                                  <Stack direction="row" spacing={1}>
                                    {appOwnershipSet.has(userId) &&
                                    !(group.type == 'app_group' && (group as AppGroupDetail).is_owner) ? (
                                      <Chip
                                        key={'owners' + userId + app.name}
                                        label={app.name}
                                        variant="outlined"
                                        color="primary"
                                        onClick={() => void navigate(`/apps/${app.name}`)}
                                      />
                                    ) : null}
                                    {users.sort(sortOktaUserGroupMembers).map((user) =>
                                      directRoleOwnerships.has(user.active_user!.id) ? (
                                        <MembershipChip
                                          key={`${user.active_user?.id}${user.active_role_group_mapping?.active_role_group?.id}`}
                                          okta_user_group_member={user}
                                          group={group}
                                          removeRoleGroup={(roleGroup) => {
                                            removeGroupFromRole(group, roleGroup, true);
                                          }}
                                          removeDirectAccessAsUser={() => {
                                            removeOwnDirectAccess(userId, group, true);
                                          }}
                                          removeDirectAccessAsGroupManager={() =>
                                            removeDirectUserFromGroup(userId, true)
                                          }
                                        />
                                      ) : null,
                                    )}
                                  </Stack>
                                </TableCell>
                              ) : (
                                <TableCell align="right">
                                  {managesOwnership(group) && (ownershipManager || currentUser.id == userId) ? (
                                    currentUser.id == userId ? (
                                      <IconButton
                                        size="small"
                                        onClick={() => removeOwnDirectAccess(userId, group, true)}>
                                        <DeleteIcon />
                                      </IconButton>
                                    ) : (
                                      <ConfirmIconButton
                                        aria-label="remove"
                                        message={removeDirectAccessMessage(users[0], group)}
                                        onConfirm={() => removeDirectUserFromGroup(userId ?? '', true)}>
                                        <DeleteIcon />
                                      </ConfirmIconButton>
                                    )
                                  ) : null}
                                </TableCell>
                              )}
                            </TableRow>
                          ))
                      ) : (
                        <TableRow key="owners">
                          <TableCell>
                            <Typography
                              variant="body2"
                              sx={{
                                color: 'text.secondary',
                              }}>
                              None
                            </Typography>
                          </TableCell>
                        </TableRow>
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
                  <Table sx={{minWidth: 650}} size="small" aria-label="group members">
                    <TableHead>
                      <TableRow>
                        <TableCell colSpan={4}>
                          <Stack
                            direction="row"
                            spacing={2}
                            sx={{
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              flexWrap: 'wrap',
                              rowGap: 1,
                            }}>
                            <Stack
                              direction="row"
                              spacing={1}
                              sx={{
                                alignItems: 'center',
                                flexWrap: 'wrap',
                              }}>
                              <Typography
                                variant="h6"
                                sx={{
                                  color: 'text.accent',
                                }}>
                                {group.type == 'role_group' ? 'Role Members' : 'Group Members'}
                              </Typography>
                              <Typography
                                variant="body1"
                                sx={{
                                  color: 'text.secondary',
                                }}>
                                {group.type == 'role_group'
                                  ? 'Members of Okta Group for Role'
                                  : 'Members of Okta Group'}
                              </Typography>
                            </Stack>
                            <Stack
                              direction="row"
                              spacing={1}
                              sx={{
                                alignItems: 'center',
                                flexWrap: 'nowrap',
                              }}>
                              {/*
                               * The field is an uncontrolled Autocomplete, so MUI owns its text.
                               * /groups/:id and /roles/:id render the same ReadGroup element, so
                               * navigating between groups re-renders rather than remounts — keying
                               * on id remounts the field so its text clears in lockstep with the
                               * memberSearchQuery reset above (otherwise stale text desyncs from the
                               * results). The apps page keys its search group the same way.
                               */}
                              <DebouncedSearchField
                                key={id}
                                label="Search members"
                                onSearchChange={handleMemberSearchChange}
                                sx={{width: 220}}
                              />
                              <CreateRequest currentUser={currentUser} group={group} owner={false}></CreateRequest>
                              <AddUsers currentUser={currentUser} group={group} />
                              <AddRoles currentUser={currentUser} group={group} />
                            </Stack>
                          </Stack>
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>Name</TableCell>
                        <TableCell>Email</TableCell>
                        <TableCell>Ending</TableCell>
                        {group.type != 'role_group' ? (
                          <TableCell>
                            <Grid container>
                              <Grid size={6}>Direct or via Roles</Grid>
                              <Grid size={6}>
                                <Box
                                  sx={{
                                    display: 'flex',
                                    justifyContent: 'flex-end',
                                    alignItems: 'right',
                                  }}>
                                  <Divider sx={{mx: 2}} orientation="vertical" flexItem />
                                  Total Members: {totalMemberRows}
                                </Box>
                              </Grid>
                            </Grid>
                          </TableCell>
                        ) : (
                          <TableCell>
                            <Box
                              sx={{
                                display: 'flex',
                                justifyContent: 'flex-end',
                                alignItems: 'right',
                              }}>
                              <Divider sx={{mx: 2}} orientation="vertical" flexItem />
                              Total Members: {totalMemberRows}
                            </Box>
                          </TableCell>
                        )}
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {Object.keys(memberships).length > 0 ? (
                        Object.entries(memberships)
                          .sort(sortGroupMembers)
                          .map(([userId, users]: [string, Array<OktaUserGroupMemberDetail>]) => (
                            <TableRow key={'member' + userId}>
                              <TableCell>
                                <Link
                                  to={`/users/${users[0].active_user?.email.toLowerCase()}`}
                                  sx={{
                                    textDecoration: 'none',
                                    color: 'inherit',
                                    '&:hover': {
                                      color: (theme) => theme.palette.primary.main,
                                    },
                                  }}
                                  component={RouterLink}>
                                  {displayUserName(users[0].active_user)}
                                </Link>
                              </TableCell>
                              <TableCell>
                                <Link
                                  to={`/users/${users[0].active_user?.email.toLowerCase()}`}
                                  sx={{
                                    textDecoration: 'none',
                                    color: 'inherit',
                                    '&:hover': {
                                      color: (theme) => theme.palette.primary.main,
                                    },
                                  }}
                                  component={RouterLink}>
                                  {users[0].active_user?.email.toLowerCase()}
                                </Link>
                              </TableCell>
                              <TableCell>
                                <Ending memberships={users} />
                              </TableCell>
                              {group.type != 'role_group' ? (
                                <TableCell>
                                  <Stack
                                    direction="row"
                                    spacing={1}
                                    sx={{
                                      flexWrap: 'wrap',
                                      rowGap: '.5rem',
                                    }}>
                                    {users.sort(sortOktaUserGroupMembers).map((user) => (
                                      <MembershipChip
                                        key={`${user.active_user?.id}${user.active_role_group_mapping?.active_role_group?.id}`}
                                        okta_user_group_member={user}
                                        group={group}
                                        removeRoleGroup={(roleGroup) => {
                                          removeGroupFromRole(group, roleGroup, false);
                                        }}
                                        removeDirectAccessAsUser={() => {
                                          removeOwnDirectAccess(userId, group, false);
                                        }}
                                        removeDirectAccessAsGroupManager={() =>
                                          removeDirectUserFromGroup(userId, false)
                                        }
                                      />
                                    ))}
                                  </Stack>
                                </TableCell>
                              ) : (
                                <TableCell align="right">
                                  {group.is_managed && (groupOwner || currentUser.id == userId) ? (
                                    currentUser.id == userId ? (
                                      <IconButton
                                        size="small"
                                        onClick={() => removeOwnDirectAccess(userId, group, false)}>
                                        <DeleteIcon />
                                      </IconButton>
                                    ) : (
                                      <ConfirmIconButton
                                        aria-label="remove"
                                        message={removeDirectAccessMessage(users[0], group)}
                                        onConfirm={() => removeDirectUserFromGroup(userId ?? '', false)}>
                                        <DeleteIcon />
                                      </ConfirmIconButton>
                                    )
                                  ) : null}
                                </TableCell>
                              )}
                            </TableRow>
                          ))
                      ) : (
                        <TableRow key="member">
                          <TableCell>
                            <Typography
                              variant="body2"
                              sx={{
                                color: 'text.secondary',
                              }}>
                              {memberSearchQuery ? 'No matching members' : 'None'}
                            </Typography>
                          </TableCell>
                        </TableRow>
                      )}
                    </TableBody>
                    <TableFooter>
                      {memberPageCount > 1 ? (
                        <TableRow>
                          <TableCell colSpan={4}>
                            <Box sx={{display: 'flex', justifyContent: 'center'}}>
                              <Pagination
                                count={memberPageCount}
                                page={memberPage}
                                onChange={(_, value) => setMemberPage(value)}
                                color="primary"
                              />
                            </Box>
                          </TableCell>
                        </TableRow>
                      ) : (
                        <TableRow />
                      )}
                    </TableFooter>
                  </Table>
                </TableContainer>
              </Grid>
            </>
          )}
        </Grid>
      </Container>
      {removeGroupsFromRoleDialogOpen ? (
        <RemoveGroupsDialog setOpen={setRemoveGroupsFromRoleDialogOpen} {...removeGroupsFromRoleDialogParameters} />
      ) : null}
      {removeOwnDirectAccessDialogOpen ? (
        <RemoveOwnDirectAccessDialog
          setOpen={setRemoveOwnDirectAccessDialogOpen}
          {...removeOwnDirectAccessDialogParameters}
        />
      ) : null}
    </React.Fragment>
  );
}
