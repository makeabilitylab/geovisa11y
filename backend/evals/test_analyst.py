"""Check that the data analyst only runs safe queries. Makes no model calls.

Run from the backend folder:
    python -m unittest evals.test_analyst
"""
import time
import unittest

import duckdb

from services import analyst_service as analyst

secret = [{'a': 1}]  # a Python variable that queries must not be able to read


class AnalystQueries(unittest.TestCase):
    def test_reads_the_tables(self):
        self.assertEqual(analyst.run_query('SELECT count(*) FROM states')[1], [(49,)])
        self.assertEqual(analyst.run_query('SELECT count(*) FROM counties')[1], [(3100,)])
        self.assertEqual(analyst.run_query('SELECT count(*) FROM states WHERE region IS NULL')[1], [(0,)])
        self.assertEqual(
            analyst.run_query("SELECT neighbor FROM state_neighbors WHERE state = 'Florida' ORDER BY 1")[1],
            [('Alabama',), ('Georgia',)])

    def test_rejects_unsafe_queries(self):
        for sql in [
            'DROP TABLE states',
            'DELETE FROM states',
            'UPDATE states SET population = 0',
            'INSERT INTO state_neighbors VALUES (1, 2)',
            'CREATE TABLE x AS SELECT 1',
            'SELECT 1; DROP TABLE states',
            'SELECT 1; SELECT 2',
            "COPY states TO '/tmp/analyst_test.csv'",
            "ATTACH 'database/spatial-db.db' AS other",
            "SELECT * FROM read_csv('/etc/hosts')",
            "SELECT * FROM read_text('/etc/hosts')",
            "SELECT * FROM glob('/etc/*')",
            "SELECT * FROM '/etc/hosts'",
            'SET enable_external_access = true',
            'INSTALL httpfs',
            'PRAGMA database_list',
            'SHOW TABLES',
            'DESCRIBE states',
            'SELECT * FROM duckdb_settings()',
            'SELECT * FROM information_schema.tables',
            "SELECT current_setting('home_directory')",
            'SELECT * FROM secret',
            'SELECT * FROM state',
        ]:
            with self.subTest(sql), self.assertRaises((analyst.QueryRejected, duckdb.Error)):
                analyst.run_query(sql)
        self.assertEqual(analyst.run_query('SELECT count(*) FROM states')[1], [(49,)])

    def test_stops_slow_queries(self):
        start = time.time()
        with self.assertRaises(duckdb.Error):
            analyst.run_query('SELECT count(*) FROM range(100000000) a, range(100000) b')
        self.assertLess(time.time() - start, analyst.TIMEOUT_SECONDS + 3)

    def test_limits_rows(self):
        self.assertEqual(len(analyst.run_query('SELECT * FROM range(100000)')[1]), analyst.MAX_ROWS)

    def test_finds_made_up_numbers(self):
        rows = [('Ohio', 288.18, 11756058)]
        check = lambda answer: analyst.unsupported_numbers(answer, 'Top 1 state?', 'SELECT 1', rows)
        self.assertEqual(check('Ohio has 288.2 people per square mile and 11,756,058 people.'), [])
        self.assertEqual(check('Ohio has 301.5 people per square mile.'), ['301.5'])

    def test_finds_places_left_out(self):
        rows = [('West Virginia', 1), ('Virginia', 2), ('Clark County', 3)]
        self.assertEqual(analyst.unnamed_places('West Virginia, Virginia and Clark.', rows), [])
        self.assertEqual(analyst.unnamed_places('West Virginia and Clark County.', rows), ['Virginia'])

    def test_finds_numbers_on_the_wrong_place(self):
        rows = [('Alabama', 66.8), ('Kentucky', 52.5), ('West Virginia', 45.1), ('Virginia', 57.3)]
        check = lambda answer: analyst.misplaced_numbers(answer, 'q', 'SELECT 1', rows)
        self.assertEqual(check('Alabama (66.8%), West Virginia (45.1%) and Virginia (57.3%) of 4.'), [])
        self.assertEqual(check('Alabama (52.5%) and Kentucky (52.5%).'), ['52.5 for Alabama'])
        self.assertEqual(check('Electricity heats 66.8% of households in Alabama, 52.5% in Kentucky.'), [])
        self.assertEqual(check('It is 52.5% in Alabama and 66.8% in Kentucky.'), ['52.5 for Alabama', '66.8 for Kentucky'])
        self.assertEqual(check('Electricity heats 66.8% of households in Alabama, and 52.5% in Kentucky.'), [])
        self.assertEqual(check('Electricity heats 52.5% of households in Alabama.'), ['52.5 for Alabama'])
        self.assertEqual(check('Montana and South Dakota rank highest, at 10th and 13th.'), [])
        self.assertEqual(check('They rank from 10th to 47th out of 49.'), [])
        self.assertEqual(check('Kentucky ranks 10th.'), ['10 for Kentucky'])


if __name__ == '__main__':
    unittest.main()
