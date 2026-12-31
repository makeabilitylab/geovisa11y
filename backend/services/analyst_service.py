"""Answer questions the built-in operations don't cover, by querying the map's data.

The model writes one SELECT, the query runs on a locked in-memory copy of the data, and the model
words the answer from the returned rows. Numbers that are not in the rows are not allowed through.
"""
import json
import logging
import re
import threading
from collections import Counter

import duckdb

from services import data_service as data
from services.openai_client import chat_completion

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 5
MAX_ROWS = 5000
MAX_ROWS_IN_PROMPT = 60
MAX_NAMED_PLACES = 30

# Census Bureau regions: https://www2.census.gov/geo/pdfs/maps-data/maps/reference/us_regdiv.pdf
REGIONS = {
    'Northeast': ['Connecticut', 'Maine', 'Massachusetts', 'New Hampshire', 'New Jersey', 'New York', 'Pennsylvania',
                  'Rhode Island', 'Vermont'],
    'Midwest': ['Illinois', 'Indiana', 'Iowa', 'Kansas', 'Michigan', 'Minnesota', 'Missouri', 'Nebraska',
                'North Dakota', 'Ohio', 'South Dakota', 'Wisconsin'],
    'South': ['Alabama', 'Arkansas', 'Delaware', 'District of Columbia', 'Florida', 'Georgia', 'Kentucky', 'Louisiana',
              'Maryland', 'Mississippi', 'North Carolina', 'Oklahoma', 'South Carolina', 'Tennessee', 'Texas',
              'Virginia', 'West Virginia'],
    'West': ['Arizona', 'California', 'Colorado', 'Idaho', 'Montana', 'Nevada', 'New Mexico', 'Oregon', 'Utah',
             'Washington', 'Wyoming'],
}

VALUE_COLUMNS = """
    ppl_densit AS population_density, pct_tot_co AS underserved_percent, pct_no_bb_ AS no_broadband_percent,
    occ_housin AS households, gas AS gas_households, electricit AS electricity_households, oil AS oil_households,
    pct_gas AS gas_percent, pct_electr AS electricity_percent, pct_oil AS oil_percent, main_fuel"""

SCHEMA = """Tables (DuckDB):

states: one row for each of the 48 connected states and the District of Columbia. No Alaska or Hawaii.
  state, region (Census Bureau: 'Northeast', 'Midwest', 'South', 'West')
counties: one row per county. None for Connecticut.
  county (with its type, such as 'Clark County', 'Orleans Parish', 'Baltimore City'), state, region, is_rural (boolean)
state_neighbors: one row per pair, in both directions.
  state, neighbor

Both states and counties also have:
  population
  population_density: people per square mile
  underserved_percent: people in a group covered by the Digital Equity Act, 0 to 100
  no_broadband_percent: people lacking broadband or a computer, 0 to 100. Low broadband access means a HIGH value here, and good access means a low value.
  households
  gas_households, electricity_households, oil_households: households heating with that fuel
  gas_percent, electricity_percent, oil_percent: share of households, 0 to 100
  main_fuel: the most common heating fuel: 'gas', 'electricity', 'oil', or 'coal' (counties only)"""

QUERY_PROMPT = SCHEMA + """

Write one DuckDB SELECT that answers the question.
- State names are written in full, such as 'New York'.
- "The average density of a state", or a state's average for any metric, is that state's own row in states, not the average of its counties.
- For the average of several states or counties, use AVG unless the question asks for a total.
- For a median, return the place in the middle with its value.
- For the rank of named places, rank all states first, then filter to those places. Return the rank, the number of places ranked, and the value.
- "Uses" or "mainly uses" a fuel means main_fuel.
- For a region, include every state in it with the values that describe the pattern, not only an average.
- For "high" or "low" without a number, compare with the median of all states using > or <, and return the median too. Don't use percentile functions.
- Return the names and values that support the answer, with readable column names, and round values to 2 decimals. Order the rows by the value asked about.
- If the question mentions all 50 states, use the 49 places in states.
- When counting places in each group, include groups with none.
- If the columns above can't answer the question, set sql to null, and set missing to a short name for it, such as "median income"."""

