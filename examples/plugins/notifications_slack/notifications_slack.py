import asyncio
import logging
import os
import random
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any

import pluggy
from slack_sdk.web.async_client import AsyncWebClient

from api.models import (
    AccessRequest,
    GroupRequest,
    OktaGroup,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    RoleGroupMap,
    RoleRequest,
    ServicePrincipal,
)

notification_hook_impl = pluggy.HookimplMarker("access_notifications")
logger = logging.getLogger(__name__)


async def retry_operation[T](
    operation_func: Callable[[], Awaitable[T]], max_attempts: int = 3, base_delay: float = 1.0, max_delay: float = 10.0
) -> T | None:
    """
    Await an async operation with retries, without propagating exceptions.

    Args:
        operation_func: Async function that performs the operation
        max_attempts: Maximum number of retry attempts
        base_delay: Initial delay between retries in seconds
        max_delay: Maximum delay between retries in seconds

    Returns:
        The result of the operation or None if all attempts fail
    """
    attempt = 0
    delay = base_delay

    while attempt < max_attempts:
        try:
            return await operation_func()
        except Exception as e:  # noqa: BLE001 - retried, then logged; notifications never propagate
            attempt += 1

            # Log differently based on attempt number
            if attempt >= max_attempts:
                logger.error("Max retry attempts (%s) reached. Last error: %s", max_attempts, e)
                return None
            else:
                # Add jitter to avoid thundering herd
                jitter = random.uniform(0, 0.1 * delay)
                sleep_time = min(delay + jitter, max_delay)
                logger.warning(
                    "Operation failed (attempt %s/%s): %s. Retrying in %.2fs", attempt, max_attempts, e, sleep_time
                )
                await asyncio.sleep(sleep_time)
                delay = min(delay * 2, max_delay)  # Exponential backoff

    return None


# Initialize Slack client. AsyncWebClient is the Slack SDK's native-async client
# (aiohttp-backed), so its calls are awaited directly on the event loop.
slack_token = os.environ["SLACK_BOT_TOKEN"]
client = AsyncWebClient(token=slack_token)
alerts_channel = os.environ.get("SLACK_ALERTS_CHANNEL")
CLIENT_ORIGIN_URL = os.environ.get("CLIENT_ORIGIN_URL")  # e.g. "https://access.example.com"


def get_base_url() -> str:
    """Get the base URL for the environment.

    Returns:
        str: The base URL based on the environment.
    """
    # Use CLIENT_ORIGIN_URL if defined; otherwise, determine based on the environment.
    if CLIENT_ORIGIN_URL:
        return CLIENT_ORIGIN_URL

    env = os.environ.get("ENV", "development")
    if env == "production":
        return "https://example.com"
    else:
        return "http://localhost:3000"


def parse_dates(comparison_date: datetime, owner: bool) -> str:
    """Parse dates for notification messages.

    Args:
        comparison_date (datetime): The date to compare.
        owner (bool): Indicates if the user is an owner.

    Returns:
        str: The parsed date description.
    """
    if not comparison_date:
        return "soon"

    just_date = comparison_date.date()
    today = date.today()

    prev_monday = today - timedelta(days=today.weekday())

    if owner:  # 'round' dates to previous Monday
        if prev_monday <= just_date < prev_monday + timedelta(weeks=1):
            return "this week"
        elif prev_monday + timedelta(weeks=1) <= just_date < prev_monday + timedelta(weeks=2):
            return "next week"
        elif prev_monday + timedelta(weeks=2) <= just_date < prev_monday + timedelta(weeks=3):
            return "in two weeks"
        elif prev_monday + timedelta(weeks=3) <= just_date < prev_monday + timedelta(weeks=4):
            return "in three weeks"
        elif prev_monday + timedelta(weeks=4) <= just_date < prev_monday + timedelta(weeks=5):
            return "in four weeks"
    else:
        if just_date == today + timedelta(days=1):  # one day before
            return "tomorrow"
        elif just_date == today + timedelta(weeks=1):  # one week before
            return "in a week"
        elif just_date == today + timedelta(weeks=2):  # 2 weeks before
            return "in two weeks"

    return "soon"


