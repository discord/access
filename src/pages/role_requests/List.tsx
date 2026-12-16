import React from 'react';

import {Link as RouterLink, useSearchParams, useNavigate} from 'react-router-dom';
import Link from '@mui/material/Link';
import Button from '@mui/material/Button';

import Paper from '@mui/material/Paper';
import Table from '@mui/material/Table';
import TableBody from '@mui/material/TableBody';
import TableCell from '@mui/material/TableCell';
import TableContainer from '@mui/material/TableContainer';
import TableHead from '@mui/material/TableHead';
import TableRow from '@mui/material/TableRow';
import TableFooter from '@mui/material/TableFooter';
import TablePagination from '@mui/material/TablePagination';
import Typography from '@mui/material/Typography';
import Box from '@mui/material/Box';
import Grid from '@mui/material/Grid';
import {SelectChangeEvent} from '@mui/material/Select';

import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';

import {useCurrentUser} from '../../authentication';
import ChangeTitle from '../../tab-title';
import CreateRoleRequest from './Create';
import {useRoleRequests} from '../../api/apiComponents';
import {emptyTableRows, displayUserName, perPage} from '../../helpers';
import TablePaginationActions from '../../components/actions/TablePaginationActions';
import TableTopBar, {TableTopBarAutocomplete} from '../../components/TableTopBar';
import StatusFilter, {StatusFilterChips, StatusFilterValue} from '../../components/StatusFilter';
import {OktaUserGroupMemberDetail, RoleRequestSummary} from '../../api/apiSchemas';
import {useSearchInput} from '../../useSearchInput';
import useMediaQuery from '@mui/material/useMediaQuery';
import {useTheme} from '@mui/material/styles';
import {AccessRow, AccessRowList} from '../../components/rows/AccessRow';
import {Deletable, RowBadge, RowStatus} from '../../components/rows/RowChips';
import {RowsPagination} from '../../components/rows/RowsPagination';
import {RowsFallback} from '../../components/rows/EmptyRows';
import {requestStatusTint, tintBackground} from '../../components/rows/tints';

dayjs.extend(RelativeTime);

function userOwnsRoles(user: OktaUserGroupMemberDetail[]): boolean {
  return user.reduce((out, ownership) => {
    return out || ownership.active_group?.type == 'role_group';
  }, false);
}