ANSWER_PROMPT = f"""You word an answer for a screen reader user from the result of a database query.
- Use only the rows. Copy numbers from them, and don't calculate new ones.
- Start with the direct answer, including how many places there are when it is a list.
- When the places fall into groups, give the count of each group from group_counts.
- The data covers the 48 connected states and the District of Columbia. If the question asks about all 50 states, answer it for these places and then mention that Alaska and Hawaii are not included.
- Name every place in lists of up to {MAX_NAMED_PLACES}. For longer lists, give the count and the first few.
- Put each value right after its own place, such as "Ohio (288.18)". Never list values separately with "respectively".
- Say the unit once, before the list or with the first value, and leave it out after that.
- When a value measures something other than what the sentence is about, say what it is, such as "Connecticut mainly uses gas, and 37.9% use oil".
- Give values for up to 10 places. For more than 10, give values only for the first three and just the names of the rest.
- For questions about a region, describe the main pattern, group the states by it, give a few values, and say it uses the Census Bureau's list of states in that region.
- Say "people per square mile" for density and "%" for percentages. underserved_percent is "underserved", and no_broadband_percent is "lacking broadband or computer access".
- Plain sentences. No Markdown, no numbered lists, no column names, and no mention of rows, queries or databases."""

QUERY_FORMAT = {'type': 'json_schema', 'json_schema': {'name': 'query', 'strict': True, 'schema': {
    'type': 'object', 'additionalProperties': False, 'required': ['sql', 'missing'],
    'properties': {'sql': {'type': ['string', 'null']}, 'missing': {'type': ['string', 'null']}},
}}}


class QueryRejected(Exception):
    """The query is not a single SELECT on the analyst's tables."""


def _build_database():
    """Copy the data into memory with readable names, then lock it."""
    states = data.con.execute(f'SELECT state_name AS state, state_tot_ AS population, {VALUE_COLUMNS} FROM state').fetchdf()
    counties = data.con.execute(f"""
        SELECT county_nam AS county, state_name AS state, rural = 'Rural' AS is_rural, county_tot AS population,
               GEOID, {VALUE_COLUMNS}
        FROM county""").fetchdf()
    counties['county'] = [data.county_label(name, geoid) for name, geoid in zip(counties['county'], counties['GEOID'])]
    counties = counties.drop(columns='GEOID')
    regions = {state: region for region, names in REGIONS.items() for state in names}
    for table in (states, counties):
        table.insert(1, 'region', table['state'].map(regions))
    pairs = [(state, neighbor) for state in states['state'] for neighbor in data.get_neighbors(state)]

    db = duckdb.connect(':memory:')
    db.register('states_data', states)
    db.register('counties_data', counties)
    db.execute('CREATE TABLE states AS SELECT * FROM states_data')
    db.execute('CREATE TABLE counties AS SELECT * FROM counties_data')
    db.execute('CREATE TABLE state_neighbors (state VARCHAR, neighbor VARCHAR)')
    db.executemany('INSERT INTO state_neighbors VALUES (?, ?)', pairs)
    db.unregister('states_data')
    db.unregister('counties_data')
    db.execute("SET memory_limit = '512MB'")
    db.execute("SET temp_directory = ''")
    db.execute('SET python_enable_replacements = false')  # otherwise a query could read Python variables
    db.execute('SET enable_external_access = false')
    db.execute('SET lock_configuration = true')
    return db


_db = _build_database()


def run_query(sql):
    """Run one SELECT and return (column names, rows). Raises QueryRejected or duckdb.Error."""
    statements = _db.extract_statements(sql)
    # DuckDB also counts PRAGMA, SHOW and DESCRIBE as SELECT, so check the first word too
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT \
            or not re.match(r'\s*(SELECT|WITH)\b', sql, re.IGNORECASE):
        raise QueryRejected('Only a single SELECT is allowed')
    if re.search(r'\b(duckdb_|pragma_|pg_|information_schema|sqlite_|getvariable|current_setting)', sql, re.IGNORECASE):
        raise QueryRejected('Only the listed tables can be used')

    cursor = _db.cursor()
    timer = threading.Timer(TIMEOUT_SECONDS, cursor.interrupt)
    timer.start()
    try:
        cursor.execute(statements[0].query)
        columns = [column[0] for column in cursor.description]
        return columns, cursor.fetchmany(MAX_ROWS)
    finally:
        timer.cancel()
        cursor.close()