def expiring_access_list_user(expiring_access_list: list[OktaUserGroupMember] | None) -> str:
    """Formats list of expiring access for expiring access individual DMs.

    Args:
        expiring_access_list (list[OktaUserGroupMember] | None): User access expiring soon.

    Returns:
        str: Formatted string of user access expiring soon.
    """
    if not expiring_access_list:
        return ""

    num_expiring = len(expiring_access_list)

    out = ""
    for i in range(min(10, num_expiring)):
        member_owner = "Ownership of" if expiring_access_list[i].is_owner else "Membership to"
        out = out + f"- {member_owner} {expiring_access_list[i].group.name}\n"
    if num_expiring > 10:
        out = out + "and more...\n"

    return out


def expiring_access_list_owner_roles(expiring_access_list: list[RoleGroupMap] | None) -> str:
    """Formats list of expiring role access for expiring access group owner DMs.

    Args:
        expiring_access_list (list[RoleGroupMap] | None): Role access expiring soon.

    Returns:
        str: Formatted string of role access expiring soon.
    """
    if not expiring_access_list:
        return ""

    num_expiring = len(expiring_access_list)

    out = ""
    for i in range(min(10, num_expiring)):
        member_owner = "ownership of" if expiring_access_list[i].is_owner else "membership to"
        out = (
            out + f"- {expiring_access_list[i].role_group.name}'s {member_owner} {expiring_access_list[i].group.name}\n"
        )
    if num_expiring > 10:
        out = out + "and more...\n"

    return out


def expiring_access_list_owner_users(expiring_access_list: list[OktaUserGroupMember] | None) -> str:
    """Formats list of expiring user access for expiring access group owner DMs.

    Args:
        expiring_access_list (list[OktaUserGroupMember] | None): User access expiring soon.

    Returns:
        str: Formatted string of user access expiring soon.
    """
    if not expiring_access_list:
        return ""

    num_expiring = len(expiring_access_list)

    out = ""
    for i in range(min(10, num_expiring)):
        user_name = (
            expiring_access_list[i].user.display_name
            if expiring_access_list[i].user.display_name is not None
            else expiring_access_list[i].user.first_name + " " + expiring_access_list[i].user.last_name
        )
        member_owner = "ownership of" if expiring_access_list[i].is_owner else "membership to"
        out = out + f"- {user_name}'s {member_owner} {expiring_access_list[i].group.name}\n"
    if num_expiring > 10:
        out = out + "and more...\n"

    return out


def expiring_access_list_role_owner(expiring_access_list: list[RoleGroupMap]) -> str:
    """Formats list of expiring role access for expiring access role owner DMs.

    Args:
        expiring_access_list (list[RoleGroupMap] | None): Role access expiring soon.

    Returns:
        str: Formatted string of role access expiring soon.
    """
    if not expiring_access_list:
        return ""

    num_expiring = len(expiring_access_list)

    out = ""
    for i in range(min(10, num_expiring)):
        member_owner = "ownership of" if expiring_access_list[i].is_owner else "membership to"
        out = (
            out + f"- {expiring_access_list[i].role_group.name}'s {member_owner} {expiring_access_list[i].group.name}\n"
        )
    if num_expiring > 10:
        out = out + "and more...\n"

    return out


async def get_user_id_by_email(email: str) -> str | None:
    """Get Slack user ID by email with retry logic.

    Args:
        email (str): The email of the user.

    Returns:
        str | None: The Slack user ID if found, otherwise None.
    """

    async def lookup_user() -> str:
        response = await client.users_lookupByEmail(email=email)
        return response["user"]["id"]

    user_id = await retry_operation(lookup_user)
    if not user_id:
        logger.error("Failed to fetch user ID for %s after multiple attempts", email)

    return user_id


async def send_slack_dm(user: OktaUser, message: str) -> None:
    """Send a direct message to a Slack user with retry logic.

    Uses the Slack SDK's native-async ``AsyncWebClient``, so the API calls are
    awaited directly on the event loop — no thread offload needed (an async
    client, awaited on the event loop).

    Args:
        user (OktaUser): The user to send the message to.
        message (str): The message content.
    """
    user_id = await get_user_id_by_email(user.email)
    if user_id:
        mention_message = f"<@{user_id}> {message}"

        async def send_message() -> dict[str, Any]:
            response = await client.chat_postMessage(
                channel=user_id, text=mention_message, as_user=True, unfurl_links=True, unfurl_media=True
            )
            logger.info("Slack DM sent: %s", response["ts"])
            return response

        result = await retry_operation(send_message)
        if not result:
            logger.error("Failed to send Slack DM to %s after multiple attempts", user.email)