export default function ListRoleRequests() {
  const currentUser = useCurrentUser();
  const enableCreateRequest = userOwnsRoles(currentUser.active_group_ownerships ?? []);

  const navigate = useNavigate();
  // Below `md` the table, at least 650px wide, becomes rows.
  const compact = useMediaQuery(useTheme().breakpoints.down('md'), {noSsr: true});
  const [searchParams, setSearchParams] = useSearchParams();

  const [requesterRoleId, setRequesterRoleId] = React.useState<string | null>(null);
  const [requesterUserId, setRequesterUserId] = React.useState<string | null>(null);
  const [assigneeUserId, setAssigneeUserId] = React.useState<string | null>(null);
  const [resolverUserId, setResolverUserId] = React.useState<string | null>(null);
  const [statusFilter, setStatusFilter] = React.useState<StatusFilterValue>('ALL');

  const [searchQuery, setSearchQuery] = React.useState<string | null>(null);
  const [searchInput, setSearchInput] = useSearchInput(searchParams);

  const [page, setPage] = React.useState(0);
  const [rowsPerPage, setRowsPerPage] = React.useState(20);

  React.useEffect(() => {
    setRequesterRoleId(searchParams.get('requester_role_id') ?? null);
    setRequesterUserId(searchParams.get('requester_user_id') ?? null);
    setAssigneeUserId(searchParams.get('assignee_user_id') ?? null);
    setResolverUserId(searchParams.get('resolver_user_id') ?? null);
    setStatusFilter((searchParams.get('status') as StatusFilterValue) ?? 'ALL');
    setSearchQuery(searchParams.get('q') ?? null);
    setPage(parseInt(searchParams.get('page') ?? '0', 10));
    setRowsPerPage(parseInt(searchParams.get('size') ?? '20', 10));
  }, [searchParams]);

  const {data, error} = useRoleRequests({
    queryParams: {
      page: page + 1,
      size: rowsPerPage,
      ...(searchQuery == null ? null : {q: searchQuery}),
      ...(requesterRoleId == null ? null : {requester_role_id: requesterRoleId}),
      ...(requesterUserId == null ? null : {requester_user_id: requesterUserId}),
      ...(assigneeUserId == null ? null : {assignee_user_id: assigneeUserId}),
      ...(resolverUserId == null ? null : {resolver_user_id: resolverUserId}),
      ...(statusFilter === 'ALL' ? null : {status: statusFilter}),
    },
  });

  const {data: searchData} = useRoleRequests({
    queryParams: {page: 1, size: 10, q: searchInput},
  });

  const rows = data?.items ?? [];
  const totalRows = data?.total ?? 0;

  // If there's only one search result, just redirect to that request page
  if (searchQuery != null && totalRows == 1) {
    void navigate('/role-requests/' + rows[0].id, {
      replace: true,
    });
  }

  // Avoid a layout jump when reaching the last page with empty rows.
  const emptyRows = emptyTableRows(page, rowsPerPage, rows.length);

  const searchRows = searchData?.items ?? [];

  const handleChangePage = (event: React.MouseEvent<HTMLButtonElement> | null, newPage: number) => {
    setSearchParams((params) => {
      params.set('page', newPage.toString(10));
      return params;
    });
    setPage(newPage);
  };

  const handleChangeRowsPerPage = (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    setSearchParams((params) => {
      params.set('page', '0');
      params.set('size', event.target.value);
      return params;
    });
    setRowsPerPage(parseInt(event.target.value, 10));
    setPage(0);
  };

  const handleSearchSubmit = (event: React.SyntheticEvent, newValue: string | null) => {
    if (newValue == null) {
      setSearchParams((params) => {
        params.delete('q');
        return params;
      });
    } else {
      const requestId = newValue.split(';')[0];
      setSearchParams((params) => {
        params.set('page', '0');
        params.set('q', requestId);
        return params;
      });
      setPage(0);
    }
    setSearchQuery(newValue);
  };

  const handleStatusFilter = (event: SelectChangeEvent<StatusFilterValue>) => {
    setStatus(event.target.value);
  };

  const setStatus = (newValue: StatusFilterValue) => {
    if (newValue === 'ALL') {
      setSearchParams((params) => {
        params.delete('status');
        params.set('page', '0');
        return params;
      });
    } else {
      setSearchParams((params) => {
        params.set('page', '0');
        params.set('status', newValue);
        return params;
      });
    }
    setPage(0);
    setStatusFilter(newValue);
  };

  const search = (
    <TableTopBarAutocomplete
      options={searchRows.map(
        (row: RoleRequestSummary) =>
          row.id +
          ';' +
          displayUserName(row.requester) +
          ';' +
          row.request_ownership +
          ';' +
          (row.requested_group?.name ?? '') +
          ';' +
          (row.status ?? '') +
          ';' +
          displayUserName(row.resolver),
      )}
      onChange={handleSearchSubmit}
      onInputChange={(event, newInputValue) => {
        setSearchInput(newInputValue?.split(';')[0] ?? '');
      }}
      defaultValue={searchQuery}
      renderOption={(props, option) => {
        const [id, displayName, ownership, group, status, resolver] = option.split(';');
        return (
          <li {...props} key={id}>
            <Grid
              container
              sx={{
                alignItems: 'center',
              }}>
              <Grid>
                <Box>
                  {displayName} {ownership == 'true' ? 'ownership of' : 'membership to'} {group}
                </Box>
                <Typography
                  variant="body2"
                  sx={{
                    color: 'text.secondary',
                  }}>
                  {status} {status == 'PENDING' || resolver == '' ? '' : 'by ' + resolver}
                </Typography>
              </Grid>
            </Grid>
          </li>
        );
      }}
    />
  );

  if (compact) {
    return (
      <>
        <ChangeTitle title="Role-Based Access Requests" />
        <Paper>
          <TableTopBar title="Role-Based Access Requests" search={search}>
            <CreateRoleRequest currentUser={currentUser} enabled={enableCreateRequest}></CreateRoleRequest>
          </TableTopBar>
          <Box sx={{px: 2, pb: 1}}>
            <StatusFilterChips value={statusFilter} onChange={setStatus} />
          </Box>
          <AccessRowList aria-label="role requests">
            {rows.map((row: RoleRequestSummary) => (
              <AccessRow
                key={row.id}
                to={`/role-requests/${row.id}`}
                tint={requestStatusTint(row.status)}
                primary={
                  <Deletable name={row.requester_role?.name ?? ''} deleted={row.requester_role?.deleted_at != null} />
                }
                badge={
                  <>
                    <RowBadge label={row.request_ownership ? 'Owner' : 'Member'} />
                    <RowStatus status={row.status} />
                  </>
                }
                secondary={
                  <>
                    <Deletable
                      name={row.requested_group?.name ?? ''}
                      deleted={row.requested_group?.deleted_at != null}
                    />{' '}
                    ·{' '}
                    <span title={row.created_at ?? undefined}>{dayjs(row.created_at).startOf('second').fromNow()}</span>
                  </>
                }
              />
            ))}
          </AccessRowList>
          <RowsFallback data={data} error={error} />
          <RowsPagination
            count={totalRows}
            rowsPerPage={rowsPerPage}
            page={page}
            onPageChange={handleChangePage}
            onRowsPerPageChange={handleChangeRowsPerPage}
          />
        </Paper>
      </>
    );
  }

  return (
    <>
      <ChangeTitle title="Role-Based Access Requests" />
      <TableContainer component={Paper}>
        <TableTopBar title="Role-Based Access Requests">
          <CreateRoleRequest currentUser={currentUser} enabled={enableCreateRequest}></CreateRoleRequest>
          <StatusFilter value={statusFilter} onChange={handleStatusFilter} />
          {search}
        </TableTopBar>
        <Table sx={{minWidth: 650}} size="small" aria-label="roles">
          <TableHead>
            <TableRow>
              <TableCell>Requester Role</TableCell>
              <TableCell>Requester</TableCell>
              <TableCell>Request</TableCell>
              <TableCell>Resolver</TableCell>
              <TableCell>Status</TableCell>
              <TableCell colSpan={2}>Created</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row: RoleRequestSummary) => (
              <TableRow key={row.id} sx={{bgcolor: tintBackground(requestStatusTint(row.status))}}>
                <TableCell>
                  {(row.requester_role?.deleted_at ?? null) != null ? (
                    <Link
                      to={`/groups/${row.requester_role?.id ?? ''}`}
                      sx={{textDecoration: 'line-through', color: 'inherit'}}
                      component={RouterLink}>
                      {row.requester_role?.name ?? ''}
                    </Link>
                  ) : (
                    <Link
                      to={`/groups/${row.requester_role?.name ?? ''}`}
                      sx={{textDecoration: 'none', color: 'inherit'}}
                      component={RouterLink}>
                      {row.requester_role?.name ?? ''}
                    </Link>
                  )}
                </TableCell>
                <TableCell>
                  {(row.requester?.deleted_at ?? null) != null ? (
                    <Link
                      to={`/users/${row.requester?.id ?? ''}`}
                      sx={{textDecoration: 'line-through', color: 'inherit'}}
                      component={RouterLink}>
                      {displayUserName(row.requester)}
                    </Link>
                  ) : (
                    <Link
                      to={`/users/${row.requester?.email.toLowerCase() ?? ''}`}
                      sx={{textDecoration: 'none', color: 'inherit'}}
                      component={RouterLink}>
                      {displayUserName(row.requester)}
                    </Link>
                  )}
                </TableCell>
                <TableCell>
                  {row.request_ownership ? 'Ownership of ' : 'Membership to '}
                  {(row.requested_group?.deleted_at ?? null) != null ? (
                    <Link
                      to={`/groups/${row.requested_group?.id ?? ''}`}
                      sx={{textDecoration: 'line-through', color: 'inherit'}}
                      component={RouterLink}>
                      {row.requested_group?.name ?? ''}
                    </Link>
                  ) : (
                    <Link
                      to={`/groups/${row.requested_group?.name ?? ''}`}
                      sx={{textDecoration: 'none', color: 'inherit'}}
                      component={RouterLink}>
                      {row.requested_group?.name ?? ''}
                    </Link>
                  )}
                </TableCell>
                <TableCell>
                  {row.resolver == null && row.status != 'PENDING' ? (
                    'Access'
                  ) : (row.resolver?.deleted_at ?? null) != null ? (
                    <Link
                      to={`/users/${row.resolver?.id ?? ''}`}
                      sx={{textDecoration: 'line-through', color: 'inherit'}}
                      component={RouterLink}>
                      {displayUserName(row.resolver)}
                    </Link>
                  ) : (
                    <Link
                      to={`/users/${row.resolver?.email.toLowerCase() ?? ''}`}
                      sx={{textDecoration: 'none', color: 'inherit'}}
                      component={RouterLink}>
                      {displayUserName(row.resolver)}
                    </Link>
                  )}
                </TableCell>
                <TableCell>
                  <Link
                    to={`/role-requests/${row.id}`}
                    sx={{textDecoration: 'none', color: 'inherit'}}
                    component={RouterLink}>
                    {row.status}
                  </Link>
                </TableCell>
                <TableCell>
                  <Link
                    to={`/role-requests/${row.id}`}
                    sx={{textDecoration: 'none', color: 'inherit'}}
                    component={RouterLink}>
                    <span title={row.created_at ?? undefined}>{dayjs(row.created_at).startOf('second').fromNow()}</span>
                  </Link>
                </TableCell>
                <TableCell>
                  <Button variant="contained" size="small" to={`/role-requests/${row.id}`} component={RouterLink}>
                    View
                  </Button>
                </TableCell>
              </TableRow>
            ))}
            {emptyRows > 0 && (
              <TableRow style={{height: 33 * emptyRows}}>
                <TableCell colSpan={6} />
              </TableRow>
            )}
          </TableBody>
          <TableFooter>
            <TableRow>
              <TablePagination
                rowsPerPageOptions={perPage}
                colSpan={6}
                count={totalRows}
                rowsPerPage={rowsPerPage}
                page={page}
                onPageChange={handleChangePage}
                onRowsPerPageChange={handleChangeRowsPerPage}
                ActionsComponent={TablePaginationActions}
                slotProps={{
                  select: {
                    inputProps: {
                      'aria-label': 'rows per page',
                    },
                    native: true,
                  },
                }}
              />
            </TableRow>
          </TableFooter>
        </Table>
      </TableContainer>
    </>
  );
}
