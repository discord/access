import React from 'react';

import Timeline from '@mui/lab/Timeline';
import TimelineConnector from '@mui/lab/TimelineConnector';
import TimelineContent from '@mui/lab/TimelineContent';
import TimelineDot from '@mui/lab/TimelineDot';
import TimelineItem from '@mui/lab/TimelineItem';
import TimelineOppositeContent, {timelineOppositeContentClasses} from '@mui/lab/TimelineOppositeContent';
import TimelineSeparator from '@mui/lab/TimelineSeparator';

import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';

import {RequestStatusIcon, requestStatusColor} from './requestStatus';

dayjs.extend(RelativeTime);

function When({at}: {at?: string | null}) {
  return <span title={at ?? undefined}>{dayjs(at).startOf('second').fromNow()}</span>;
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
    <Timeline sx={{[`& .${timelineOppositeContentClasses.root}`]: {flex: 0.1}}}>
      <TimelineItem>
        <TimelineOppositeContent sx={{m: 'auto 0'}} align="right">
          <When at={createdAt} />
        </TimelineOppositeContent>
        <TimelineSeparator>
          <TimelineConnector />
          <TimelineDot color="primary">{icon}</TimelineDot>
          <TimelineConnector />
        </TimelineSeparator>
        <TimelineContent>{request}</TimelineContent>
      </TimelineItem>
      <TimelineItem>
        <TimelineOppositeContent sx={{m: 'auto 0'}} align="right">
          {resolvedAt != null ? <When at={resolvedAt} /> : null}
        </TimelineOppositeContent>
        <TimelineSeparator>
          <TimelineConnector />
          <TimelineDot color={requestStatusColor(status)}>
            <RequestStatusIcon status={status} />
          </TimelineDot>
          <TimelineConnector />
        </TimelineSeparator>
        <TimelineContent>{resolution}</TimelineContent>
      </TimelineItem>
    </Timeline>
  );
}
