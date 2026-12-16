import React from 'react';
import {Link as RouterLink} from 'react-router-dom';

import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Chip from '@mui/material/Chip';
import Divider from '@mui/material/Divider';
import Link from '@mui/material/Link';
import Paper from '@mui/material/Paper';
import Table from '@mui/material/Table';
import TableBody from '@mui/material/TableBody';
import TableCell from '@mui/material/TableCell';
import TableContainer from '@mui/material/TableContainer';
import TableHead from '@mui/material/TableHead';
import TableRow from '@mui/material/TableRow';
import Typography from '@mui/material/Typography';
import useMediaQuery from '@mui/material/useMediaQuery';
import {useTheme} from '@mui/material/styles';

import {displayUserName} from '../helpers';
import {ACCESS_APP_RESERVED_NAME} from '../authorization';
import {OktaUserSummary, RequestReviewers as RequestReviewersData} from '../api/apiSchemas';
import {AccessRow, AccessRowList} from './rows/AccessRow';
import {RowSection} from './rows/DetailRows';

type OwnerLevel = RequestReviewersData['reviewers_by_level'][number]['owner_level'];

interface RequestReviewersProps {
  reviewers: RequestReviewersData | undefined;
  // Names the group_owners level.
  groupName?: string | null;
  // Names the app_owners level.
  appName?: string | null;
}

function levelTitle(level: OwnerLevel, groupName?: string | null, appName?: string | null): string {
  switch (level) {
    case 'group_owners':
      return `${groupName ?? 'Group'} Owners`;
    case 'app_owners':
      return `${appName ?? 'App'} App Owners`;
    case 'access_admins':
      return `${ACCESS_APP_RESERVED_NAME} Admins`;
  }
}

function sortByName(a: OktaUserSummary, b: OktaUserSummary): number {
  return displayUserName(a).localeCompare(displayUserName(b));
}

// What the intro says about assignment, given how many levels have an eligible reviewer.
function assignmentNote(levelCount: number): string | null {
  if (levelCount == 0) {
    return null;
  }
  if (levelCount == 1) {
    return "It's assigned to the reviewers below.";
  }
  return "It's assigned to the first group of reviewers below; the others who can review it are listed in order if you need to escalate.";
}

interface ReviewerRowsProps {
  title: string;
  // Whether the request is assigned to this level, the nearest with an eligible reviewer.
  assigned: boolean;
  reviewers: OktaUserSummary[];
}

// One owner level's reviewers on a narrow screen: a titled section of rows, each linking to the person.
function ReviewerRows({title, assigned, reviewers}: ReviewerRowsProps) {
  return (
    <RowSection
      title={title}
      count={reviewers.length}
      description={assigned ? <Chip label="Assigned" size="small" color="primary" /> : undefined}>
      <AccessRowList aria-label={title}>
        {[...reviewers].sort(sortByName).map((user) => (
          <AccessRow
            key={user.id}
            to={`/users/${user.email.toLowerCase()}`}
            primary={displayUserName(user)}
            secondary={user.email.toLowerCase()}
          />
        ))}
      </AccessRowList>
    </RowSection>
  );
}

/**
 * A pending request's eligible reviewers, one table per owner level nearest first, or below `md`
 * one section of rows per level. The first level is the one the request is assigned to; see the
 * backend `RequestReviewers` schema.
 *
 * @param props.reviewers - the request's `reviewers`, or `undefined` while they load
 * @param props.groupName - names the group owners level
 * @param props.appName - names the app owners level
 * @returns the reviewers, or nothing while they load
 */
export default function RequestReviewers({reviewers, groupName, appName}: RequestReviewersProps) {
  const compact = useMediaQuery(useTheme().breakpoints.down('md'), {noSsr: true});
  if (reviewers == undefined) {
    return null;
  }

  return (
    <Box sx={{my: 2}}>
      <Paper sx={{p: 2}}>
        <Typography variant="body1">
          Request is <b>pending</b>. {assignmentNote(reviewers.reviewers_by_level.length)}
        </Typography>
      </Paper>
      {reviewers.reviewers_by_level.length == 0 ? (
        <Alert severity="warning" sx={{mt: 1}}>
          No one is currently eligible to review this request.
        </Alert>
      ) : null}
      {reviewers.reviewers_by_level.map(({owner_level, reviewers: users}, index) =>
        compact ? (
          <Box key={owner_level} sx={{mt: 1}}>
            <ReviewerRows title={levelTitle(owner_level, groupName, appName)} assigned={index == 0} reviewers={users} />
          </Box>
        ) : (
          <Paper key={owner_level} sx={{p: 2, mt: 1}}>
            <TableContainer>
              <Table size="small" aria-label={owner_level}>
                <TableHead>
                  <TableRow>
                    <TableCell colSpan={3}>
                      <Box sx={{display: 'flex', alignItems: 'center', gap: 1}}>
                        <Typography variant="h6" sx={{color: 'text.accent'}}>
                          {levelTitle(owner_level, groupName, appName)}
                        </Typography>
                        {index == 0 ? <Chip label="Assigned" size="small" color="primary" /> : null}
                      </Box>
                    </TableCell>
                  </TableRow>
                  <TableRow>
                    <TableCell>Name</TableCell>
                    <TableCell>Email</TableCell>
                    <TableCell>
                      <Box sx={{display: 'flex', justifyContent: 'flex-end', alignItems: 'right'}}>
                        <Divider sx={{mx: 2}} orientation="vertical" flexItem />
                        Total Reviewers: {users.length}
                      </Box>
                    </TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {[...users].sort(sortByName).map((user) => (
                    <TableRow key={user.id}>
                      <TableCell>
                        <Link
                          to={`/users/${user.email.toLowerCase()}`}
                          sx={{textDecoration: 'none', color: 'inherit'}}
                          component={RouterLink}>
                          {displayUserName(user)}
                        </Link>
                      </TableCell>
                      <TableCell colSpan={2}>
                        <Link
                          to={`/users/${user.email.toLowerCase()}`}
                          sx={{textDecoration: 'none', color: 'inherit'}}
                          component={RouterLink}>
                          {user.email.toLowerCase()}
                        </Link>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </Paper>
        ),
      )}
    </Box>
  );
}
