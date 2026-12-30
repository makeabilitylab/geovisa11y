import duckdb

# Variables


# Wording used in user-facing answers built by data_service,
# e.g. "Texas has 7.1% of people lacking broadband or computer access."
METRIC_MAPPING = {
    'ppl_densit': {
        'name': 'population density',
        'unit': 'people per square mile',
        'is_percentage': False
    },
    'state_tot_': {
        'name': 'population',
        'unit': 'people',
        'is_percentage': False
    },
    'county_tot': {
        'name': 'population',
        'unit': 'people',
        'is_percentage': False
    },
    'pct_tot_co': {
        'name': 'underserved population',
        'unit': '%',
        'is_percentage': True
    },
    'pct_no_bb_': {
        'name': 'people lacking broadband or computer access',
        'unit': '%',
        'is_percentage': True,
        'prefix': 'of'
    },
    'gas': {
        'name': 'with gas heating',
        'unit': 'households',
        'is_percentage': False
    },
    'electricit': {
        'name': 'with electricity heating',
        'unit': 'households',
        'is_percentage': False
    },
    'oil': {
        'name': 'with oil heating',
        'unit': 'households',
        'is_percentage': False
    },
    'pct_gas': {
        'name': 'households that use gas heating',
        'unit': '%',
        'is_percentage': True,
        'prefix': 'of'
    },
    'pct_electr': {
        'name': 'households that use electricity heating',
        'unit': '%',
        'is_percentage': True,
        'prefix': 'of'
    },
    'pct_oil': {
        'name': 'households that use oil heating',
        'unit': '%',
        'is_percentage': True,
        'prefix': 'of'
    }
}

# Wording used in LLM prompts by semantic_service
METRIC_MAPPING_SEMANTIC = {
    'ppl_densit': {
        'name': 'population density',
        'unit': 'people per square mile',
        'is_percentage': False
    },
    'pct_tot_co': {
        'name': 'underserved population percentage',
        'unit': '%',
        'is_percentage': True
    },
    'pct_no_bb_': {
        'name': 'percentage of people lacking broadband and computer access',
        'unit': '%',
        'is_percentage': True
    },
    'gas': {
        'name': 'number of households with gas heating',
        'unit': 'count',
        'is_percentage': False
    },
    'electricit': {
        'name': 'number of households with electric heating',
        'unit': 'count',
        'is_percentage': False
    },
    'oil': {
        'name': 'number of households with oil heating',
        'unit': 'count',
        'is_percentage': False
    },
    'pct_gas': {
        'name': 'percentage of households with gas heating',
        'unit': '%',
        'is_percentage': True
    },
    'pct_electr': {
        'name': 'percentage of households with electric heating',
        'unit': '%',
        'is_percentage': True
    },
    'pct_oil': {
        'name': 'percentage of households with oil heating',
        'unit': '%',
        'is_percentage': True
    }
}

'''
Parameters:
  DuckDB_Path (string): The path to the database to connect with
  read_only_flag (Boolean): A flag representing if all queries should be read
                            only or not
  DuckDB_Dependencies (List<String>): A list of dependiecies that can be install
  and loaded as apart of this database connection (EDIT IF NEEDED)

  Returns a duckdb.Connection that's already installed & loaded with the extensions
    listed in DUCKDB_EXTENSIONS. Uses DUCKDB_PATH and DUCKDB_READ_ONLY from above.
'''
def get_duckdb_connection(DuckDB_Path, read_only_flag, DuckDB_Dependencies):
    con = duckdb.connect(DuckDB_Path, read_only=read_only_flag)
    for ext in DuckDB_Dependencies:
        con.execute(f"INSTALL '{ext}';")
        con.execute(f"LOAD '{ext}';")
    return con

