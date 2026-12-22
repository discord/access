from tests.factories import OktaUserFactory


def test_users_with_the_same_name_get_distinct_emails() -> None:
    users = OktaUserFactory.batch(3, first_name="Ada", last_name="Lovelace")

    emails = [user.email for user in users]
    assert len(set(emails)) == len(emails)
    assert all(email.startswith("ada.lovelace.") and email.endswith("@example.com") for email in emails)


def test_explicit_email_is_kept() -> None:
    user = OktaUserFactory.build(email="chosen@example.com")

    assert user.email == "chosen@example.com"
