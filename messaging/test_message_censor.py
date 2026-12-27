from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from messaging.models import Message
from messaging.views import create_group, send_message
from notifications.models import Notification, NotifType
from users.views import spawn_user


class MessageCensorCommandTests(TestCase):
    def setUp(self):
        alice = spawn_user('Alice', 'alice@example.com', 'ySLLe8uy').member
        bob = spawn_user('Bob', 'bob@example.com', 'X3u9C4bp').member
        carol = spawn_user('Carol', 'carol@example.com', '5rX6zrQm').member
        self.alice = alice
        self.bob = bob
        self.carol = carol

        self.thread = create_group(alice, bob, carol, name='Secret chat')
        self.secret_message = send_message(
            alice, self.thread, 'The wifi password is hunter2')
        self.other_message = send_message(
            alice, self.thread, 'Hello everyone')
        self.reply_message = send_message(bob, self.thread, 'Hi Alice')

    def run_censor(self, username, sensitive):
        out = StringIO()
        with patch('builtins.input', return_value=username), \
                patch('messaging.management.commands.message_censor.getpass',
                      side_effect=[sensitive, sensitive]):
            call_command('message_censor', stdout=out)
        return out.getvalue()

    def test_censor_also_removes_notifications_with_sensitive_information(self):
        # Both other participants received a notification quoting the secret.
        self.assertEqual(
            Notification.objects.filter(content__contains='hunter2').count(), 2)
        # A notification of another type that repeats the secret should also go.
        Notification.objects.create(
            member=self.alice, notif_type=NotifType.OTHER, url='/notifications/',
            content='A report quoted the password hunter2',
            time=timezone.now())

        self.run_censor('Alice', 'hunter2')

        self.secret_message.refresh_from_db()
        self.assertEqual(self.secret_message.content,
                         '(This message has been censored.)')
        self.assertFalse(
            Notification.objects.filter(content__contains='hunter2').exists())

        # Unrelated messages and notifications are left alone.
        self.other_message.refresh_from_db()
        self.reply_message.refresh_from_db()
        self.assertEqual(self.other_message.content, 'Hello everyone')
        self.assertEqual(self.reply_message.content, 'Hi Alice')
        self.assertEqual(
            Notification.objects.filter(content__contains='Hello everyone').count(), 2)
        self.assertEqual(
            Notification.objects.filter(content__contains='Hi Alice').count(), 2)

    def test_censor_leaves_everything_untouched_when_no_match(self):
        messages_before = list(Message.objects.order_by('pk').values_list('pk', 'content'))
        notifications_before = list(
            Notification.objects.order_by('pk').values_list('pk', 'content'))

        self.run_censor('Alice', 'not-present-anywhere')

        self.assertEqual(
            list(Message.objects.order_by('pk').values_list('pk', 'content')),
            messages_before)
        self.assertEqual(
            list(Notification.objects.order_by('pk').values_list('pk', 'content')),
            notifications_before)
