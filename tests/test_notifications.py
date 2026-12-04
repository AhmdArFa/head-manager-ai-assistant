"""In-app notification center: storage, audiences, read receipts, email stub."""

from app.notifications import NotificationCenter, NotificationStore, StubEmailNotifier


def make_center(tmp_path):
    store = NotificationStore(tmp_path / "notifications.db")
    email = StubEmailNotifier()
    return NotificationCenter(store, email), store, email


def test_role_notification_visible_to_role_members_and_unread(tmp_path):
    center, store, _ = make_center(tmp_path)
    center.notify(kind="alert", title="تنبيه", body="مصروف كبير", audience_role="finance")

    assert store.unread_count(role="finance", actor="user:fin") == 1
    assert store.unread_count(role="hr", actor="user:hr") == 0
    items = store.list_for(role="finance", actor="user:fin")
    assert len(items) == 1 and items[0].title == "تنبيه" and items[0].read is False


def test_actor_notification_only_reaches_that_actor(tmp_path):
    center, store, _ = make_center(tmp_path)
    center.notify(kind="approval_decided", title="تمت الموافقة", body="APR-1", audience_actor="user:mona")

    assert store.unread_count(role="hr", actor="user:mona") == 1
    assert store.unread_count(role="hr", actor="user:other") == 0


def test_mark_read_is_per_actor(tmp_path):
    center, store, _ = make_center(tmp_path)
    note = center.notify(kind="alert", title="تنبيه", body="x", audience_role="hr")

    assert store.mark_read(note.id, "user:a", role="hr") is True
    assert store.unread_count(role="hr", actor="user:a") == 0
    assert store.unread_count(role="hr", actor="user:b") == 1  # still unread for the other member
    # an outsider cannot mark it
    assert store.mark_read(note.id, "user:x", role="finance") is False


def test_ref_dedupes_repeated_fires(tmp_path):
    center, store, _ = make_center(tmp_path)
    for _ in range(3):
        center.notify(kind="alert", title="تنبيه", body="x", audience_actor="s1", ref="alert:s1:rule:2026-12-03")
    assert store.unread_count(role="executive", actor="s1") == 1


def test_email_channel_is_stubbed_and_records(tmp_path):
    center, store, email = make_center(tmp_path)
    center.notify(kind="scheduled_report", title="تقريرك جاهز", body="نص", audience_actor="s1",
                  email_to="manager@example.com")
    assert len(email.outbox) == 1
    assert email.outbox[0]["to"] == "manager@example.com"
    assert email.outbox[0]["subject"] == "تقريرك جاهز"


def test_notify_requires_an_audience(tmp_path):
    center, _, _ = make_center(tmp_path)
    try:
        center.notify(kind="alert", title="x", body="y")
    except ValueError:
        return
    raise AssertionError("notify without an audience must fail")


def test_mark_all_read(tmp_path):
    center, store, _ = make_center(tmp_path)
    center.notify(kind="alert", title="1", body="a", audience_role="hr")
    center.notify(kind="alert", title="2", body="b", audience_role="hr")
    assert store.mark_all_read(role="hr", actor="user:a") == 2
    assert store.unread_count(role="hr", actor="user:a") == 0
