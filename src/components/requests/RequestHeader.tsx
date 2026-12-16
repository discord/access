import React from 'react';

import Avatar from '@mui/material/Avatar';
import Box from '@mui/material/Box';
import Divider from '@mui/material/Divider';
import Grid from '@mui/material/Grid';
import Paper from '@mui/material/Paper';
import {Theme} from '@mui/material/styles';
import Typography from '@mui/material/Typography';

import {RequestStatusIcon, requestStatusColor} from './requestStatus';

interface RequestHeaderProps {
  status?: string;
  // Who is asking, what they are asking for, and what of, one line each.
  subject: React.ReactNode;
  // Shown under the subject, such as who owns a service making the request.
  subjectNote?: React.ReactNode;
  action: React.ReactNode;
  target: React.ReactNode;
}

// Two lines of `h4` are as much as a phone can give the names.
const nameSx = (theme: Theme) => ({[theme.breakpoints.down('sm')]: {fontSize: '1.5rem'}});

// The status tile and summary card at the top of a request page. Renders two
// items for the page's grid. Below `md` the tile gives way to a small icon in
// the card, and on phones the status sits under the summary.
export default function RequestHeader({status, subject, subjectNote, action, target}: RequestHeaderProps) {
  const color = `${requestStatusColor(status)}.main`;
  return (
    <>
      <Grid size={{xs: 12, md: 5, lg: 3}} sx={{display: {xs: 'none', md: 'block'}}}>
        <Paper
          sx={{
            p: 2,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            height: 240,
          }}>
          <Avatar alt={status} sx={{bgcolor: color, width: 220, height: 220}} variant="rounded">
            <RequestStatusIcon status={status} sx={{width: 220, height: 220}} />
          </Avatar>
        </Paper>
      </Grid>
      <Grid size={{xs: 12, md: 7, lg: 9}}>
        <Paper
          sx={{
            p: 2,
            height: {xs: 'auto', md: 240},
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
          }}>
          <Grid container>
            <Grid sx={{textAlign: 'center', wordBreak: 'break-word'}} size={{xs: 12, sm: 8}}>
              <Typography variant="h4" sx={nameSx}>
                {subject}
              </Typography>
              {subjectNote}
              <Typography variant="h5">{action}</Typography>
              <Typography variant="h4" sx={[{fontWeight: 500}, nameSx]}>
                {target}
              </Typography>
            </Grid>
            <Divider orientation="vertical" flexItem sx={{mr: '-1px', display: {xs: 'none', sm: 'block'}}} />
            <Divider sx={{width: '100%', my: 2, display: {xs: 'block', sm: 'none'}}} />
            <Grid
              sx={{
                display: 'flex',
                flexDirection: {xs: 'row', sm: 'column'},
                justifyContent: 'center',
                alignItems: {xs: 'center', sm: 'normal'},
                gap: {xs: 1.5, sm: 0},
                textAlign: 'center',
              }}
              size={{xs: 12, sm: 4}}>
              <Avatar
                alt=""
                sx={{bgcolor: color, width: 40, height: 40, alignSelf: 'center', display: {xs: 'flex', md: 'none'}}}
                variant="rounded">
                <RequestStatusIcon status={status} />
              </Avatar>
              <Box>
                <Typography variant="h6">Status</Typography>
                <Typography variant="h4" sx={nameSx}>
                  <b>{status}</b>
                </Typography>
              </Box>
            </Grid>
          </Grid>
        </Paper>
      </Grid>
    </>
  );
}