async def send_slack_channel_message(user: OktaUser, message: str) -> None:
    """Send a message to a Slack channel with retry logic.

    See ``send_slack_dm`` — the Slack calls are awaited on the async client.

    Args:
        message (str): The message content.
        user (OktaUser): The user to relate the message to.
    """
    if not alerts_channel:
        return

    user_id = await get_user_id_by_email(user.email)
    if user_id:
        channel_message = f"{user.email} - {message}"

        async def send_message() -> dict[str, Any]:
            response = await client.chat_postMessage(
                channel=alerts_channel, text=channel_message, as_user=True, unfurl_links=True, unfurl_media=True
            )
            logger.info("Slack channel message sent: %s", response["ts"])
            return response

        result = await retry_operation(send_message)
        if not result:
            logger.error("Failed to send message to channel %s after multiple attempts", alerts_channel)


@notification_hook_impl
async def access_request_created(
    access_request: AccessRequest, group: OktaGroup, requester: OktaUser, approvers: list[OktaUser]
) -> None:
    """Notify all the approvers of the access request through a notification.

    Args:
        access_request (AccessRequest): The access request.
        group (OktaGroup): The group for which access is requested.
        requester (OktaUser): The user requesting access.
        approvers (list[OktaUser]): The list of approvers.
    """
    type_of_access = (
        "*ownership* :large_yellow_circle: of" if access_request.request_ownership else "*membership* :white_circle: to"
    )

    access_request_url = get_base_url() + f"/requests/{access_request.id}"

    approver_message = (
        f":pray: {requester.email} has requested {type_of_access} {group.name}.\n\n"
        f"<{access_request_url}|View request to approve or reject>\n\n"
    )

    # Send the message to the approvers
    for approver in approvers:
        await send_slack_dm(approver, approver_message)
    logger.info("Approver message: %s", approver_message)

    # Send the message to the requester only if they're not already an approver
    if requester.id not in [approver.id for approver in approvers]:
        await send_slack_dm(requester, approver_message)
        logger.info("Requester received creation notification")

    # Post to the alerts channel
    await send_slack_channel_message(requester, approver_message)


@notification_hook_impl
async def access_role_request_created(
    role_request: RoleRequest, role: RoleGroup, group: OktaGroup, requester: OktaUser, approvers: list[OktaUser]
) -> None:
    """Notify all the approvers of the role request through a notification.

    Args:
        role_request (AccessRequest): The access request.
        role (RoleGroup): The role for which access is requested.
        group (OktaGroup): The group to which access is requested.
        requester (OktaUser): The user requesting access.
        approvers (list[OktaUser]): The list of approvers.
    """
    type_of_access = "ownership of" if role_request.request_ownership else "membership to"

    role_request_url = get_base_url() + f"/requests/{role_request.id}"

    approver_message = (
        f":pray: {requester.email} has requested that {role.name} is granted {type_of_access} {group.name}.\n\n"
        f"<{role_request_url}|View request to approve or reject>\n\n"
    )

    # Send the message to the approvers
    for approver in approvers:
        await send_slack_dm(approver, approver_message)
    logger.info("Approver message: %s", approver_message)

    # Send the message to the requester only if they're not already an approver
    if requester.id not in [approver.id for approver in approvers]:
        await send_slack_dm(requester, approver_message)
        logger.info("Requester received creation notification")

    # Post to the alerts channel
    await send_slack_channel_message(requester, approver_message)