def _write_query(question, failure=None):
    messages = [{'role': 'system', 'content': QUERY_PROMPT}, {'role': 'user', 'content': question}]
    if failure:
        sql, error = failure
        messages += [{'role': 'assistant', 'content': json.dumps({'sql': sql, 'missing': None})},
                     {'role': 'user', 'content': f'That failed: {str(error)[:500]}\nFix the query.'}]
    response = chat_completion(messages=messages, temperature=0, max_completion_tokens=900, response_format=QUERY_FORMAT)
    return json.loads(response.choices[0].message.content)


def _numbers(text):
    return [number.replace(',', '') for number in re.findall(r'\d[\d,]*(?:\.\d+)?', text)]


def _flatten(value):
    return [item for part in value for item in _flatten(part)] if isinstance(value, (list, tuple)) else [value]


def group_counts(columns, rows):
    """How many rows have each value, for text columns with a few repeated values such as main_fuel."""
    counts = {}
    for i, column in enumerate(columns):
        values = Counter(row[i] for row in rows if isinstance(row[i], str))
        if 1 < len(values) <= 6 and len(values) < len(rows):
            counts[column] = dict(values)
    return counts


def unsupported_numbers(answer, question, sql, rows, counts=None, row_count=None):
    """Numbers in the answer that are not in the rows, the question or the query, allowing for rounding."""
    allowed = [float(number) for text in (question, sql) for number in _numbers(text.rstrip(','))]
    allowed += [row_count or len(rows), 48, 49]  # 48 states and DC
    allowed += [count for group in (counts or {}).values() for count in group.values()]
    for value in _flatten(rows):
        if isinstance(value, str):
            allowed += [float(number) for number in _numbers(value)]
        elif value is not None and not isinstance(value, bool):
            allowed.append(float(value))
    missing = []
    for number in _numbers(answer):
        number = number.rstrip(',')
        decimals = len(number.split('.')[1]) if '.' in number else 0
        if not any(abs(float(number) - value) <= 0.5 * 10 ** -decimals + 1e-9 for value in allowed):
            missing.append(number)
    return missing


def _rows_by_place(rows):
    """Map each place to its row, using the first column where every name is different."""
    for column in zip(*rows):
        if all(isinstance(value, str) for value in column) and len(set(column)) == len(column):
            return {re.sub(r' (County|Parish)$', '', name): row for name, row in zip(column, rows)}
    return {}


def _find_places(text, places):
    """Return (position, place) for each mention, taking the longest name so West Virginia isn't Virginia."""
    if not places:
        return []
    names = '|'.join(re.escape(name) for name in sorted(places, key=len, reverse=True))
    return [(match.start(), match.group()) for match in re.finditer(rf'\b(?:{names})(?!\w)', text)]


def unnamed_places(answer, rows):
    """Places in a short result that the answer leaves out."""
    if not 1 < len(rows) <= MAX_NAMED_PLACES:
        return []
    places = _rows_by_place(rows)
    named = {place for _, place in _find_places(answer, places)}
    return [place for place in places if place not in named]


def _place_of_number(sentence, start, end, mentions):
    """The place a number clearly belongs to, or None when the sentence does not attach it to one place.

    "52.5% in Arkansas" and "Montana (8.5%)" are clear. "Montana and South Dakota ... at 10th" is not,
    so a range or a shared figure is left alone.
    """
    after = next(((position, place) for position, place in mentions if position >= end), None)
    if after and re.fullmatch(r'(?:st|nd|rd|th)?%?[^,;:()\d]*\b(?:in|for)\s+(?:the\s+)?', sentence[end:after[0]]):
        return after[1]
    before = [(position, place) for position, place in mentions if position < start]
    if not before:
        return None
    position, place = before[-1]
    gap = sentence[position + len(place):start]
    # Only the place itself, then a short link such as " ranks ", " (", or ", ".
    if re.fullmatch(r'[\s,(]*(?:(?:has|have|is|ranks?|ranked|with|at)\s+)?', gap):
        return place
    return None


