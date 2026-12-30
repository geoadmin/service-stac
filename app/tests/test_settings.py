import os
import runpy
from unittest.mock import patch

from django.db import OperationalError
from django.db import connection
from django.test import TestCase


def load_database_options(**environ):
    '''Evaluate the production settings with the given environment, leaving the active ones as is'''
    with patch.dict(os.environ, environ):
        if 'DB_STATEMENT_TIMEOUT_MS' not in environ:
            os.environ.pop('DB_STATEMENT_TIMEOUT_MS', None)
        settings = runpy.run_module('config.settings_prod')
    return settings['DATABASES']['default']['OPTIONS']


class DatabaseStatementTimeoutTests(TestCase):

    def connect(self, options):
        new_connection = connection.copy()
        new_connection.settings_dict['OPTIONS'] = options
        self.addCleanup(new_connection.close)
        return new_connection

    def test_unset_does_not_send_any_option(self):
        self.assertNotIn('options', load_database_options())

    def test_zero_is_sent(self):
        options = load_database_options(DB_STATEMENT_TIMEOUT_MS='0')
        self.assertEqual(options['options'], '-c statement_timeout=0')

    def test_timeout_is_applied_to_connection(self):
        options = load_database_options(DB_STATEMENT_TIMEOUT_MS='15000')
        with self.connect(options).cursor() as cursor:
            cursor.execute('SHOW statement_timeout')
            self.assertEqual(cursor.fetchone()[0], '15s')

    def test_slow_statement_is_cancelled(self):
        options = load_database_options(DB_STATEMENT_TIMEOUT_MS='100')
        with self.connect(options).cursor() as cursor:
            with self.assertRaisesMessage(OperationalError, 'statement timeout'):
                cursor.execute('SELECT pg_sleep(5)')
