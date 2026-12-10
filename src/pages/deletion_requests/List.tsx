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

import ChangeTitle from '../../tab-title';
import {useDeletionRequests} from '../../api/apiComponents';
import {emptyTableRows, perPage} from '../../helpers';
import TablePaginationActions from '../../components/actions/TablePaginationActions';
import PrincipalLink, {principalName} from '../../components/PrincipalLink';
import TableTopBar, {TableTopBarAutocomplete} from '../../components/TableTopBar';
import StatusFilter, {StatusFilterChips, StatusFilterValue} from '../../components/StatusFilter';
import {DeletionRequestDetail} from '../../api/apiSchemas';
import {useSearchInput} from '../../useSearchInput';
import useMediaQuery from '@mui/material/useMediaQuery';
import {useTheme} from '@mui/material/styles';
import {AccessRow, AccessRowList} from '../../components/rows/AccessRow';
import {Deletable, RowStatus} from '../../components/rows/RowChips';
import {RowsPagination} from '../../components/rows/RowsPagination';
import {RowsFallback} from '../../components/rows/EmptyRows';
import {requestStatusTint} from '../../components/rows/tints';
import TargetLink, {targetKind, targetName} from './target';

dayjs.extend(RelativeTime);

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export default function ListDeletionRequests() {
  const navigate = useNavigate();
  // Below `md` the table, at least 650px wide, becomes rows.
  const compact = useMediaQuery(useTheme().breakpoints.down('md'), {noSsr: true});
  const [searchParams, setSearchParams] = useSearchParams();

  const [requesterUserId, setRequesterUserId] = React.useState<string | null>(null);
  const [assigneeUserId, setAssigneeUserId] = React.useState<string | null>(null);
  const [statusFilter, setStatusFilter] = React.useState<StatusFilterValue>('ALL');

  const [searchQuery, setSearchQuery] = React.useState<string | null>(null);
  const [searchInput, setSearchInput] = useSearchInput(searchParams);

  const [page, setPage] = React.useState(0);
  const [rowsPerPage, setRowsPerPage] = React.useState(20);

  React.useEffect(() => {
    setRequesterUserId(searchParams.get('requester_user_id') ?? null);
    setAssigneeUserId(searchParams.get('assignee_user_id') ?? null);
    setStatusFilter((searchParams.get('status') as StatusFilterValue) ?? 'ALL');
    setSearchQuery(searchParams.get('q') ?? null);
    setPage(parseInt(searchParams.get('page') ?? '0', 10));
    setRowsPerPage(parseInt(searchParams.get('size') ?? '20', 10));
  }, [searchParams]);

  const {data, error} = useDeletionRequests({
    queryParams: {
      page: page + 1,
      size: rowsPerPage,
      ...(searchQuery == null ? null : {q: searchQuery}),
      ...(requesterUserId == null ? null : {requester_user_id: requesterUserId}),
      ...(assigneeUserId == null ? null : {assignee_user_id: assigneeUserId}),
      ...(statusFilter === 'ALL' ? null : {status: statusFilter}),
    },
  });

  const {data: searchData} = useDeletionRequests({
    queryParams: {page: 1, size: 10, q: searchInput},
  });

  const rows = data?.items ?? [];
  const totalRows = data?.total ?? 0;

  // If there's only one search result, just redirect to that request page
  if (searchQuery != null && totalRows == 1) {
    void navigate('/deletion-requests/' + rows[0].id, {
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
        (row: DeletionRequestDetail) =>
          row.id +
          ';' +
          principalName(row.requester, row.requester_service_principal) +
          ';' +
          targetKind(row) +
          ' ' +
          targetName(row) +
          ';' +
          (row.status ?? '') +
          ';' +
          (row.resolver_service_principal?.display_name ?? principalName(row.resolver, null)),
      )}
      onChange={handleSearchSubmit}
      onInputChange={(event, newInputValue) => {
        setSearchInput(newInputValue?.split(';')[0] ?? '');
      }}
      defaultValue={searchQuery}
      renderOption={(props, option) => {
        const [id, displayName, target, status, resolver] = option.split(';');
        return (
          <li {...props} key={id}>
            <Grid
              container
              sx={{
                alignItems: 'center',
              }}>
              <Grid>
                <Box>
                  {displayName} is requesting the deletion of the {target}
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
        <ChangeTitle title="Deletion Requests" />
        <Paper>
          <TableTopBar title="Deletion Requests" search={search} />
          <Box sx={{px: 2, pb: 1}}>
            <StatusFilterChips value={statusFilter} onChange={setStatus} />
          </Box>
          <AccessRowList aria-label="deletion requests">
            {rows.map((row: DeletionRequestDetail) => (
              <AccessRow
                key={row.id}
                to={`/deletion-requests/${row.id}`}
                tint={requestStatusTint(row.status)}
                primary={targetName(row)}
                badge={<RowStatus status={row.status} />}
                secondary={
                  <>
                    {capitalize(targetKind(row))} ·{' '}
                    <Deletable
                      name={principalName(row.requester, row.requester_service_principal)}
                      deleted={row.requester?.deleted_at != null}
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
      <ChangeTitle title="Deletion Requests" />
      <TableContainer component={Paper}>
        <TableTopBar title="Deletion Requests">
          <StatusFilter value={statusFilter} onChange={handleStatusFilter} />
          {search}
        </TableTopBar>
        <Table sx={{minWidth: 650}} size="small" aria-label="deletion requests">
          <TableHead>
            <TableRow>
              <TableCell>Target</TableCell>
              <TableCell>Type</TableCell>
              <TableCell>Requester</TableCell>
              <TableCell>Resolver</TableCell>
              <TableCell>Status</TableCell>
              <TableCell colSpan={2}>Created</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row: DeletionRequestDetail) => (
              <TableRow
                key={row.id}
                sx={{
                  bgcolor: ({palette: {highlight}}) =>
                    row.status == 'APPROVED'
                      ? highlight.success.main
                      : row.status == 'REJECTED'
                        ? highlight.danger.main
                        : 'inherit',
                }}>
                <TableCell>
                  <TargetLink deletionRequest={row} />
                </TableCell>
                <TableCell>{capitalize(targetKind(row))}</TableCell>
                <TableCell>
                  <PrincipalLink user={row.requester} servicePrincipal={row.requester_service_principal} />
                </TableCell>
                <TableCell>
                  {row.resolver_service_principal != null || row.resolver != null ? (
                    <PrincipalLink user={row.resolver} servicePrincipal={row.resolver_service_principal} />
                  ) : row.status != 'PENDING' ? (
                    'Access'
                  ) : null}
                </TableCell>
                <TableCell>
                  <Link
                    to={`/deletion-requests/${row.id}`}
                    sx={{textDecoration: 'none', color: 'inherit'}}
                    component={RouterLink}>
                    {row.status}
                  </Link>
                </TableCell>
                <TableCell>
                  <Link
                    to={`/deletion-requests/${row.id}`}
                    sx={{textDecoration: 'none', color: 'inherit'}}
                    component={RouterLink}>
                    <span title={row.created_at ?? undefined}>{dayjs(row.created_at).startOf('second').fromNow()}</span>
                  </Link>
                </TableCell>
                <TableCell>
                  <Button variant="contained" size="small" to={`/deletion-requests/${row.id}`} component={RouterLink}>
                    View
                  </Button>
                </TableCell>
              </TableRow>
            ))}
            {emptyRows > 0 && (
              <TableRow style={{height: 33 * emptyRows}}>
                <TableCell colSpan={7} />
              </TableRow>
            )}
          </TableBody>
          <TableFooter>
            <TableRow>
              <TablePagination
                rowsPerPageOptions={perPage}
                colSpan={7}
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