def misplaced_numbers(answer, question, sql, rows, counts=None):
    """Numbers attached to a place in a sentence but not in that place's row."""
    places = _rows_by_place(rows)
    wrong = []
    for sentence in re.split(r'(?<=[.!?])\s+|\n+', answer):
        mentions = _find_places(sentence, places)
        for match in re.finditer(r'\d(?:[\d,]*\d)?(?:\.\d+)?', sentence):
            place = _place_of_number(sentence, match.start(), match.end(), mentions)
            if place and unsupported_numbers(match.group(), question, sql, [places[place]], counts, len(rows)):
                wrong.append(f'{match.group()} for {place}')
    return wrong


def _format(value):
    if isinstance(value, float):
        return f'{value:,.2f}'
    return f'{value:,}' if isinstance(value, int) and not isinstance(value, bool) else str(value)


def list_rows(columns, rows):
    """A plain reading of the result, for when the model's wording can't be trusted."""
    names = [column.replace('_', ' ').lower() for column in columns]
    lines = []
    for row in rows[:MAX_NAMED_PLACES]:
        if isinstance(row[0], str) and len(row) > 1:
            lines.append(f"{row[0]}: {', '.join(f'{name} {_format(value)}' for name, value in zip(names[1:], row[1:]))}.")
        else:
            lines.append(f"{', '.join(f'{name} {_format(value)}' for name, value in zip(names, row))}.")
    if len(rows) > MAX_NAMED_PLACES:
        lines.append(f'There are {len(rows) - MAX_NAMED_PLACES} more.')
    return 'Here is what I found.\n' + '\n'.join(lines)


def _word_answer(question, sql, columns, rows):
    shown = [[round(value, 2) if isinstance(value, float) else value for value in row] for row in rows[:MAX_ROWS_IN_PROMPT]]
    counts = group_counts(columns, rows)
    result = {'question': question, 'query': sql, 'row_count': len(rows), 'group_counts': counts, 'columns': columns, 'rows': shown}
    messages = [{'role': 'system', 'content': ANSWER_PROMPT},
                {'role': 'user', 'content': json.dumps(result, ensure_ascii=False, default=str)}]
    for _ in range(2):
        response = chat_completion(messages=messages, temperature=0, max_completion_tokens=500)
        answer = response.choices[0].message.content.strip()
        wrong = unsupported_numbers(answer, question, sql, rows, counts)
        misplaced = misplaced_numbers(answer, question, sql, rows, counts)
        unnamed = unnamed_places(answer, rows)
        if not wrong and not misplaced and not unnamed:
            return answer
        logger.warning('Numbers not in the result: %s. On the wrong place: %s. Places left out: %s', wrong, misplaced, unnamed)
        problems = [f"These numbers are not in the rows: {', '.join(wrong)}."] if wrong else []
        problems += [f"These values are wrong: {', '.join(misplaced)}. Put each value right after its own place."] if misplaced else []
        problems += [f"These places are left out: {', '.join(unnamed)}."] if unnamed else []
        messages += [{'role': 'assistant', 'content': answer},
                     {'role': 'user', 'content': ' '.join(problems) + ' Write the whole answer again and fix this.'}]
    if wrong or misplaced:
        return list_rows(columns, rows)
    return f"{answer} The list also includes {', '.join(unnamed)}."


def analyze(question):
    """Return a dict with the answer and the sql. The answer is None when the data can't answer the question,
    and missing then says what the map doesn't have, if the model named it."""
    failure = None
    for _ in range(2):
        query = _write_query(question, failure)
        sql = query['sql']
        if not sql:
            return {'answer': None, 'sql': None, 'missing': query['missing']}
        try:
            columns, rows = run_query(sql)
        except (QueryRejected, duckdb.Error) as error:
            logger.warning('Analyst query failed: %s\n%s', error, sql)
            failure = (sql, error)
            continue
        if not rows:
            return {'answer': "Nothing in the map's data matches that.", 'sql': sql, 'missing': None}
        answer = _word_answer(question, sql, columns, rows)
        return {'answer': f"{answer} This was calculated from the map's data.", 'sql': sql, 'missing': None}
    return {'answer': None, 'sql': failure[0], 'missing': None}
