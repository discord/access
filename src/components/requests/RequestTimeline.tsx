import React from 'react';

import Timeline from '@mui/lab/Timeline';
import TimelineConnector from '@mui/lab/TimelineConnector';
import TimelineContent from '@mui/lab/TimelineContent';
import TimelineDot from '@mui/lab/TimelineDot';
import TimelineItem from '@mui/lab/TimelineItem';
import TimelineOppositeContent, {timelineOppositeContentClasses} from '@mui/lab/TimelineOppositeContent';
import TimelineSeparator from '@mui/lab/TimelineSeparator';
import Typography from '@mui/material/Typography';

import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';

import {RequestStatusIcon, requestStatusColor} from './requestStatus';

dayjs.extend(RelativeTime);

function When({at}: {at?: string | null}) {
  return <span title={at ?? undefined}>{dayjs(at).startOf('second').fromNow()}</span>;
}

// Phones have no room for the time column, so the time leads the step instead.
const timeColumnSx = {m: 'auto 0', display: {xs: 'none', sm: 'block'}};
// Long emails and group names break rather than widen the page. Tables keep
// their words whole and scroll in their own container instead.
const contentSx = {
  minWidth: 0,
  overflowWrap: {xs: 'anywhere', sm: 'normal'},
  px: {xs: 1, sm: 2},
  '& .MuiTableCell-root': {overflowWrap: 'normal'},
};

function InlineWhen({at}: {at?: string | null}) {
  return (
    <Typography variant="caption" sx={{display: {xs: 'block', sm: 'none'}, color: 'text.secondary', mt: 2}}>
      <When at={at} />
    </Typography>
  );
}

interface RequestTimelineProps {
  status?: string;
  createdAt?: string | null;
  resolvedAt?: string | null;
  // Marks the first step, the request itself.
  icon: React.ReactNode;
  // What was asked for.
  request: React.ReactNode;
  // How it was resolved, or what can be done while it is pending.
  resolution: React.ReactNode;
}

export default function RequestTimeline({
  status,
  createdAt,
  resolvedAt,
  icon,
  request,
  resolution,
}: RequestTimelineProps) {
  return (
    <Timeline sx={{[`& .${timelineOppositeContentClasses.root}`]: {flex: 0.1}, px: {xs: 0, sm: 2}}}>
      <TimelineItem>
        <TimelineOppositeContent sx={timeColumnSx} align="right">
          <When at={createdAt} />
        </TimelineOppositeContent>
        <TimelineSeparator>
          <TimelineConnector />
          <TimelineDot color="primary">{icon}</TimelineDot>
          <TimelineConnector />
        </TimelineSeparator>
        <TimelineContent sx={contentSx}>
          <InlineWhen at={createdAt} />
          {request}
        </TimelineContent>
      </TimelineItem>
      <TimelineItem>
        <TimelineOppositeContent sx={timeColumnSx} align="right">
          {resolvedAt != null ? <When at={resolvedAt} /> : null}
        </TimelineOppositeContent>
        <TimelineSeparator>
          <TimelineConnector />
          <TimelineDot color={requestStatusColor(status)}>
            <RequestStatusIcon status={status} />
          </TimelineDot>
          <TimelineConnector />
        </TimelineSeparator>
        <TimelineContent sx={contentSx}>
          {resolvedAt != null ? <InlineWhen at={resolvedAt} /> : null}
          {resolution}
        </TimelineContent>
      </TimelineItem>
    </Timeline>
  );
}