@notification_hook_impl
async def access_group_request_created(
    group_request: GroupRequest, requester: OktaUser | ServicePrincipal, approvers: list[OktaUser]
) -> None:
    """Notify the approvers that a group creation has been requested.

    Args:
        group_request (GroupRequest): The group request.
        requester (OktaUser | ServicePrincipal): The user or service principal requesting the group.
        approvers (list[OktaUser]): The list of approvers.
    """
    group_request_url = get_base_url() + f"/group-requests/{group_request.id}"

    group_type_labels = {
        "okta_group": "group",
        "role_group": "role",
        "app_group": "app group",
    }
    group_type_label = group_type_labels.get(group_request.requested_group_type, "group")

    requester_label = (
        f"Service {requester.display_name}" if isinstance(requester, ServicePrincipal) else requester.email
    )
    approver_message = (
        f":pray: {requester_label} has requested the creation of the {group_type_label} "
        f"*{group_request.requested_group_name}*.\n\n"
        f"<{group_request_url}|View request to approve or reject>\n\n"
    )

    # Send the message to the approvers
    for approver in approvers:
        await send_slack_dm(approver, approver_message)
    logger.info("Approver message: %s", approver_message)

    # A service principal has no Slack account to message.
    if isinstance(requester, ServicePrincipal):
        return

    # Send the message to the requester only if they're not already an approver
    if requester.id not in [approver.id for approver in approvers]:
        await send_slack_dm(requester, approver_message)
        logger.info("Requester received group request creation notification")

    # Post to the alerts channel
    await send_slack_channel_message(requester, approver_message)


@notification_hook_impl
async def access_request_completed(
    access_request: AccessRequest,
    group: OktaGroup,
    requester: OktaUser,
    approvers: list[OktaUser],
) -> None:
    """Notify the requester that their access request has been processed.

    Args:
        access_request (AccessRequest): The access request.
        group (OktaGroup): The group for which access is requested.
        requester (OktaUser): The user requesting access.
        approvers (list[OktaUser]): The list of approvers.
    """
    access_request_url = get_base_url() + f"/requests/{access_request.id}"
    emoji = ":white_check_mark:" if access_request.status.lower() == "approved" else ":x:"

    requester_message = (
        f"{emoji} Request for access to {group.name} has been {access_request.status.lower()}.\n\n"
        f"<{access_request_url}|View request>\n"
    )

    # Send the message to the requester
    await send_slack_dm(requester, requester_message)
    logger.info("Requester message: %s", requester_message)

    # Send the message to all approvers (except the requester)
    for approver in approvers:
        if approver.id != requester.id:  # Skip if approver is the requester
            await send_slack_dm(approver, requester_message)
    logger.info("Approvers received completion notification")

    # Post to the alerts channel
    await send_slack_channel_message(requester, requester_message)


@notification_hook_impl
async def access_group_request_completed(
    group_request: GroupRequest,
    group: OktaGroup | None,
    requester: OktaUser | ServicePrincipal,
    approvers: list[OktaUser],
    notify_requester: bool,
) -> None:
    """Notify the requester that their group request has been processed.

    Args:
        group_request (GroupRequest): The group request.
        group (Optional[OktaGroup]): The group created (None if rejected).
        requester (OktaUser | ServicePrincipal): The user or service principal requesting the group.
        approvers (list[OktaUser]): The list of approvers.
        notify_requester (bool): Whether to notify the requester.
    """
    group_request_url = get_base_url() + f"/group-requests/{group_request.id}"
    emoji = ":white_check_mark:" if group_request.status.lower() == "approved" else ":x:"

    group_name = (
        group.name if group is not None else (group_request.resolved_group_name or group_request.requested_group_name)
    )

    message = (
        f"{emoji} Request to create the group {group_name} has been {group_request.status.lower()}.\n\n"
        f"<{group_request_url}|View request>\n"
    )

    # Send the message to the requester
    if notify_requester:
        await send_slack_dm(requester, message)
        logger.info("Requester message: %s", message)

    # Send the message to all approvers (except the requester)
    for approver in approvers:
        if approver.id != requester.id:
            await send_slack_dm(approver, message)
    logger.info("Approvers received group request completion notification")

    # A service principal has no Slack account to relate the channel post to.
    if isinstance(requester, ServicePrincipal):
        return

    # Post to the alerts channel
    await send_slack_channel_message(requester, message)


@notification_hook_impl
async def access_expiring_user(
    user: OktaUser,
    expiration_datetime: datetime,
    okta_user_group_members: list[OktaUserGroupMember],
) -> None:
    """Notify individuals that their access to a group is expiring soon.

    Args:
        user (OktaUser): The user whose access is expiring.
        expiration_datetime (datetime): The expiration date and time.
        okta_user_group_members (list[OktaUserGroupMember]): List of expiring memberships and ownerships.
    """
    expiring_access_url = get_base_url() + "/expiring-groups?user_id=@me"

    expiring_access_list = expiring_access_list_user(okta_user_group_members)
    count_of_expirations = len(okta_user_group_members)

    message = (
        f"You have access to {count_of_expirations} groups that will be expiring {parse_dates(expiration_datetime, False)}\n\n"
        f"{expiring_access_list}.\n"
        f"<{expiring_access_url}|View your access and, if needed, create a request to renew it.>"
    )

    # Send the message to the individual user with expiring access
    await send_slack_dm(user, message)
    logger.info("User message: %s", message)

    # Post to the alerts channel
    await send_slack_channel_message(user, message)


