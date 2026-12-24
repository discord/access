from api.models import OktaGroup

#: The error for a change Access does not make to a group it does not manage.
UNMANAGED_GROUP_ERROR = "Groups not managed by Access cannot be modified"


def can_request_access(group: OktaGroup, *, ownership: bool) -> bool:
    """Whether an access request for `group` may be created or approved.

    Any request is allowed for a managed group. For an externally managed role
    only an ownership request is, since Access manages who owns the role but not
    who is in it. No request is allowed for any other unmanaged group.

    Args:
        group: The requested group.
        ownership: Whether the request is for ownership rather than membership.

    Returns:
        True if the request is allowed.
    """
    if group.is_managed:
        return True
    return ownership and group.is_externally_managed_role
