"""Offline end-to-end Flask test client cases. Never use an existing database."""

from datetime import date, timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sandbox = tempfile.TemporaryDirectory(prefix='freshtrack-tests-')
environment = patch.dict(os.environ, {
    'FRESHTRACK_INSTANCE_DIR': sandbox.name,
    'FRESHTRACK_DATABASE_URL': 'sqlite:///:memory:',
    'FRESHTRACK_MAIL_ENABLED': 'false',
    'FRESHTRACK_MAIL_SERVER': 'mail.example.test',
    'FRESHTRACK_MAIL_DEFAULT_SENDER': 'sender@example.test',
    'FRESHTRACK_MAIL_PORT': '587',
    'FRESHTRACK_MAIL_USERNAME': '',
    'FRESHTRACK_MAIL_PASSWORD': '',
    'FRESHTRACK_SECRET_KEY': secrets.token_urlsafe(48),
})
environment.start()

import app as ft
from export_schema import mysql_schema
import run
from sample_data import seed

environment.stop()
unittest.addModuleCleanup(sandbox.cleanup)
ROOT = Path(__file__).resolve().parents[1]
TOKEN = re.compile(r'name="csrf_token" value="([^"]+)"')


def product(name='Carrots', days=4, group=None):
    return dict(name=name, expiry_date=str(date.today() + timedelta(days=days)),
                category='Vegetables', location='Fridge', group_id=str(group) if group else '',
                price='2.50', quantity='2', unit='pcs')


