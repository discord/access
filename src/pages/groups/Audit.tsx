import React from 'react';

import {Link as RouterLink, useParams, useSearchParams, useNavigate} from 'react-router-dom';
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
import TableSortLabel from '@mui/material/TableSortLabel';
import Chip from '@mui/material/Chip';
import ToggleButtonGroup from '@mui/material/ToggleButtonGroup';
import ToggleButton from '@mui/material/ToggleButton';

import dayjs from 'dayjs';

import {emptyTableRows, displayUserName, perPage} from '../../helpers';
import {useGroupById, useUsersAndGroups, useUsers} from '../../api/apiComponents';
import {GroupDetail, AuditUserGroupRow, OktaUserSummary} from '../../api/apiSchemas';
import NotFound from '../NotFound';
import ChangeTitle from '../../tab-title';
import CreatedReason from '../../components/CreatedReason';
import Loading from '../../components/Loading';
import Started from '../../components/Started';
import Ending from '../../components/Ending';
import TablePaginationActions from '../../components/actions/TablePaginationActions';
import TableTopBar, {renderUserOption, TableTopBarAutocomplete} from '../../components/TableTopBar';
import {useSearchInput} from '../../useSearchInput';
import useMediaQuery from '@mui/material/useMediaQuery';
import {useTheme} from '@mui/material/styles';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import {AccessRow, AccessRowList} from '../../components/rows/AccessRow';
import {
  AuditActor,
  AuditDetails,
  AuditSort,
  AuditSummary,
  ViewAccessRequest,
  auditDate,
  auditSpan,
  auditTint,
  hasEnded,
} from '../../components/rows/AuditRows';
import {OpenPageLink} from '../../components/rows/DetailRows';
import {RowsPagination} from '../../components/rows/RowsPagination';
import {AccessPathChip, Deletable, RowBadge} from '../../components/rows/RowChips';
import PersonIcon from '@mui/icons-material/Person';

type OrderBy = 'moniker' | 'created_at' | 'ended_at';
type OrderDirection = 'asc' | 'desc';

