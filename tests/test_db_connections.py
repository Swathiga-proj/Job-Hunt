import unittest
from unittest.mock import patch
from sqlalchemy.exc import OperationalError
from app import db


class DatabaseConnectionTests(unittest.TestCase):
    def test_supabase_defaults_to_ssl(self):
        options = db._engine_options('postgresql://user:password@aws-0-region.pooler.supabase.com/postgres')
        self.assertEqual(options['connect_args']['sslmode'], 'require')
        self.assertEqual(options['connect_args']['connect_timeout'], 10)
        self.assertEqual(options['pool_recycle'], 300)

    def test_preserves_explicit_certificate_verification(self):
        options = db._engine_options('postgresql://user@db.example.supabase.co/postgres?sslmode=verify-full')
        self.assertNotIn('sslmode', options['connect_args'])

    def test_sqlite_has_no_postgres_options(self):
        self.assertEqual(db._engine_options('sqlite://'), {'pool_pre_ping': True})

    @patch.object(db.time, 'sleep')
    @patch.object(db.engine, 'dispose')
    @patch.object(db.Base.metadata, 'create_all')
    def test_startup_reconnects_after_disconnect(self, create, dispose, sleep):
        create.side_effect = [OperationalError(None, None, Exception('server closed the connection unexpectedly')), None]
        db.init_db()
        self.assertEqual(create.call_count, 2)
        dispose.assert_called_once()
        sleep.assert_called_once_with(2)

    @patch.object(db.time, 'sleep')
    @patch.object(db.Base.metadata, 'create_all')
    def test_authentication_errors_not_retried(self, create, sleep):
        create.side_effect = OperationalError(None, None, Exception('password authentication failed'))
        with self.assertRaises(OperationalError):
            db.init_db()
        sleep.assert_not_called()

    @patch.object(db.time, 'sleep')
    @patch.object(db.engine, 'dispose')
    @patch.object(db.Base.metadata, 'create_all')
    def test_persistent_disconnect_is_bounded(self, create, dispose, sleep):
        create.side_effect = OperationalError(None, None, Exception('server closed the connection unexpectedly'))
        with self.assertRaises(OperationalError):
            db.init_db()
        self.assertEqual(create.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