class FreshTrackTests(unittest.TestCase):
    def setUp(self):
        self.app = ft.app
        self.app.config.update(TESTING=True, MAIL_ENABLED=False, MAIL_SUPPRESS_SEND=True)
        self.password = secrets.token_urlsafe(18)
        self.client = self.app.test_client()
        self.mail = self.enterContext(patch.object(ft.mail, 'send'))
        with self.app.app_context():
            self.assertEqual(str(ft.db.engine.url), 'sqlite:///:memory:')
            self.assertEqual(Path(self.app.instance_path), Path(sandbox.name).resolve())
            ft.db.drop_all()
            ft.db.create_all()
            seed(self.password)

    def login(self, user='demo_owner', client=None):
        client = client or self.client
        page = client.get('/login')
        token = TOKEN.search(page.text)[1]
        result = client.post('/login', data=dict(identifier=user, password=self.password,
                                                 csrf_token=token))
        self.assertEqual(result.status_code, 302)
        self.assertTrue(result.location.endswith('/dashboard'))
        return token

    def post(self, path, token, data=None, client=None, follow=False):
        client = client or self.client
        return client.post(path, data=dict(data or {}, csrf_token=token), follow_redirects=follow)

    def test_shared_startup_and_scheduler(self):
        self.assertIs(run.main, ft.main)
        def probe(**kwargs):
            self.assertEqual(kwargs['host'], '127.0.0.1')
            self.assertFalse(kwargs['debug'] or kwargs['use_reloader'])
            self.assertTrue(ft.scheduler.running)
            self.assertEqual(ft.scheduler.get_jobs()[0].trigger.interval, timedelta(hours=12))
            self.assertEqual(self.client.get('/').status_code, 200)
        with patch.object(self.app, 'run', side_effect=probe):
            run.main()
        self.assertFalse(ft.scheduler.running)
        self.mail.assert_not_called()

    def test_seed_refuses_existing_records_and_external_database(self):
        with self.app.app_context():
            before = [(p.id, p.name) for p in ft.Product.query.all()]
            with self.assertRaisesRegex(ValueError, 'already contains'):
                seed(self.password)
            self.assertEqual(before, [(p.id, p.name) for p in ft.Product.query.all()])
            with patch.dict(self.app.config, SQLALCHEMY_DATABASE_URI='sqlite:///other.db'):
                with self.assertRaisesRegex(ValueError, 'default local'):
                    seed(self.password)
            self.assertEqual(ft.User.query.count(), 2)
            self.assertEqual(ft.GroupMember.query.count(), 2)

    def test_registration_login_csrf_and_logout(self):
        token = TOKEN.search(self.client.get('/register').text)[1]
        fields = dict(username='new_user', email='new@example.test', first_name='Local',
                      last_name='Tester', password=self.password, confirm_password=self.password)
        self.assertEqual(self.client.post('/register', data=fields).status_code, 400)
        result = self.post('/register', token, fields)
        self.assertTrue(result.location.endswith('/login'))
        token = self.login('new_user')
        self.assertEqual(self.client.get('/dashboard').status_code, 200)
        self.assertEqual(self.post('/logout', token).status_code, 302)
        self.assertEqual(self.client.get('/dashboard').status_code, 302)

    def test_render_pages_and_local_assets(self):
        self.login()
        for path in ('/', '/dashboard', '/products', '/products/add', '/products/edit/1',
                     '/products/1', '/groups', '/groups/1', '/groups/create', '/notifications',
                     '/profile', '/recipes'):
            with self.subTest(page=path):
                page = self.client.get(path)
                self.assertEqual(page.status_code, 200)
                self.assertNotRegex(page.text, r'(src|href)="https?://')
                self.assertNotRegex(page.text, r'\bAI\b|thousands|https?://[^/]+/api/\?name=')
                for url in re.findall(r'(?:src|href)="(/static/[^"]+)"', page.text):
                    self.assertTrue((ROOT / url[1:]).is_file(), url)
                for form in re.findall(r'<form\b[^>]*method="POST".*?</form>', page.text, re.S):
                    self.assertRegex(form, TOKEN)

    def test_inventory_crud_filters_and_validation(self):
        token = self.login()
        self.assertEqual(self.post('/products/add', token, product(days=8)).status_code, 302)
        with self.app.app_context():
            row = ft.Product.query.filter_by(name='Carrots').one()
            pid = row.id
            self.assertIsNone(row.group_id)
            self.assertEqual(ft.Notification.query.filter_by(product_id=pid).count(), 0)
        text = self.client.get('/products?search=carrots&location=Fridge').text
        self.assertIn('Carrots', text)
        self.assertNotIn('Spinach', text)
        self.assertEqual(self.post(f'/products/edit/{pid}', token, dict(product(), quantity='bad')).status_code, 400)
        self.assertEqual(self.post(f'/products/edit/{pid}', token,
                                   product('Parsley', 0, 1)).status_code, 302)
        with self.app.app_context():
            self.assertEqual(ft.Notification.query.filter_by(product_id=pid).count(), 2)
        self.assertEqual(self.post(f'/products/delete/{pid}', token).status_code, 302)
        with self.app.app_context():
            self.assertIsNone(ft.db.session.get(ft.Product, pid))
            self.assertEqual(ft.Notification.query.filter_by(product_id=pid).count(), 0)

    def test_group_lifecycle_and_assignment(self):
        owner = self.login()
        second = self.app.test_client()
        member = self.login('demo_member', second)
        self.post('/groups/create', owner, {'name': 'Second kitchen'})
        with self.app.app_context():
            group = ft.GroupTable.query.filter_by(name='Second kitchen').one()
            gid, code = group.id, group.invite_code
        self.assertEqual(self.post('/products/add', member, product(group=gid), second).status_code, 400)
        self.assertEqual(self.post('/products/edit/4', member, product(group=gid), second).status_code, 400)
        with self.app.app_context():
            self.assertEqual(ft.Product.query.count(), 5)
            self.assertEqual(ft.db.session.get(ft.Product, 4).name, 'Apples')
        for _ in range(2):
            self.post('/groups/join', member, {'invite_code': code}, second)
        with self.app.app_context():
            self.assertEqual(ft.GroupMember.query.filter_by(group_id=gid).count(), 2)
        self.post('/products/add', member, product(group=gid), second)
        self.assertIn('Carrots', self.client.get(f'/groups/{gid}').text)
        self.post(f'/groups/{gid}/leave', member, client=second)
        with self.app.app_context():
            self.assertIsNone(ft.Product.query.filter_by(name='Carrots').one().group_id)
        self.post(f'/groups/{gid}/delete', owner)
        self.assertNotIn('Second kitchen', self.client.get('/groups').text)

    def test_shared_counts_and_member_links(self):
        token = self.login('demo_member')
        text = self.client.get('/groups/1').text
        for count, caption in [(4, 'Total'), (1, 'Expired'), (2, 'Expiring'), (1, 'Over 7 days')]:
            self.assertRegex(text, rf'>{count}</div><div[^>]*>{caption}</div>')
        self.assertNotIn('Rice', text)
        alerts = self.client.get('/notifications').text
        self.assertIn('href="/groups/1"', alerts)
        self.assertIn('href="/products/5"', alerts)
        self.assertNotIn('href="/products/1"', alerts)
        self.post('/groups/1/leave', token)
        self.assertNotIn('Spinach', self.client.get('/notifications').text)

    def test_local_recipes_and_history(self):
        token = self.login()
        result = self.client.post('/recipes/generate', json={'ingredients': [' Spinach ', 'spinach']},
                                  headers={'X-CSRFToken': token})
        self.assertEqual(result.status_code, 200)
        recipes = result.json['recipes']
        self.assertEqual(len(recipes), 2)
        self.assertNotEqual(recipes[0]['name'], recipes[1]['name'])
        for recipe in recipes:
            self.assertEqual(recipe['ingredients'].count('Spinach'), 1)
            self.assertTrue(recipe['steps'])
        with self.app.app_context():
            record = ft.RecipeHistory.query.one()
            self.assertEqual(json.loads(record.recipe_response), result.json)
        self.assertIn('Spinach', self.client.get('/recipes').text)
        self.assertEqual(self.client.post('/recipes/generate', json={'ingredients': []},
                                          headers={'X-CSRFToken': token}).status_code, 400)

    def test_photo_saved_privately(self):
        token = self.login()
        photo = BytesIO()
        Image.new('RGB', (6, 8), 'green').save(photo, 'PNG')
        photo.seek(0)
        self.post('/products/add', token, dict(product(), image=(photo, 'demo.png')))
        with self.app.app_context():
            name = ft.Product.query.filter_by(name='Carrots').one().image
            self.assertTrue(name.endswith('.jpg'))
        with self.client.get('/photos/' + name) as response:
            self.assertEqual(response.mimetype, 'image/jpeg')
        guest = self.app.test_client()
        self.assertEqual(guest.get('/photos/' + name).status_code, 302)

    def test_alert_boundaries_read_state_and_email_deduplication(self):
        token = self.login()
        self.app.config.update(MAIL_ENABLED=True, MAIL_SUPPRESS_SEND=False)
        with self.app.app_context():
            ft.User.query.filter_by(username='demo_owner').one().email_notifications = True
            ft.db.session.commit()
        for days in (-1, 0, 3, 4, 7, 8):
            self.post('/products/add', token, product(f'Boundary {days}', days, 1))
        self.assertEqual(self.mail.call_count, 5)
        ft.check_expiries()
        self.assertEqual(self.mail.call_count, 6)
        digest = self.mail.call_args.args[0].html
        self.assertEqual(digest.count('Spinach'), 1)
        self.assertEqual(digest.count('Tomatoes'), 1)
        self.assertEqual(self.client.get('/notifications/unread_count').json['count'], 8)
        self.post('/notifications/read', token)
        ft.check_expiries()
        self.assertEqual(self.client.get('/notifications/unread_count').json['count'], 0)
        self.assertEqual(self.mail.call_count, 6)
        with self.app.app_context():
            self.assertEqual(ft.EmailLog.query.filter_by(status='sent').count(), 6)
            self.assertEqual(ft.Notification.query.count(), 16)

    def test_test_message_outcomes_and_profile_consent(self):
        token = self.login()
        response = self.post('/test-email', token, follow=True)
        self.assertIn('Mail is disabled', response.text)
        self.app.config.update(MAIL_ENABLED=True, MAIL_SUPPRESS_SEND=False)
        response = self.post('/test-email', token, follow=True)
        self.assertIn('Mail is disabled', response.text)
        self.mail.assert_not_called()
        settings = dict(first_name='Demo', last_name='Owner', email='demo_owner@example.test',
                        email_notifications='on')
        self.post('/profile', token, settings)
        self.mail.side_effect = OSError('simulated outage')
        result = self.post('/test-email', token, follow=True)
        self.assertIn('Mail delivery failed', result.text)
        self.assertNotIn('simulated outage', result.text)
        self.mail.side_effect = None
        self.assertIn('accepted by the mail server', self.post('/test-email', token, follow=True).text)
        with self.app.app_context():
            self.assertEqual([x.status for x in ft.EmailLog.query.order_by(ft.EmailLog.id)],
                             ['failed', 'sent'])

    def test_failed_alert_is_retried_but_success_is_not(self):
        self.app.config.update(MAIL_ENABLED=True, MAIL_SUPPRESS_SEND=False)
        with self.app.app_context():
            ft.User.query.first().email_notifications = True
            ft.db.session.commit()
        self.mail.side_effect = OSError('simulated outage')
        ft.check_expiries()
        self.mail.side_effect = None
        ft.check_expiries()
        ft.check_expiries()
        self.assertEqual(self.mail.call_count, 2)

    def test_mysql_schema_matches_models(self):
        self.assertEqual((ROOT / 'schema.sql').read_text(encoding='utf-8'), mysql_schema())
        self.assertIn('uq_membership', mysql_schema())
        self.assertNotIn('barcode', mysql_schema())

    def test_actual_empty_database_first_run(self):
        with self.app.app_context():
            ft.db.drop_all()
            seed(self.password)
            self.assertEqual(ft.Product.query.count(), 5)
            self.assertEqual(ft.Notification.query.count(), 6)
            self.assertEqual(ft.EmailLog.query.count(), 0)
        self.mail.assert_not_called()

    def test_date_change_replaces_alert_and_removing_share_clears_member_link(self):
        token = self.login()
        self.post('/products/edit/1', token, product('Spinach', -1, 1))
        with self.app.app_context():
            notices = ft.Notification.query.filter_by(product_id=1).all()
            self.assertEqual([n.type for n in notices], ['expired', 'expired'])
        self.post('/products/edit/1', token, product('Spinach', 4))
        with self.app.app_context():
            notice = ft.Notification.query.filter_by(product_id=1).one()
            self.assertEqual((notice.user_id, notice.type), (1, 'expiring_soon'))
        self.post('/products/edit/1', token, product('Spinach', 12))
        with self.app.app_context():
            self.assertEqual(ft.Notification.query.filter_by(product_id=1).count(), 0)
        response = self.client.get('/products?filter=this_month')
        self.assertIn('Spinach', response.text)
        self.assertNotIn('Tomatoes', response.text)

    def test_group_closure_preserves_personal_items_and_removes_shared_alerts(self):
        token = self.login()
        self.post('/groups/1/delete', token)
        with self.app.app_context():
            self.assertEqual(ft.GroupTable.query.count(), 0)
            self.assertEqual(ft.Product.query.filter_by(group_id=None).count(), 5)
            self.assertEqual(ft.Notification.query.count(), 3)
            self.assertTrue(all(n.product.user_id == n.user_id for n in ft.Notification.query))


if __name__ == '__main__':
    unittest.main()
