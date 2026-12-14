import datetime as dt
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import db, web


class StartupTests(unittest.TestCase):
    def test_startup_creates_tables_and_preserves_data_on_restart(self):
        engine = create_engine('sqlite://', connect_args={'check_same_thread': False},
                               poolclass=StaticPool)
        try:
            with patch.object(db, 'engine', engine):
                with TestClient(web.app) as client:
                    self.assertEqual(client.get('/healthz').status_code, 200)
                    self.assertTrue({'jobs', 'companies'} <= set(inspect(engine).get_table_names()))
                    with Session(engine) as session:
                        session.add(db.Job(id='startup-check', source='test', title='Engineer',
                                           url='https://example.com/job', posted_at=dt.datetime(2026, 10, 20)))
                        session.commit()
                with TestClient(web.app):
                    with Session(engine) as session:
                        self.assertEqual(session.scalar(select(db.Job.title)), 'Engineer')
        finally:
            engine.dispose()


if __name__ == '__main__':
    unittest.main()
