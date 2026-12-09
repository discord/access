import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';

import {OktaUserGroupMemberDetail, RoleGroupMapDetail, AuditUserGroupRow, AuditGroupRoleRow} from '../api/apiSchemas';

dayjs.extend(RelativeTime);

type MembershipLike = OktaUserGroupMemberDetail | RoleGroupMapDetail | AuditUserGroupRow | AuditGroupRoleRow;

function selectLastTime(a: MembershipLike, b: MembershipLike): MembershipLike {
  if (a.ended_at == null) return a;
  if (b.ended_at == null) return b;
  if (dayjs(a.ended_at).isAfter(dayjs(b.ended_at))) {
    return a;
  } else {
    return b;
  }
}

export function latestMembership(memberships: Array<MembershipLike>): MembershipLike {
  return memberships.reduce(selectLastTime);
}

// Reads within a sentence: "never ends", "ends in 3 months" or "ended 2 days ago".
export function endingPhrase(endedAt: string | null | undefined): string {
  if (endedAt == null) return 'never ends';
  const when = dayjs(endedAt).startOf('second');
  return `${when.isBefore(dayjs()) ? 'ended' : 'ends'} ${when.fromNow()}`;
}

/**
 * When expiring access ends, within a row's line, and whether it was reviewed and left to end.
 *
 * @param props.endedAt - when the access ends or ended, or null for never
 * @param props.reviewed - whether an owner reviewed it and chose not to renew it
 * @returns the phrase, with the exact time on hover
 */
export function ExpiringPhrase({endedAt, reviewed}: {endedAt: string | null | undefined; reviewed?: boolean | null}) {
  // One element, so a row's line wraps within the phrase rather than before its second half.
  return (
    <span>
      <span title={endedAt ?? undefined}>{endingPhrase(endedAt)}</span>
      {reviewed && ' · reviewed, not renewed'}
    </span>
  );
}

// Stands alone, with the date: "Never ends" or "Ends in 3 months · Feb 18, 2027".
export function endingDetail(endedAt: string | null | undefined): string {
  if (endedAt == null) return 'Never ends';
  const phrase = endingPhrase(endedAt);
  return `${phrase.charAt(0).toUpperCase()}${phrase.slice(1)} · ${dayjs(endedAt).format('MMM D, YYYY')}`;
}

interface EndingProps {
  memberships: Array<MembershipLike>;
}

export default function Ending(props: EndingProps) {
  const lastMembership = latestMembership(props.memberships);

  return lastMembership.ended_at == null ? (
    <span>Never</span>
  ) : (
    <span title={lastMembership.ended_at}>{dayjs(lastMembership.ended_at).startOf('second').fromNow()}</span>
  );
}
