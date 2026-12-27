from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from users.views import spawn_user
from .models import Rpg


def get_member(*usernames):
    members = []
    for x in usernames:
        members.append(User.objects.get(username=x).member)
    return tuple(members)


class Rpgs(TestCase):
    users = {}
    rpg = None

    def setUp(self):
        alice = spawn_user('alice', 'alice@tagarople.com', 'zstOBwZ9Oe').member
        spawn_user('bob', 'bob@tagarople.com', 'fkL7HbcP8i')
        spawn_user('eve', 'eve@tagarople.com', 'XZVrUFm3oy')
        ash = spawn_user('ash', 'ash@sent.com', 'CSXgzrned3').member

        rpg = Rpg(title='test case RPG', players_wanted=2,
                  timeslot="Thursday", creator_id=ash.id)
        rpg.save()
        rpg.game_masters.add(ash)
        rpg.members.add(alice)

    def test_contains_player(self):
        alice, bob, eve, ash = get_member('alice', 'bob', 'eve', 'ash')
        rpg = Rpg.objects.get()
        self.assertTrue(alice in rpg.members.all())
        self.assertFalse(bob in rpg.members.all())
        self.assertFalse(eve in rpg.members.all())
        self.assertFalse(ash in rpg.members.all())


class PublishChildren(TransactionTestCase):
    def setUp(self):
        self.owner = spawn_user('owner', 'owner@example.org', None)
        self.other = spawn_user('other', 'other@example.org', None)
        self.parent = Rpg.objects.create(
            creator=self.owner.member, title='Parent', players_wanted=2)
        self.url = reverse('rpgs:publish_children', args=[self.parent.pk])
        self.client.force_login(self.owner)

    def draft(self, title, creator, parent):
        return Rpg.objects.create(
            title=title, creator=creator.member, players_wanted=2,
            parent=parent, published=False)

    @patch('rpgs.views.notify_discord')
    @patch('rpgs.views.notify_everybody')
    def test_publish_only_manageable_direct_drafts_once(self, site, discord):
        first = self.draft('First', self.owner, self.parent)
        second = self.draft('Second', self.other, self.parent)
        second.game_masters.add(self.owner.member)
        private = self.draft('Private', self.other, self.parent)
        private.members.add(self.owner.member)
        nested = self.draft('Nested', self.owner, first)
        detail = self.parent.get_absolute_url()
        self.assertContains(self.client.get(detail), self.url)
        for _ in range(2):
            self.assertRedirects(self.client.post(self.url), detail)
        self.assertNotContains(self.client.get(detail), self.url)
        self.assertCountEqual(
            Rpg.objects.filter(published=False), [private, nested])
        self.assertCountEqual(
            [call.kwargs['merge_key'] for call in site.call_args_list],
            [first.pk, second.pk])
        self.assertEqual(discord.call_count, 2)

    def test_requires_post_and_parent_management(self):
        child = self.draft('Child', self.other, self.parent)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.force_login(self.other)
        self.assertNotContains(
            self.client.get(self.parent.get_absolute_url()), self.url)
        self.assertEqual(self.client.post(self.url).status_code, 403)
        child.refresh_from_db()
        self.assertFalse(child.published)

    def test_change_permission_does_not_grant_draft_access(self):
        self.owner.user_permissions.add(
            Permission.objects.get(codename='change_rpg'))
        child = self.draft('Hidden', self.other, self.parent)
        self.assertNotContains(
            self.client.get(self.parent.get_absolute_url()), self.url)
        self.assertRedirects(
            self.client.post(self.url), self.parent.get_absolute_url())
        child.refresh_from_db()
        self.assertFalse(child.published)

    @patch('rpgs.views.notify_discord')
    @patch('rpgs.views.notify_everybody')
    def test_single_publish_then_bulk(self, site, discord):
        child = self.draft('Child', self.owner, self.parent)
        self.assertRedirects(
            self.client.post(reverse('rpgs:publish', args=[child.pk])),
            child.get_absolute_url())
        self.assertRedirects(
            self.client.post(self.url), self.parent.get_absolute_url())
        self.assertEqual(site.call_count, 1)
        self.assertEqual(discord.call_count, 1)

    @patch('rpgs.views.notify_discord')
    @patch('rpgs.views.notify_everybody')
    def test_webhook_failure_after_commit_does_not_repeat(self, site, discord):
        child = self.draft('Child', self.owner, self.parent)

        def fail_webhook(message, creator):
            self.assertTrue(connection.get_autocommit())
            raise ConnectionError('Webhook unavailable')

        discord.side_effect = fail_webhook
        with self.assertRaises(ConnectionError):
            self.client.post(self.url)
        self.assertTrue(connection.get_autocommit())
        child.refresh_from_db()
        self.assertTrue(child.published)
        self.assertRedirects(
            self.client.post(self.url), self.parent.get_absolute_url())
        site.assert_called_once()
        discord.assert_called_once()