export default function AuditGroup() {
  const {id} = useParams();
  const navigate = useNavigate();

  const [searchParams, setSearchParams] = useSearchParams();

  const [orderBy, setOrderBy] = React.useState<OrderBy>('created_at');
  const [orderDirection, setOrderDirection] = React.useState<OrderDirection>('desc');
  const [searchQuery, setSearchQuery] = React.useState<string | null>(null);
  const [searchInput, setSearchInput] = useSearchInput(searchParams);

  const [page, setPage] = React.useState(0);
  const [rowsPerPage, setRowsPerPage] = React.useState(20);

  const [filterActive, setFilterActive] = React.useState<boolean | null>();
  const [filterOwner, setFilterOwner] = React.useState<boolean | null>();

  React.useEffect(() => {
    setOrderBy((searchParams.get('order_by') as OrderBy) ?? 'created_at');
    setOrderDirection((searchParams.get('order_desc') ?? 'true') === 'true' ? 'desc' : 'asc');
    setSearchQuery(searchParams.get('q') ?? null);
    setFilterActive(searchParams.get('active') == null ? null : searchParams.get('active') == 'true');
    setFilterOwner(searchParams.get('owner') == null ? null : searchParams.get('owner') == 'true');
    setPage(parseInt(searchParams.get('page') ?? '0', 10));
    setRowsPerPage(parseInt(searchParams.get('size') ?? '20', 10));
  }, [searchParams]);

  const {
    data: groupData,
    isError,
    isLoading: userIsLoading,
  } = useGroupById({
    pathParams: {groupId: id ?? ''},
  });

  const {data, isLoading: userAuditIsLoading} = useUsersAndGroups({
    queryParams: {
      group_id: id ?? '',
      page: page + 1,
      size: rowsPerPage,
      ...(orderBy == null ? null : {order_by: orderBy}),
      ...(orderDirection == null ? null : {order_desc: orderDirection == 'desc'}),
      ...(searchQuery == null ? null : {q: searchQuery}),
      ...(filterActive == null ? null : {active: filterActive}),
      ...(filterOwner == null ? null : {owner: filterOwner}),
    },
  });

  const {data: searchData} = useUsers({
    queryParams: {page: 1, size: 10, q: searchInput},
  });

  // Below `md` the audit is tinted rows that expand, in place of a table about 1,100px wide.
  const compact = useMediaQuery(useTheme().breakpoints.down('md'), {noSsr: true});

  if (isError) {
    return <NotFound />;
  }

  if (userIsLoading || userAuditIsLoading) {
    return <Loading />;
  }

  const group = groupData ?? ({} as GroupDetail);

  const rows = data?.items ?? [];
  const totalRows = data?.total ?? 0;

  // Avoid a layout jump when reaching the last page with empty rows.
  const emptyRows = emptyTableRows(page, rowsPerPage, rows.length);

  const searchRows = searchData?.items ?? [];

  const handleSortChange = (property: OrderBy) => () => {
    const isAsc = orderBy === property && orderDirection === 'asc';
    setSearchParams((params) => {
      params.set('order_by', property);
      params.set('order_desc', isAsc ? 'true' : 'false');
      return params;
    });
    setOrderDirection(isAsc ? 'desc' : 'asc');
    setOrderBy(property);
  };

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
      const displayName = newValue.split(';')[0];
      setSearchParams((params) => {
        params.set('page', '0');
        params.set('q', displayName);
        return params;
      });
      setPage(0);
    }
    setSearchQuery(newValue);
  };

  const handleActiveOrInactive = (event: React.MouseEvent<HTMLElement>, newValue: boolean | null) => {
    if (newValue == null) {
      setSearchParams((params) => {
        params.delete('active');
        return params;
      });
    } else {
      setSearchParams((params) => {
        params.set('active', newValue ? 'true' : 'false');
        return params;
      });
    }
    setFilterOwner(newValue);
  };

  const handleOwnerOrMember = (event: React.MouseEvent<HTMLElement>, newValue: boolean | null) => {
    if (newValue == null) {
      setSearchParams((params) => {
        params.delete('owner');
        return params;
      });
    } else {
      setSearchParams((params) => {
        params.set('owner', newValue ? 'true' : 'false');
        return params;
      });
    }
    setFilterOwner(newValue);
  };

  const handleSortSelect = (property: OrderBy, direction: OrderDirection) => {
    setSearchParams((params) => {
      params.set('order_by', property);
      params.set('order_desc', direction == 'desc' ? 'true' : 'false');
      return params;
    });
    setOrderDirection(direction);
    setOrderBy(property);
  };

  const filters = (
    <>
      <ToggleButtonGroup size="small" exclusive value={filterOwner} onChange={handleOwnerOrMember}>
        <ToggleButton value={false}>Member</ToggleButton>
        <ToggleButton value={true}>Owner</ToggleButton>
      </ToggleButtonGroup>
      <ToggleButtonGroup size="small" exclusive value={filterActive} onChange={handleActiveOrInactive}>
        <ToggleButton value={true}>Active</ToggleButton>
        <ToggleButton value={false}>Inactive</ToggleButton>
      </ToggleButtonGroup>
    </>
  );

  const search = (
    <TableTopBarAutocomplete
      options={searchRows.map((row: OktaUserSummary) => displayUserName(row) + ';' + row.email.toLowerCase())}
      onChange={handleSearchSubmit}
      onInputChange={(event, newInputValue) => {
        setSearchInput(newInputValue?.split(';')[0] ?? '');
      }}
      defaultValue={searchQuery}
      renderOption={renderUserOption}
    />
  );

  if (compact) {
    return (
      <>
        <ChangeTitle title={`${group.name} Audit`} />
        <Paper>
          <TableTopBar
            title={`Group Audit: ${group.name}`}
            link={group.deleted_at != null ? `/groups/${group.id}` : `/groups/${group.name}`}
            search={search}>
            {filters}
            <AuditSort
              orderBy={orderBy}
              orderDirection={orderDirection}
              // The API orders a group's audit by email, not by the name the rows show.
              nameLabel="Email"
              onChange={handleSortSelect}
            />
          </TableTopBar>
          <AccessRowList aria-label="audit">
            {rows.map((row) => (
              <AccessRow
                key={row.id}
                tint={auditTint(row.ended_at)}
                primary={<Deletable name={displayUserName(row.user)} deleted={row.user?.deleted_at != null} />}
                badge={<RowBadge label={row.is_owner ? 'Owner' : 'Member'} />}
                secondary={
                  <>
                    <AccessPathChip roleName={row.role_group_mapping?.role_group?.name} />
                    <span>· {auditSpan(row.created_at, row.ended_at)}</span>
                  </>
                }>
                <AuditSummary>
                  Added as {row.is_owner ? 'an owner' : 'a member'} of <b>{group.name}</b>
                  {row.role_group_mapping == null ? (
                    ', directly'
                  ) : (
                    <>
                      {' '}
                      through <b>{row.role_group_mapping.role_group?.name}</b>
                    </>
                  )}
                  {hasEnded(row.ended_at) ? '; this access has ended.' : '.'}
                </AuditSummary>
                <AuditDetails
                  details={[
                    ['Email', row.user?.email.toLowerCase()],
                    ['Started', auditDate(row.created_at, 'Unknown')],
                    ['Added by', <AuditActor key="added" actor={row.created_actor} />],
                    ['Ending', auditDate(row.ended_at)],
                    ['Removed by', hasEnded(row.ended_at) ? <AuditActor key="removed" actor={row.ended_actor} /> : '—'],
                    ['Justification', row.created_reason || '—'],
                  ]}
                />
                <Stack direction="row" useFlexGap sx={{gap: 1, flexWrap: 'wrap'}}>
                  {row.access_request != null && <ViewAccessRequest id={row.access_request.id} />}
                </Stack>
                <OpenPageLink
                  to={
                    row.user?.deleted_at != null
                      ? `/users/${row.user?.id ?? ''}`
                      : `/users/${(row.user?.email ?? '').toLowerCase()}`
                  }
                  icon={<PersonIcon />}>
                  Open {displayUserName(row.user)}&apos;s profile
                </OpenPageLink>
              </AccessRow>
            ))}
          </AccessRowList>
          {rows.length === 0 && (
            <Typography variant="body2" sx={{color: 'text.secondary', px: 2, py: 1.5}}>
              None
            </Typography>
          )}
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
      <ChangeTitle title={`${group.name} Audit`} />
      <TableContainer component={Paper}>
        <TableTopBar
          title={`Group Audit: ${group.name}`}
          link={group.deleted_at != null ? `/groups/${group.id}` : `/groups/${group.name}`}>
          {filters}
          {search}
        </TableTopBar>
        <Table sx={{minWidth: 650}} size="small" aria-label="groups">
          <TableHead>
            <TableRow>
              <TableCell>
                <TableSortLabel
                  active={orderBy === 'moniker'}
                  direction={orderBy === 'moniker' ? orderDirection : 'desc'}
                  onClick={handleSortChange('moniker')}>
                  User Name
                </TableSortLabel>
              </TableCell>
              <TableCell>User Email</TableCell>
              <TableCell>Member or Owner</TableCell>
              <TableCell>Direct or via Role</TableCell>
              <TableCell>
                <TableSortLabel
                  active={orderBy === 'created_at'}
                  direction={orderBy === 'created_at' ? orderDirection : 'desc'}
                  onClick={handleSortChange('created_at')}>
                  Started
                </TableSortLabel>
              </TableCell>
              <TableCell>Added by</TableCell>
              <TableCell>
                <TableSortLabel
                  active={orderBy === 'ended_at'}
                  direction={orderBy === 'ended_at' ? orderDirection : 'desc'}
                  onClick={handleSortChange('ended_at')}>
                  Ending
                </TableSortLabel>
              </TableCell>
              <TableCell>Removed by</TableCell>
              <TableCell align="center">Access Request</TableCell>
              <TableCell align="center">Justification</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row: AuditUserGroupRow) => (
              <TableRow
                key={row.id}
                sx={{
                  bgcolor: ({palette: {highlight}}) =>
                    row.ended_at == null || dayjs().isBefore(dayjs(row.ended_at))
                      ? highlight.success.main
                      : highlight.danger.main,
                }}>
                <TableCell>
                  {(row.user?.deleted_at ?? null) != null ? (
                    <Link
                      to={`/users/${row.user?.id ?? ''}`}
                      sx={{textDecoration: 'line-through', color: 'inherit'}}
                      component={RouterLink}>
                      {displayUserName(row.user)}
                    </Link>
                  ) : (
                    <Link
                      to={`/users/${(row.user?.email ?? '').toLowerCase()}`}
                      sx={{textDecoration: 'none', color: 'inherit'}}
                      component={RouterLink}>
                      {displayUserName(row.user)}
                    </Link>
                  )}
                </TableCell>
                <TableCell>
                  {(row.user?.deleted_at ?? null) != null ? (
                    <Link
                      to={`/users/${row.user?.id ?? ''}`}
                      sx={{textDecoration: 'line-through', color: 'inherit'}}
                      component={RouterLink}>
                      {row.user?.email.toLowerCase()}
                    </Link>
                  ) : (
                    <Link
                      to={`/users/${(row.user?.email ?? '').toLowerCase()}`}
                      sx={{textDecoration: 'none', color: 'inherit'}}
                      component={RouterLink}>
                      {row.user?.email.toLowerCase()}
                    </Link>
                  )}
                </TableCell>
                <TableCell>{row.is_owner ? 'Owner' : 'Member'}</TableCell>
                <TableCell>
                  {row.role_group_mapping == null ? (
                    <Chip key="direct" label="Direct" color="primary" />
                  ) : (
                    <Chip
                      label={row.role_group_mapping?.role_group?.name}
                      color="primary"
                      onClick={() => void navigate(`/roles/${row.role_group_mapping?.role_group?.name}`)}
                    />
                  )}
                </TableCell>
                <TableCell>
                  <Started memberships={[row]} />
                </TableCell>
                <TableCell>
                  {(row.created_actor?.deleted_at ?? null) != null ? (
                    <Link
                      to={`/users/${row.created_actor?.id ?? ''}`}
                      sx={{textDecoration: 'line-through', color: 'inherit'}}
                      component={RouterLink}>
                      {displayUserName(row.created_actor)}
                    </Link>
                  ) : (
                    <Link
                      to={`/users/${(row.created_actor?.email ?? '').toLowerCase()}`}
                      sx={{textDecoration: 'none', color: 'inherit'}}
                      component={RouterLink}>
                      {displayUserName(row.created_actor)}
                    </Link>
                  )}
                </TableCell>
                <TableCell>
                  <Ending memberships={[row]} />
                </TableCell>
                <TableCell>
                  {row.ended_at != null && dayjs().isAfter(dayjs(row.ended_at)) ? (
                    (row.ended_actor?.deleted_at ?? null) != null ? (
                      <Link
                        to={`/users/${row.ended_actor?.id ?? ''}`}
                        sx={{textDecoration: 'line-through', color: 'inherit'}}
                        component={RouterLink}>
                        {displayUserName(row.ended_actor)}
                      </Link>
                    ) : (
                      <Link
                        to={`/users/${(row.ended_actor?.email ?? '').toLowerCase()}`}
                        sx={{textDecoration: 'none', color: 'inherit'}}
                        component={RouterLink}>
                        {displayUserName(row.ended_actor)}
                      </Link>
                    )
                  ) : (
                    ''
                  )}
                </TableCell>
                <TableCell align="center">
                  {row.access_request != null ? (
                    <Button
                      variant="contained"
                      size="small"
                      to={`/requests/${row.access_request?.id ?? ''}`}
                      component={RouterLink}>
                      View
                    </Button>
                  ) : null}
                </TableCell>
                <TableCell align="center">
                  {row.created_reason ? <CreatedReason created_reason={row.created_reason} /> : null}
                </TableCell>
              </TableRow>
            ))}
            {emptyRows > 0 && (
              <TableRow style={{height: 33 * emptyRows}}>
                <TableCell colSpan={9} />
              </TableRow>
            )}
          </TableBody>
          <TableFooter>
            <TableRow>
              <TablePagination
                rowsPerPageOptions={perPage}
                colSpan={9}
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
