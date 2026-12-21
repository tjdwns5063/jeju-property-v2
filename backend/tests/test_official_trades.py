"""Exercise the comparison SQL with synthetic rows on PostgreSQL."""
import os
import unittest

import psycopg
from psycopg.rows import dict_row

from app.api.v2_official import official_trades


@unittest.skipUnless(os.getenv("V2_AREA_TEST_DSN"), "requires PostgreSQL test DSN")
class OfficialTradesTest(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ["V2_AREA_TEST_DSN"], row_factory=dict_row)
        self.addCleanup(self.db.close)
        self.db.execute("""
            CREATE TEMP TABLE official_complex (
                official_id text, address text, name text, aliases text[]);
            CREATE TEMP TABLE complex_mapping (
                complex_id int, provider text, identifier_type text, scope_key text,
                identifier_value text, match_status text, valid_to date);
            CREATE TEMP TABLE transaction_eligible_sale (
                apt_seq text, umd_nm text, apt_name text, region_code text DEFAULT '50110',
                jibun text DEFAULT '166-1', land_cd text DEFAULT '1', contract_date date,
                exclu_use_ar numeric DEFAULT 84, deal_amount_krw bigint DEFAULT 100,
                source_item jsonb);
            INSERT INTO transaction_eligible_sale (apt_seq, umd_nm, apt_name) VALUES
                ('A', '애월읍 하귀1리', '주공'), ('B', '한림읍 하귀1리', '주공'),
                ('C', '한경면 가상리', '주공'), ('D', '외도일동', '주공');
            INSERT INTO official_complex VALUES
                ('501102', '제주시 한림읍 하귀1리 166-1', '주공2차', ARRAY['주공']);
        """)

    def execute(self, sql, params):
        return self.db.execute(sql.replace("v2.", "pg_temp."), params)

    def keys(self, locality="애월읍  하귀1리"):
        item = dict(official_id="501101", address=f"제주시 {locality} 166-1 ",
                    name="주공1차", aliases=["주공"])
        return {row["apt_seq"] for row in official_trades(self, item)}

    def test_locality_and_shared_alias(self):
        self.assertEqual(self.keys(), {"A"})
        self.assertEqual(self.keys("한경면 가상리"), {"C"})
        self.assertEqual(self.keys("외도일동"), {"D"})
        self.db.execute("UPDATE official_complex SET address='제주시 애월읍   하귀1리 166-1 '")
        self.assertEqual(self.keys(), set())
        self.db.execute("UPDATE transaction_eligible_sale SET apt_name='주공1차' WHERE apt_seq='A'")
        self.assertEqual(self.keys(), {"A"})

    def test_confirmed_key_reserved_and_preferred(self):
        self.db.execute("""
            INSERT INTO complex_mapping VALUES
                (1, 'MOLIT', 'APT_SEQ', '50110', 'A', 'CONFIRMED', NULL)
        """)
        self.assertEqual(self.keys(), set())
        self.db.execute("""
            INSERT INTO complex_mapping VALUES
                (1, 'REB', 'REB_COMPLEX_ID', 'NATIONAL_REB', '501101', 'CONFIRMED', NULL)
        """)
        self.assertEqual(self.keys("외도일동"), {"A"})
