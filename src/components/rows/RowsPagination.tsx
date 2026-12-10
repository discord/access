import * as React from 'react';
import TablePagination from '@mui/material/TablePagination';

import TablePaginationActions from '../actions/TablePaginationActions';
import {perPage} from '../../helpers';

interface RowsPaginationProps {
  count: number;
  page: number;
  rowsPerPage: number;
  onPageChange: (event: React.MouseEvent<HTMLButtonElement> | null, page: number) => void;
  onRowsPerPageChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => void;
}

// The tables' pager, for a list of rows rather than a table.
export function RowsPagination(props: RowsPaginationProps) {
  return (
    <TablePagination
      component="div"
      rowsPerPageOptions={perPage}
      ActionsComponent={TablePaginationActions}
      labelRowsPerPage="Per page"
      slotProps={{
        select: {inputProps: {'aria-label': 'rows per page'}, native: true},
      }}
      sx={{
        '& .MuiTablePagination-toolbar': {flexWrap: 'wrap', justifyContent: 'flex-end', px: 1},
        '& .MuiTablePagination-spacer': {display: 'none'},
        '& .MuiTablePagination-selectLabel, & .MuiTablePagination-displayedRows': {my: 0},
        '& .MuiTablePagination-input': {mr: 1, ml: 0.5},
        '& .MuiTablePagination-actions': {ml: 0.5},
      }}
      {...props}
    />
  );
}
