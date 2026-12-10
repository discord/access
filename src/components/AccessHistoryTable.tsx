import React from 'react';
import {Link as RouterLink} from 'react-router-dom';

import Link from '@mui/material/Link';
import Table from '@mui/material/Table';
import TableBody from '@mui/material/TableBody';
import TableCell from '@mui/material/TableCell';
import TableContainer from '@mui/material/TableContainer';
import TableHead from '@mui/material/TableHead';
import TableRow from '@mui/material/TableRow';
import TablePagination from '@mui/material/TablePagination';
import Typography from '@mui/material/Typography';

import {AuditGroupRoleRow, AuditUserGroupRow} from '../api/apiSchemas';
import {displayUserName} from '../helpers';
import Started from './Started';
import Ending from './Ending';
import InlineReason from './InlineReason';
import AccessMethodChip from './AccessMethodChip';
import TablePaginationActions from './actions/TablePaginationActions';

// Rows from the user-group and group-role audit endpoints
type AccessAuditEntry = AuditUserGroupRow | AuditGroupRoleRow;

interface AccessHistoryTableProps {
  accessEntries: AccessAuditEntry[];
  highlightColor: 'success' | 'danger';
  showEndedBy: boolean;
  emptyMessage?: string;
}

export default function AccessHistoryTable({
  accessEntries,
  highlightColor,
  showEndedBy,
  emptyMessage,
}: AccessHistoryTableProps) {
  const [page, setPage] = React.useState(0);
  const rowsPerPage = 20;
  const handleChangePage = (event: unknown, newPage: number) => {
    setPage(newPage);
  };

  const columns = [
    'Access Type',
    'Method',
    'Started',
    'Ending',
    showEndedBy ? 'Removed by' : 'Added by',
    'Access Reason',
  ];

  if (accessEntries.length === 0) {
    return (
      <Typography
        variant="body2"
        align="center"
        sx={{
          color: 'text.secondary',
          my: 2,
        }}>
        {emptyMessage}
      </Typography>
    );
  }

  return (
    <>
      <TableContainer>
        <Table size="small" aria-label="access history">
          <TableHead>
            <TableRow>
              {columns.map((col) => (
                <TableCell key={col}>{col}</TableCell>
              ))}
            </TableRow>
          </TableHead>
          <TableBody>
            {accessEntries.slice(page * rowsPerPage, page * rowsPerPage + rowsPerPage).map((access) => (
              <TableRow
                key={access.id}
                sx={{
                  backgroundColor: highlightColor,
                }}>
                <TableCell>{access.is_owner ? 'Owner' : 'Member'}</TableCell>
                <TableCell>
                  <AccessMethodChip
                    roleGroupMapping={'role_group_mapping' in access ? access.role_group_mapping : undefined}
                  />
                </TableCell>
                <TableCell>
                  <Started memberships={[access]} />
                </TableCell>
                <TableCell>
                  <Ending memberships={[access]} />
                </TableCell>
                <TableCell>
                  {showEndedBy ? (
                    access.ended_actor ? (
                      <Link
                        to={`/users/${access.ended_actor?.email?.toLowerCase?.()}`}
                        sx={{textDecoration: 'none', color: 'inherit'}}
                        component={RouterLink}>
                        {displayUserName(access.ended_actor)}
                      </Link>
                    ) : (
                      'System'
                    )
                  ) : access.created_actor ? (
                    <Link
                      to={`/users/${access.created_actor?.email?.toLowerCase?.()}`}
                      sx={{textDecoration: 'none', color: 'inherit'}}
                      component={RouterLink}>
                      {displayUserName(access.created_actor)}
                    </Link>
                  ) : (
                    'System'
                  )}
                </TableCell>
                <TableCell>
                  {access.created_reason ? <InlineReason reason={access.created_reason} /> : <InlineReason />}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
      <TablePagination
        component="div"
        count={accessEntries.length}
        page={page}
        onPageChange={handleChangePage}
        ActionsComponent={TablePaginationActions}
        rowsPerPage={rowsPerPage}
        rowsPerPageOptions={[]}
      />
    </>
  );
}
