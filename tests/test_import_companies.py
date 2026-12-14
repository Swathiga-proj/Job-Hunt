import io
import unittest
from unittest.mock import patch
from openpyxl import Workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import db, import_companies


class CompanyImportTests(unittest.TestCase):
    def test_plural_header_imports_name_only_rows_and_repairs_url_name(self):
        engine = create_engine('sqlite://')
        db.Base.metadata.create_all(engine)
        factory = sessionmaker(engine)
        with factory() as s:
            s.add(db.Company(name='supabase.com', careers_url='https://supabase.com/careers#positions'))
            s.commit()
        wb = Workbook()
        wb.active.append(['Companies', None, 'Careers'])
        wb.active.append(['Supabase', 'Database', 'https://supabase.com/careers#positions'])
        wb.active.append(['singlestore', None, None])
        wb.active.append(['netomi', None, None])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        with patch.object(import_companies, 'Session', factory), patch.object(import_companies, 'init_db'):
            result = import_companies.import_xlsx(buf)
            self.assertEqual((result['added'], result['updated']), (2, 1))
            self.assertEqual(result['to_discover'], ['singlestore', 'netomi'])
            buf.seek(0)
            result = import_companies.import_xlsx(buf)
            self.assertEqual((result['added'], result['updated']), (0, 3))
        with factory() as s:
            self.assertEqual({c.name for c in s.query(db.Company)}, {'Supabase', 'singlestore', 'netomi'})
        engine.dispose()
