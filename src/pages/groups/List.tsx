import React from 'react';

import {useSearchParams, useNavigate} from 'react-router-dom';

import Button from '@mui/material/Button';
import Paper from '@mui/material/Paper';
import TagIcon from '@mui/icons-material/Sell';
import Table from '@mui/material/Table';
import TableBody from '@mui/material/TableBody';
import TableCell from '@mui/material/TableCell';
import TableContainer from '@mui/material/TableContainer';
import TableFooter from '@mui/material/TableFooter';
import TableHead from '@mui/material/TableHead';
import TablePagination from '@mui/material/TablePagination';
import TableRow from '@mui/material/TableRow';

import {useCurrentUser} from '../../authentication';
import ChangeTitle from '../../tab-title';
import CreateUpdateGroup from './CreateUpdate';
import {emptyTableRows, displayGroupType, perPage} from '../../helpers';
import {useGroups} from '../../api/apiComponents';
import {GroupSummary} from '../../api/apiSchemas';
import TablePaginationActions from '../../components/actions/TablePaginationActions';
import TableTopBar, {TableTopBarAutocomplete} from '../../components/TableTopBar';
import LinkTableRow from '../../components/LinkTableRow';
import MarkdownDescription from '../../components/MarkdownDescription';
import {useSearchInput} from '../../useSearchInput';
import useMediaQuery from '@mui/material/useMediaQuery';
import {useTheme} from '@mui/material/styles';
import {AccessRow, AccessRowList} from '../../components/rows/AccessRow';
import {RowsPagination} from '../../components/rows/RowsPagination';
import {RowsFallback} from '../../components/rows/EmptyRows';
import {RowBadge} from '../../components/rows/RowChips';

export default function ListGroups() {
  const navigate = useNavigate();
  // Below `md` the table, at least 650px wide, becomes rows.
  const compact = useMediaQuery(useTheme().breakpoints.down('md'), {noSsr: true});
  const currentUser = useCurrentUser();

  const [searchParams, setSearchParams] = useSearchParams();

  const [searchQuery, setSearchQuery] = React.useState<string | null>(null);
  const [searchInput, setSearchInput] = useSearchInput(searchParams);

  const [page, setPage] = React.useState(0);
  const [rowsPerPage, setRowsPerPage] = React.useState(20);

  React.useEffect(() => {
    setSearchQuery(searchParams.get('q') ?? null);
    setPage(parseInt(searchParams.get('page') ?? '0', 10));
    setRowsPerPage(parseInt(searchParams.get('size') ?? '20', 10));
  }, [searchParams]);

  const {data, error} = useGroups({
    queryParams: Object.assign({page: page + 1, size: rowsPerPage}, searchQuery == null ? null : {q: searchQuery}),
  });

  const {data: searchData} = useGroups({
    queryParams: {page: 1, size: 10, q: searchInput},
  });

  const rows = data?.items ?? [];
  const totalRows = data?.total ?? 0;

  // If there's only one search result, just redirect to that group's page
  if (searchQuery != null && totalRows == 1) {
    void navigate('/groups/' + rows[0].name, {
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
      setSearchParams((params) => {
        params.set('page', '0');
        params.set('q', newValue);
        return params;
      });
      setPage(0);
    }
    setSearchQuery(newValue);
  };

  const search = (
    <TableTopBarAutocomplete
      options={searchRows.map((row: GroupSummary) => row.name)}
      onChange={handleSearchSubmit}
      onInputChange={(event, newInputValue) => setSearchInput(newInputValue)}
      defaultValue={searchQuery}
    />
  );

  if (compact) {
    return (
      <>
        <ChangeTitle title="Groups" />
        <Paper>
          <TableTopBar title="Groups" search={search}>
            <Button variant="contained" onClick={() => void navigate('/tags/')} endIcon={<TagIcon />}>
              Tags
            </Button>
            <CreateUpdateGroup currentUser={currentUser}></CreateUpdateGroup>
          </TableTopBar>
          <AccessRowList aria-label="groups">
            {rows.map((row: GroupSummary) => (
              <AccessRow
                key={row.id}
                to={`/groups/${row.name}`}
                primary={row.name}
                badge={row.type === 'okta_group' ? undefined : <RowBadge label={displayGroupType(row)} />}
                secondary={<MarkdownDescription description={row.description} inline />}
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
      <ChangeTitle title="Groups" />
      <TableContainer component={Paper}>
        <TableTopBar title="Groups">
          <Button variant="contained" onClick={() => void navigate('/tags/')} endIcon={<TagIcon />}>
            Tags
          </Button>
          <CreateUpdateGroup currentUser={currentUser}></CreateUpdateGroup>
          {search}
        </TableTopBar>
        <Table sx={{minWidth: 650}} size="small" aria-label="groups">
          <TableHead>
            <TableRow>
              <TableCell>Name</TableCell>
              <TableCell>Type</TableCell>
              <TableCell colSpan={2}>Description</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row: GroupSummary) => (
              <LinkTableRow to={`/groups/${row.name}`} key={row.id}>
                <TableCell>{row.name}</TableCell>
                <TableCell>{displayGroupType(row)}</TableCell>
                <TableCell colSpan={2}>
                  <MarkdownDescription description={row.description} inline />
                </TableCell>
              </LinkTableRow>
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
                colSpan={4}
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
