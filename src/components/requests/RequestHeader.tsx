import React from 'react';

import Avatar from '@mui/material/Avatar';
import Divider from '@mui/material/Divider';
import Grid from '@mui/material/Grid';
import Paper from '@mui/material/Paper';
import {SxProps, Theme} from '@mui/material/styles';
import Typography from '@mui/material/Typography';

import {sxEntries} from '../../helpers';
import {RequestStatusIcon, requestStatusColor} from './requestStatus';

interface RequestHeaderProps {
  status?: string;
  // Who is asking, what they are asking for, and what of, one line each.
  subject: React.ReactNode;
  action: React.ReactNode;
  target: React.ReactNode;
  summarySx?: SxProps<Theme>;
}

// The status tile and summary card at the top of a request page. Renders two
// items for the page's grid.
export default function RequestHeader({status, subject, action, target, summarySx}: RequestHeaderProps) {
  return (
    <>
      <Grid size={{xs: 12, md: 5, lg: 3}}>
        <Paper
          sx={{
            p: 2,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            height: 240,
          }}>
          <Avatar
            alt={status}
            sx={{bgcolor: `${requestStatusColor(status)}.main`, width: 220, height: 220}}
            variant="rounded">
            <RequestStatusIcon status={status} sx={{width: 220, height: 220}} />
          </Avatar>
        </Paper>
      </Grid>
      <Grid size={{xs: 12, md: 7, lg: 9}}>
        <Paper
          sx={[
            {p: 2, height: 240, display: 'flex', flexDirection: 'column', justifyContent: 'center'},
            ...sxEntries(summarySx),
          ]}>
          <Grid container>
            <Grid sx={{textAlign: 'center', wordBreak: 'break-word'}} size={8}>
              <Typography variant="h4">{subject}</Typography>
              <Typography variant="h5">{action}</Typography>
              <Typography variant="h4" sx={{fontWeight: 500}}>
                {target}
              </Typography>
            </Grid>
            <Divider orientation="vertical" flexItem sx={{mr: '-1px'}} />
            <Grid
              sx={{display: 'flex', flexDirection: 'column', justifyContent: 'center', textAlign: 'center'}}
              size={4}>
              <Typography variant="h6">Status</Typography>
              <Typography variant="h4">
                <b>{status}</b>
              </Typography>
            </Grid>
          </Grid>
        </Paper>
      </Grid>
    </>
  );
}
