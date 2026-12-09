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

// Reads within a sentence: "never ends" or "ends in 3 months".
export function endingPhrase(endedAt: string | null | undefined): string {
  return endedAt == null ? 'never ends' : `ends ${dayjs(endedAt).startOf('second').fromNow()}`;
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