@notification_hook_impl
async def access_expiring_owner(
    owner: OktaUser,
    expiration_datetime: datetime,
    group_user_associations: list[OktaUserGroupMember] | None,
    role_group_associations: list[RoleGroupMap] | None,
) -> None:
    """Notify group owners that individuals or roles access to a group is expiring soon.

    Args:
        owner (OktaUser): The owner of the group.
        expiration_datetime (datetime): The expiration date and time.
        group_user_associations (list[OktaUserGroupMember] | None): List of memberships and ownerships expiring.
        role_group_associations (list[RoleGroupMap] | None): List of role memberships and ownerships expiring.
    """
    if group_user_associations is not None and len(group_user_associations) > 0:
        expiring_access_url = get_base_url() + "/expiring-groups?owner_id=@me"

        num_users = len(group_user_associations)

        (user_or_users, is_are) = ("A user", "is") if num_users == 1 else (str(num_users) + " users", "are")
        group_or_groups = "a group" if len(group_user_associations) == 1 else "groups"
        expiring_access_list = expiring_access_list_owner_users(group_user_associations)

        message = (
            f"{user_or_users} that {is_are} granted access to {group_or_groups} you own will lose access "
            f"{parse_dates(expiration_datetime, True)}\n\n"
            f"{expiring_access_list}\n"
            f"Please <{expiring_access_url}|review expiring individual access> to decide whether it should be ended or renewed.\n\n"
        )

        # Send the message to the group owner about the users with expiring access
        await send_slack_dm(owner, message)
        logger.info("Owner message: %s", message)

        # Post to the alerts channel
        await send_slack_channel_message(owner, message)

    if role_group_associations is not None and len(role_group_associations) > 0:
        expiring_access_url = get_base_url() + "/expiring-roles?owner_id=@me"

        num_roles = len(role_group_associations)

        (role_or_roles, is_are) = ("A role", "is") if num_roles == 1 else (str(num_roles) + " roles", "are")
        group_or_groups = "a group" if len(role_group_associations) == 1 else "groups"
        expiring_access_list = expiring_access_list_owner_roles(role_group_associations)

        message = (
            f"{role_or_roles} that {is_are} granted access to {group_or_groups} you own will lose access "
            f"{parse_dates(expiration_datetime, True)}\n\n"
            f"{expiring_access_list}\n"
            f"Please <{expiring_access_url}|review expiring role-based access> to decide whether it should be ended or renewed.\n\n"
        )

        # Send the message to the group owner about the roles with expiring access
        await send_slack_dm(owner, message)
        logger.info("Owner message: %s", message)

        # Post to the alerts channel
        await send_slack_channel_message(owner, message)


@notification_hook_impl
async def access_expiring_role_owner(owner: OktaUser, roles: list[RoleGroupMap], expiration_datetime: datetime) -> None:
    """Notify role owners that roles they own will be losing access to groups soon.

    Args:
        owner (OktaUser): The owner of the group.
        roles (list[RoleGroupMap]): List of role memberships and ownerships expiring.
        expiration_datetime (datetime): The expiration date and time.
    """
    expiring_access_url = get_base_url() + "/expiring-roles?role_owner_id=@me"

    expiring_access_list = expiring_access_list_role_owner(roles)
    count_of_expirations = len(roles)
    role_or_roles = "A role" if count_of_expirations == 1 else str(count_of_expirations) + " roles"

    message = (
        f"{role_or_roles} that you own will be losing access {parse_dates(expiration_datetime, False)}\n\n"
        f"{expiring_access_list}.\n"
        f"<{expiring_access_url}|View expiring access and, if needed, create a request to renew it.>)"
    )

    # Send the message to the group owner about the roles with expiring access
    await send_slack_dm(owner, message)
    logger.info("Role owner message: %s", message)

    # Post to the alerts channel
    await send_slack_channel_message(owner, message)
