# services/data_service.py

#import duckdb
import geopandas as gpd
import json
import logging
import re
import threading
from flask import jsonify
import numpy as np
import pandas as pd
from libpysal.weights import KNN
from esda import Moran_Local, Moran
from services.openai_client import chat_completion
from services.semantic_service import SemanticService
import traceback
from scipy.stats import chi2_contingency
import libpysal
from scipy.spatial.distance import squareform, pdist
from configs.config import METRIC_MAPPING, get_duckdb_connection

# Import MetricInfo dataset information via absolute importing
from services.MetricInfo import MetricInfo

logger = logging.getLogger(__name__)

# Initialize DuckDB connection
_db = get_duckdb_connection('database/spatial-db.db', True, ['spatial'])
_thread_local = threading.local()


class _ThreadLocalConnection:
    """A DuckDB connection must not be used by two threads at once (Flask and gunicorn
    serve requests in parallel threads), so each thread gets its own cursor on the same database."""

    def __getattr__(self, name):
        cursor = getattr(_thread_local, 'cursor', None)
        if cursor is None:
            cursor = _db.cursor()
            _thread_local.cursor = cursor
        return getattr(cursor, name)


con = _ThreadLocalConnection()


# Initialize the semantic service (Globally scopped)
semantic_service = SemanticService()

def get_metric_info(dataset):
    """Get metric information for a dataset and handle percentage formatting"""

    # Define a centralized metric mapping dictionary with simplified structure
    # The keys are a dataset
    metric_info = METRIC_MAPPING.get(dataset, {
        'name': dataset,
        'unit': '',
        'is_percentage': dataset.startswith('pct_')
    })

    # instantiate MetricInfo with the raw dataset and all its params
    return MetricInfo(
        dataset=dataset,
        name=metric_info['name'],
        unit=metric_info.get('unit', ''),
        is_percentage=metric_info.get('is_percentage', False),
        prefix=metric_info.get('prefix', '')
    )

# Convert the string representation of neighbors array to actual array
def parse_neighbors(neighbors_str):
    if pd.isna(neighbors_str) or neighbors_str is None:
        return [None, None, None, None]
    try:
        # Remove brackets and split by comma
        neighbors = neighbors_str.strip('[]').split(',')
         # Clean up each value and replace empty or 'none' with None
        neighbors = [s.strip().strip("'\"") for s in neighbors]
        neighbors = [s if s and s.lower() != 'none' else None for s in neighbors]
        return neighbors
    except (ValueError, AttributeError):
        return [None, None, None, None]


def fetch_data(table_name, accuracy, value_column='ppl_densit', state_filter=None):
    try:
        # Adjust columns based on table type
        county_column = "county_nam as county_name," if table_name == 'county' else ""

        params = []
        where_clause = ""
        if state_filter:
            where_clause = "WHERE LOWER(state_name) = LOWER(?)"
            params.append(state_filter)

        query = f"""
        SELECT GEOID, state_name,
               COALESCE({value_column}, 0) as value,
               {county_column}
               ST_X(ST_Centroid(geom)) as c_lon,
               ST_Y(ST_Centroid(geom)) as c_lat,
               ST_AsText(ST_Simplify(geom, {accuracy})) AS geom_wkt,
               neighbors_
        FROM {table_name}
        {where_clause}
        """

        query_result = con.execute(query, params).fetchdf()

        if query_result.empty:
            raise ValueError(f"No data found for state: {state_filter}")

        gdf = gpd.GeoDataFrame(query_result, geometry=gpd.GeoSeries.from_wkt(query_result['geom_wkt']))

        # LISA classifications
        lisa_results = get_lisa_clusters(value_column, state_filter)  # Pass the current dataset and state_filter
        if lisa_results:
            lisa_mapping = {}
            for state in lisa_results['HH']:
                lisa_mapping[state] = 'HH'
            for state in lisa_results['LL']:
                lisa_mapping[state] = 'LL'
            for state in lisa_results['HL']:
                lisa_mapping[state] = 'HL'
            for state in lisa_results['LH']:
                lisa_mapping[state] = 'LH'

            gdf['lisa_class'] = gdf['state_name'].map(lisa_mapping)

        # Centroid coordinates and county name in the properties
        gdf['c_lon'] = query_result['c_lon']
        gdf['c_lat'] = query_result['c_lat']
        if 'county_name' in query_result.columns:
            gdf['county_name'] = query_result['county_name']

        # Parse the neighbors column
        gdf['neighbors_'] = gdf['neighbors_'].apply(parse_neighbors)

        gdf.drop(columns=['geom_wkt'], inplace=True)
        geojson_data = json.loads(gdf.to_json())

        return jsonify(geojson_data)

    except Exception as e:
        logger.error("Error in fetch_data: %s\n%s", e, traceback.format_exc())
        raise

def fetch_fuel_data(table_name, accuracy, state_filter=None):
    """Fetch data for all fuel types (gas, electricity, oil) for the dot density map"""
    try:
        params = []
        where_clause = ""
        if state_filter:
            where_clause = "WHERE LOWER(state_name) = LOWER(?)"
            params.append(state_filter)

        county_column = "county_nam as county_name," if table_name == 'county' else ""
        rural_column = "rural," if table_name == 'county' else ""

        query = f"""
        SELECT GEOID, state_name,
               {county_column}
               COALESCE(gas, 0) as gas,
               COALESCE(electricit, 0) as electricity,
               COALESCE(oil, 0) as oil,
               main_fuel,
               {rural_column}
               ST_X(ST_Centroid(geom)) as c_lon,
               ST_Y(ST_Centroid(geom)) as c_lat,
               ST_AsText(ST_Simplify(geom, {accuracy})) AS geom_wkt,
               neighbors_
        FROM {table_name}
        {where_clause}
        """

        query_result = con.execute(query, params).fetchdf()

        if query_result.empty:
            raise ValueError(f"No data found in {table_name} {where_clause}")

        gdf = gpd.GeoDataFrame(query_result, geometry=gpd.GeoSeries.from_wkt(query_result['geom_wkt']))

        # Centroid coordinates
        gdf['c_lon'] = query_result['c_lon']
        gdf['c_lat'] = query_result['c_lat']

        # Parse the neighbors column
        gdf['neighbors_'] = gdf['neighbors_'].apply(parse_neighbors)

        gdf.drop(columns=['geom_wkt'], inplace=True)
        geojson_data = json.loads(gdf.to_json())

        # Return the GeoJSON as a proper Flask response
        return jsonify(geojson_data)

    except Exception as e:
        logger.error("Error fetching fuel data: %s\n%s", e, traceback.format_exc())
        raise e

def execute_query(query):
    """Execute a DuckDB query and return results as a list of dictionaries"""
    try:
        # Execute the query using the existing DuckDB connection
        result = con.execute(query).fetchdf()

        # Convert DataFrame to list of dictionaries
        records = result.to_dict('records')
        return records

    except Exception as e:
        logger.error("Error executing query: %s", e)
        return None

def check_location_exists(location):
    """Check if a location exists in our database"""
    try:
        query = """
            SELECT state_name
            FROM state
            WHERE LOWER(state_name) LIKE LOWER(?)
        """
        result = con.execute(query, [f"%{location}%"]).fetchone()
        return bool(result)
    except Exception as e:
        logger.error("Error checking location: %s", e)
        return False

#######################################
# Answering Queries
#######################################


def answer_question(question, current_dataset, current_focus=None):
    """Answer any question for any dataset based on query type"""
    try:
        # First try to extract county information if this might be a county question
        if 'County' in question or 'county' in question:
            try:
                counties = semantic_service.extract_counties(question, current_focus)
                if counties:
                    county_info = counties[0]

                    result = retrieve_value(county_info['county'], current_dataset,
                                         is_county=True, state=county_info['state'])
                    if result:
                        return {
                            'result': result['result'],
                            'county': county_info['county'],
                            'state': county_info['state'],
                            'dataset': current_dataset,
                            'question_type': 'retrieve',
                            'showing_counties': current_focus.get('showingCounties', False)
                        }
            except Exception as e:
                logger.error("Error handling county question: %s", e)

        # Get the question type for non-county questions or if county lookup failed
        question_type = semantic_service.identify_question_type(question, current_dataset)

        # Extract state filter from current_focus if available
        state_filter = None
        county_view = False
        if current_focus:
            if isinstance(current_focus, dict):
                if current_focus.get('state'):
                    state_filter = current_focus.get('state')
                # Check if we're in county view - either by having a county or by having showingCounties flag
                if current_focus.get('county') or current_focus.get('showing_counties'):
                    county_view = True
            elif isinstance(current_focus, str):
                state_filter = current_focus
            elif isinstance(current_focus, list):  # Handle case where current_focus is a list
                state_filter = current_focus[0] if current_focus else None

        question_hander_map = {
          'get_pattern': handle_get_pattern,
          'retrieve':  handle_retrieve,
          'compare':  handle_compare,
          'find_extremum': handle_find_extremum,
          'aggregate':  handle_aggregate,
          'filter':  handle_filter,
          'sort': handle_sort,
          'data_ranges':  handle_data_ranges,
          'cluster':  handle_cluster,
          'find_outliers': handle_find_outliers,
          'correlate':  handle_none,
          'describe_shape':  handle_none,
          'others':  handle_none,
          'compare_neighbors': handle_compare_neighbors,
          'urban_rural_comparison': handle_urban_rural_comparison,
        }

        # Process Question
        handler = question_hander_map.get(question_type)

        if handler:
            return handler(current_dataset, question, current_focus, state_filter, county_view)

        return None

    except Exception as e:
        logger.error("Error in answer_question: %s", e)
        return None

#######################################
# Map Handler Functions
#######################################

def handle_urban_rural_comparison(current_dataset, question, current_focus, state_filter, county_view):
    if current_dataset not in ['gas', 'electricity', 'oil']:
        return None

    states = semantic_service.extract_states(question)
    state_name = states[0] if states else None

    if not state_name and isinstance(current_focus, dict):
        state_name = current_focus.get('state') or (
            current_focus.get('states', [None])[0] if current_focus.get('states') else None
        )
    elif not state_name and isinstance(current_focus, str) and current_focus:
        state_name = current_focus

    if county_view and state_name:
        result = compare_urban_rural_heating_fuels(state_name)
        return {
            'result': result,
            'dataset': current_dataset,
            'question_type': 'urban_rural_comparison',
            'state': state_name
        }
    else:
        return {
            'result': "Urban vs rural comparisons are only available when viewing counties. Please zoom in to a state first.",
            'dataset': current_dataset,
            'question_type': 'clarification_needed'
        }


def handle_get_pattern(current_dataset, question, current_focus, state_filter, county_view):
    # For Task2, return hardcoded answer about heating fuel patterns
    if current_dataset in ['gas', 'electricity', 'oil']:
        # Use urban_rural_comparison when in county view OR when we have a state filter
        if county_view and state_filter:
            result = compare_urban_rural_heating_fuels(state_filter)
            return {
                'result': result,
                'dataset': current_dataset,
                'question_type': 'urban_rural_comparison',
                'state': state_filter
            }
        # For state level view, use the original hardcoded answer
        else:
            pattern_result = 'Yes, there is a clustered pattern in the map; states with similar heating fuel composition tend to be located near each other.'
            description_result = 'Southern states like Florida, Texas, and Georgia use predominantly electricity, midwestern states like Minnesota, Illinois, and Wisconsin use predominantly gas, and northeastern states like Maine and Vermont use predominantly oil.'
            return {
                'result': f"{pattern_result} {description_result}",
                'dataset': current_dataset,
                'question_type': 'get_pattern'
            }

    # For other datasets, combine Moran's I and LISA analysis
    moran_result = get_moran_i(current_dataset, state_filter if county_view else None)

    # If there's no pattern, just return that without the description
    if moran_result['pattern'] == 'random':
        return {
            'result': moran_result['description'],
            'dataset': current_dataset,
            'question_type': 'get_pattern'
        }

    # Otherwise, add the pattern description
    lisa_result = get_lisa_clusters(current_dataset, state_filter if county_view else None)
    pattern_description = get_gpt_spatial_pattern_summary(lisa_result, current_dataset, state_filter if county_view else None)

    return {
        'result': f"{moran_result['description']} {pattern_description}",
        'dataset': current_dataset,
        'question_type': 'get_pattern'
    }


def handle_retrieve(current_dataset, question, current_focus, state_filter, county_view):
    # Check if this is a county question
    if 'County' in question:
        try:
            # Extract county information using the new method
            counties = semantic_service.extract_counties(question, current_focus)
            if counties:
                county_info = counties[0]

                result = retrieve_value(county_info['county'], current_dataset,
                                      is_county=True, state=county_info['state'])
                if result:
                    return {
                        'result': result['result'],
                        'county': county_info['county'],
                        'state': county_info['state'],
                        'dataset': current_dataset,
                        'question_type': 'retrieve'
                    }

            logger.debug("County parsing failed, falling back to state-level")
        except Exception as e:
            logger.error("Error parsing county question: %s", e)

    # Handle state-level questions
    states = semantic_service.extract_states(question)
    if not states:
        return None
    result = retrieve_value(states[0], current_dataset)
    return {
        'result': result['result'],
        'state': result['state'],
        'dataset': current_dataset,
        'question_type': 'retrieve'
    }

def handle_compare(current_dataset, question, current_focus, state_filter, county_view):
    states = semantic_service.extract_states(question)
    if len(states) < 2:
        return None
    result = compare_states(states, current_dataset)
    return {
        'result': result,
        'states': states,
        'dataset': current_dataset,
        'question_type': 'compare'
    }

def handle_find_extremum(current_dataset, question, current_focus, state_filter, county_view):
    result = get_extrema(question, current_dataset, state_filter)
    return {
        'result': result['result'],
        'state': result['state'],
        'county': result['county'],
        'dataset': current_dataset,
        'question_type': 'find_extremum'
    }

def handle_aggregate(current_dataset, question, current_focus, state_filter, county_view):
    result = get_mean(current_dataset)
    return {
        'result': result,
        'dataset': current_dataset,
        'question_type': 'aggregate'
    }

def handle_filter(current_dataset, question, current_focus, state_filter, county_view):
    result = filter(question, current_dataset)
    return {
        'result': result,
        'dataset': current_dataset,
        'question_type': 'filter'
    }

def handle_sort(current_dataset, question, current_focus, state_filter, county_view):
    result = sort(question, current_dataset)
    return {
        'result': result,
        'dataset': current_dataset,
        'question_type': 'sort'
    }

def handle_data_ranges(current_dataset, question, current_focus, state_filter, county_view):
    result = get_data_range(current_dataset)
    return {
        'result': result,
        'dataset': current_dataset,
        'question_type': 'data_ranges'
    }

def handle_cluster(current_dataset, question, current_focus, state_filter, county_view):
    states = semantic_service.extract_states(question)
    if not states:
        return None
    result = find_similar(states[0], current_dataset)
    return {
        'result': result['result'],
        'state': result['state'],
        'dataset': current_dataset,
        'question_type': 'cluster'
    }

def handle_find_outliers(current_dataset, question, current_focus, state_filter, county_view):
    result = get_lisa_clusters(current_dataset,
                              state_filter if county_view else None)
    outliers = find_outliers(result, current_dataset, 'counties' if county_view and state_filter else 'states')
    return {
        'result': outliers,
        'dataset': current_dataset,
        'question_type': 'find_outliers'
    }

def handle_none(current_dataset, question, current_focus, state_filter, county_view):
    return None

def handle_compare_neighbors(current_dataset, question, current_focus, state_filter, county_view):
    states = semantic_service.extract_states(question)
    state = None

    # If state is explicitly mentioned in question
    if states:
        state = states[0]
    # Otherwise use the current focus
    elif current_focus:
        if isinstance(current_focus, dict):
            state = current_focus.get('state')
            # Handle array input for state
            if not state and current_focus.get('states') and len(current_focus['states']) > 0:
                state = current_focus['states'][0]
        else:
            state = current_focus

    if state:
        result = compare_with_neighbors(state, current_dataset)
        return {
            'result': result['result'],
            'state': result['state'],
            'dataset': current_dataset,
            'question_type': 'compare_neighbors'
        }
    return None

#######################################
# Query Functions
#######################################

#00_retrieve
def find_county(county_name, state=None, focused_state=None):
    """Find a county to navigate to. Without a state in the question, try the focused state first.
    Returns (county, None) when there is one match, or (None, message) when there isn't"""
    county_name = re.sub(r'\s+(county|parish)$', '', county_name.strip(), flags=re.IGNORECASE)
    # Compare letters only, so "St Louis" matches "St. Louis"
    query = """
        SELECT DISTINCT county_nam, state_name
        FROM county
        WHERE regexp_replace(LOWER(county_nam), '[^a-z]', '', 'g') = regexp_replace(LOWER(?), '[^a-z]', '', 'g')
        ORDER BY state_name
    """
    matches = [{'county': r[0], 'state': r[1]} for r in con.execute(query, [county_name]).fetchall()]

    for name in (state, None if state else focused_state):
        in_state = [m for m in matches if name and m['state'].lower() == name.lower()]
        if in_state:
            return in_state[0], None

    if state:
        has_counties = con.execute("SELECT COUNT(*) FROM county WHERE LOWER(state_name) = LOWER(?)", [state]).fetchone()[0]
        if not has_counties:
            return None, f"This map doesn't have county data for {state}."
        return None, f"I couldn't find {county_name} County in {state}."
    if len(matches) == 1:
        return matches[0], None
    if not matches:
        return None, f"I couldn't find a county called {county_name}."

    states = [m['state'] for m in matches]
    if len(states) > 5:
        return None, f"There are {len(states)} states with a {matches[0]['county']} County. Which state do you mean?"
    return None, f"There is a {matches[0]['county']} County in {', '.join(states[:-1])} and {states[-1]}. Which one do you mean?"

def county_label(name, geoid):
    """Name a county the way people do: such as Orleans Parish, Baltimore City or Clark County"""
    if geoid // 1000 == 22:
        return f"{name} Parish"
    if name in ('Carson City', 'District of Columbia'):
        return name
    # County codes from 510 up are cities that are not part of any county
    return f"{name} City" if geoid % 1000 >= 510 else f"{name} County"

def retrieve_value(state_or_county_name, dataset, is_county=False, state=None):
    """Get the exact value for a state/county and dataset"""
    try:
        if is_county and state:  # Only proceed with county lookup if we have both county and state
            query = f"""
                SELECT county_nam as county_name, state_name, GEOID,
                       COALESCE({dataset}, 0) as value
                FROM county
                WHERE LOWER(county_nam) LIKE LOWER(?) || '%'
                AND LOWER(state_name) = LOWER(?)
                ORDER BY LENGTH(county_nam)  -- the exact name first, so Clay comes before Clayton
            """
            rows = con.execute(query, [state_or_county_name, state]).fetchall()
            # Six names belong to both a city and a county, such as Baltimore, so give both values
            same_name = [row for row in rows if row[0] == rows[0][0]]
            if len(same_name) > 1:
                metric_info = get_metric_info(dataset)
                values = [f"{county_label(row[0], row[2])} has {metric_info.format_value(row[-1])}" for row in same_name]
                description = '' if dataset in ('ppl_densit', 'county_tot') else f" {metric_info.get_description()}"
                return {
                    'result': f"In {rows[0][1]}, {' and '.join(values)}{description}.",
                    'county': rows[0][0],
                    'state': rows[0][1]
                }
            result = rows[0] if rows else None
        else:
            query = f"""
                SELECT state_name,
                       COALESCE({dataset}, 0) as value
                FROM state
                WHERE LOWER(state_name) = LOWER(?)
            """
            result = con.execute(query, [state_or_county_name]).fetchone()

        if not result:
            return None

        metric_info = get_metric_info(dataset)
        formatted_value = metric_info.format_value(result[-1])  # Last element is always the value

        # Generate response based on location type and dataset
        if is_county:
            county, state, geoid, value = result
            location_phrase = f"{county_label(county, geoid)} in {state}"
        else:
            state, value = result
            location_phrase = f"{state}"

        # Get description using the helper function
        description = metric_info.get_description()

        # The unit already says what these are, so don't repeat it
        if dataset in ('ppl_densit', 'state_tot_', 'county_tot'):
            return {
                'result': f"{location_phrase} has {formatted_value}.",
                'county': county if is_county else None,
                'state': state
            }
        else:
            return {
                'result': f"{location_phrase} has {formatted_value} {description}.",
                'county': county if is_county else None,
                'state': state
            }

    except Exception as e:
        # Issue with metric info is being logged over here
        logger.error("Error retrieving value: %s", e)
        return None

#01_compare
def compare_states(states, dataset):
    """Compare values between two states"""
    try:
        # Building a parameterized SQL "WHERE LOWER(state_name) IN (...)" with
        # a flexible amount of placeholders as needed
        placeholders = ", ".join("LOWER(?)" for _ in states)
        query = f"""
            SELECT state_name,
                COALESCE({dataset}, 0) as value
            FROM state
            WHERE LOWER(state_name) IN ({placeholders})
        """
        # Santize the input
        params = [s.lower() for s in states]
        results = con.execute(query, params).fetchall()

        if len(results) != len(states):
            return None

        # Convert input state names to title case for matching
        normalized_input = [s.title() for s in states]
        #state1 = state1.title()
        #state2 = state2.title()

        #state1_data = next(r for r in results if r[0].lower() == state1.lower())
        #state2_data = next(r for r in results if r[0].lower() == state2.lower())

        # Build a dict mapping from (title‐cased) state_name → value
        value_by_state = {
                          row[0].title(): row[1]
                          for row in results
                        }

         # Double‐check that every requested state appeared
        missing = [st for st in normalized_input if st not in value_by_state]
        if missing:
            return None

        # Sort states by their numeric value, descending
        sorted_states = sorted(
            normalized_input,
            key=lambda st: value_by_state[st],
            reverse=True
        )

        metric_info = get_metric_info(dataset)
        name = metric_info.name
        is_households = metric_info.unit == 'households'
        is_percentage = metric_info.is_percentage or dataset.startswith('pct_')

        def fmt(st):
            return metric_info.format_value(value_by_state[st])

        # Same wording as retrieve_value, e.g. "7.1% of people lacking broadband or computer access"
        def value_phrase(st):
            if dataset in ('ppl_densit', 'state_tot_'):
                return fmt(st)
            return f"{fmt(st)} {metric_info.get_description()}"

        if is_households:
            label = f"number of households {name}"
        elif is_percentage:
            label = f"percentage of {name}"
        else:
            label = name

        # e.g. "Illinois has 229.81 people per square mile, Mississippi has 63.06 people per square mile.
        #       Illinois has higher population density than Mississippi."
        if len(normalized_input) == 2:
            first, second = normalized_input
            first_val, second_val = value_by_state[first], value_by_state[second]
            if first_val == second_val:
                verdict = f"{first} and {second} have the same {label}."
            elif is_households:
                verdict = f"{first} has {'more' if first_val > second_val else 'fewer'} households {name} than {second}."
            elif is_percentage:
                verdict = f"{first} has a {'higher' if first_val > second_val else 'lower'} {label} than {second}."
            else:
                verdict = f"{first} has {'higher' if first_val > second_val else 'lower'} {label} than {second}."
            return f"{first} has {value_phrase(first)}, {second} has {value_phrase(second)}. {verdict}"

        # e.g. "California: 252.51 people per square mile; Texas: 111.93 people per square mile; ..."
        listing_str = "; ".join(f"{st}: {fmt(st)}" for st in sorted_states)
        highest = sorted_states[0]
        lowest = sorted_states[-1]

        return (
            f"{listing_str}. "
            f"The highest {label} is in {highest} ({fmt(highest)}), and the lowest is in {lowest} ({fmt(lowest)})."
        )
    except Exception as e:
        logger.error("Error comparing states: %s", e)
        return None

#02_find_extremum
def get_extrema(question, dataset, state_filter=None, is_highest=None, is_county_question=None):
    """Get highest or lowest value, optionally filtered by state.
    Reads the direction and level from the question unless they are given"""
    try:
        if is_highest is None:
            is_highest = any(word in question.lower() for word in ["highest", "most", "largest", "greatest"])

        # Handle state_filter if it's a list
        if isinstance(state_filter, list):
            state_filter = state_filter[0] if state_filter else None

        # Check if this is a county-level question
        if is_county_question is None:
            is_county_question = 'county' in question.lower()

        # Determine which table to use based on whether it's a county question
        table_name = 'county' if is_county_question else 'state'
        name_column = 'county_nam' if is_county_question else 'state_name'
        state_column = 'state_name' if is_county_question else 'state_name'

        # Build WHERE clause
        where_clause = f"WHERE {dataset} IS NOT NULL"
        if state_filter and is_county_question:
            where_clause += f" AND LOWER(state_name) = LOWER('{state_filter}')"
        elif state_filter and not is_county_question:
            # For state-level questions, we're asking about all states even when focused on one
            pass

        query = f"""
            SELECT {name_column} as name,
                {state_column} as state_name,
                COALESCE({dataset}, 0) as value,
                GEOID
            FROM {table_name}
            {where_clause}
            ORDER BY value {'DESC' if is_highest else 'ASC'}
            LIMIT 1
        """

        result = con.execute(query).fetchone()
        if not result:
            return None

        metric_info = get_metric_info(dataset)

        # Format the location description
        location_desc = f"{county_label(result[0], result[3])} in {result[1]}" if is_county_question else result[0]

        value_str = metric_info.format_value(result[2])

        response = f"{location_desc} has the {'highest' if is_highest else 'lowest'} {metric_label(dataset)}, with {value_str}."

        return {
            'result': response,
            'state': result[1],  # Always return the state name
            'county': result[0] if is_county_question else None  # Return county name if it's a county question
        }
    except Exception as e:
        logger.error("Error getting extrema: %s", e)
        return None

#03_mean
def get_mean(dataset):
    """Calculate mean value across"""
    try:
        query = f"""
            SELECT AVG(
                COALESCE({dataset}, 0)
            ) as avg_value
            FROM state
        """

        result = con.execute(query).fetchone()
        if not result or result[0] is None:
            return None

        metric_info = get_metric_info(dataset)

        return f"The average {metric_label(dataset)} across all states is {metric_info.format_value(result[0])}."
    except Exception as e:
        logger.error("Error calculating average: %s", e)
        return None

#04_filter
def filter(question, dataset):
    """Filter states based on the condition in the question"""
    try:
        # Extract condition from question using GPT
        system_prompt = """Extract the numeric condition from the question.
        Return in format: operator,value
        Example: "Which states have density less than 100?" -> "<,100"
        Operators: <,>,<=,>=,="""

        response = chat_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": question}
            ],
            temperature=0
        )

        condition = response.choices[0].message.content.strip()
        operator, value = condition.split(',')

        # Build and execute query
        query = f"""
            SELECT state_name, {dataset} as value
            FROM state
            WHERE {dataset} {operator} {value}
            ORDER BY {dataset} DESC
        """

        results = con.execute(query).fetchall()
        if not results:
            return f"No states match the condition."

        states = [r[0] for r in results]
        metric_info = get_metric_info(dataset)
        return f"States with {metric_info.name} {operator} {value}: {', '.join(states)}"

    except Exception as e:
        logger.error("Error in filter_states: %s", e)
        return None

def ranked_places(dataset, state_filter=None, is_highest=True, limit=None, operator=None, value=None, all_counties=False):
    """Names and formatted values in order, for states, the counties in one state, or all counties"""
    is_county = bool(state_filter) or all_counties
    if operator not in (None, '<', '>', '<=', '>=', '='):
        raise ValueError(f"Unknown operator: {operator}")
    conditions, params = [f"{dataset} IS NOT NULL"], []
    if state_filter:
        conditions.append("LOWER(state_name) = LOWER(?)")
        params.append(state_filter)
    if operator:
        conditions.append(f"{dataset} {operator} ?")
        params.append(value)
    name_column = 'county_nam' if is_county else 'state_name'
    query = f"""
        SELECT {name_column}, state_name, GEOID, {dataset}
        FROM {'county' if is_county else 'state'}
        WHERE {' AND '.join(conditions)}
        ORDER BY {dataset} {'DESC' if is_highest else 'ASC'}, {name_column}
        {f'LIMIT {int(limit)}' if limit else ''}
    """
    metric_info = get_metric_info(dataset)

    def label(name, state, geoid):
        if not is_county:
            return name
        return county_label(name, geoid) + (f", {state}" if all_counties else "")

    return [(label(name, state, geoid), metric_info.format_value(amount))
            for name, state, geoid, amount in con.execute(query, params).fetchall()]

def metric_label(dataset):
    """The metric as it reads in a list, such as number of households with gas heating"""
    metric_info = get_metric_info(dataset)
    if metric_info.unit == 'households':
        return f"number of households {metric_info.name}"
    return f"percentage of {metric_info.name}" if metric_info.is_percentage else metric_info.name

def rank_places(dataset, state_filter=None, is_highest=True, limit=5, all_counties=False):
    """List the highest or lowest states, counties in one state, or counties anywhere"""
    places = ranked_places(dataset, state_filter, is_highest, limit, all_counties=all_counties)
    kind = f"counties in {state_filter}" if state_filter else "counties" if all_counties else "states"
    lines = [f"{i}. {name} ({value})" for i, (name, value) in enumerate(places, 1)]
    return (f"The {len(places)} {kind} with the {'highest' if is_highest else 'lowest'} "
            f"{metric_label(dataset)}:\n" + "\n".join(lines))

def filter_places(dataset, operator, value, state_filter=None):
    """List the states, or counties in one state, that meet a condition"""
    is_highest = operator not in ('<', '<=')
    places = ranked_places(dataset, state_filter, is_highest, None, operator, value)
    words = {'<': 'below', '<=': 'at or below', '>': 'above', '>=': 'at or above', '=': 'equal to'}[operator]
    condition = f"{metric_label(dataset)} {words} {value:,g}{'%' if get_metric_info(dataset).is_percentage else ''}"
    one, many = ('county', 'counties') if state_filter else ('state', 'states')
    where = f" in {state_filter}" if state_filter else ""
    if not places:
        return f"No {many}{where} have a {condition}."
    # Values make a long list tiring to listen to
    names = [f"{name} ({amount})" if len(places) <= 10 else name for name, amount in places]
    return f"{len(places)} {one if len(places) == 1 else many}{where} {'has' if len(places) == 1 else 'have'} a {condition}: {', '.join(names)}."

#05_sort
def sort(question, dataset):
    """Sort based on values"""
    try:
        # Extract number of results from question
        system_prompt = """Extract the number of results requested.
        Return just the number, or '49' if not specified.
        Example: "Which four states have the highest population density?" -> "4"
        """

        response = chat_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": question}
            ],
            temperature=0
        )

        limit = int(response.choices[0].message.content.strip())

        query = f"""
            SELECT state_name, {dataset} as value
            FROM state
            ORDER BY {dataset} DESC
            LIMIT {limit}
        """

        results = con.execute(query).fetchall()
        metric_info = get_metric_info(dataset)

        formatted_results = [f"{i+1}. {r[0]} ({r[1]:.2f} {metric_info.unit})"
                           for i, r in enumerate(results)]
        return f"Top {limit} states by {metric_info.name}:\n" + "\n".join(formatted_results)

    except Exception as e:
        logger.error("Error in sort_states: %s", e)
        return None

#06_data_range
def get_data_range(dataset):
    """Get the range of values in the dataset"""
    try:
        query = f"""
            SELECT MIN({dataset}) as min_val,
                   MAX({dataset}) as max_val,
                   AVG({dataset}) as avg_val
            FROM state
        """

        result = con.execute(query).fetchone()
        metric_info = get_metric_info(dataset)
        unit = metric_info.unit

        return (f"The {metric_info.name} ranges from {result[0]:.2f} to {result[1]:.2f} {unit}, "
                f"with an average of {result[2]:.2f} {unit}.")

    except Exception as e:
        logger.error("Error in get_data_range: %s", e)
        return None

#07_find_similar
def find_similar(state, dataset):
    """Find states with similar values"""
    try:
        # First get the value for the reference state
        query = f"""
            SELECT {dataset} as value
            FROM state
            WHERE LOWER(state_name) = LOWER(?)
        """

        ref_result = con.execute(query, [state]).fetchone()
        if not ref_result:
            return {
                'result': f"Could not find state: {state.title()}",
                'state': state.title()
            }

        ref_value = ref_result[0]

        # Then find states within 20% of this value
        margin = ref_value * 0.2
        query = f"""
            SELECT state_name, {dataset} as value
            FROM state
            WHERE {dataset} BETWEEN ? AND ?
            AND LOWER(state_name) != LOWER(?)
            ORDER BY ABS({dataset} - ?)
            LIMIT 5
        """

        results = con.execute(query, [ref_value - margin, ref_value + margin,
                                    state, ref_value]).fetchall()

        metric_info = get_metric_info(dataset)

        if not results:
            return {
                'result': f"No states have similar {metric_info.name} to {state.title()}.",
                'state': state.title()
            }

        similar_states = [f"{r[0].title()} ({r[1]:.2f} {metric_info.unit})" for r in results]
        return {
            'result': f"States with the closest {metric_info.name} to {state.title()}: " + ", ".join(similar_states),
            'state': state.title()
        }

    except Exception as e:
        logger.error("Error in find_similar: %s", e)
        return {
            'result': f"Error finding similar states to {state.title()}",
            'state': state.title()
        }

#08_identify_pattern
def get_moran_i(dataset, state_filter=None):
    """Analyze global spatial pattern using Moran's I, optionally filtered by state"""
    try:
        # Set random seed for reproducibility
        np.random.seed(123)

        # Determine which table to use based on state_filter
        table_name = 'county' if state_filter else 'state'

        # Build WHERE clause - simpler approach
        where_clause = f"{dataset} IS NOT NULL"
        if state_filter:
            where_clause += f" AND LOWER(state_name) = LOWER('{state_filter}')"

        # Get geometries and data for the specified dataset
        query = f"""
            SELECT
                {'county_nam as name' if state_filter else 'state_name as name'},
                {dataset} as value,
                ST_AsText(geom) as geometry,
                c_lat, c_lon
            FROM {table_name}
            WHERE {where_clause}
        """
        result = con.execute(query).fetchdf()

        if result.empty:
            return {
                'pattern': 'unknown',
                'description': f"Unable to analyze pattern{' for ' + state_filter if state_filter else ''}. Not enough data available."
            }

        # Convert to GeoDataFrame
        gdf = gpd.GeoDataFrame(
            result,
            geometry=gpd.GeoSeries.from_wkt(result['geometry'])
        )

        # Create spatial weights matrix based on geography level
        if state_filter:
            # For county level, use Queen contiguity weights
            w = libpysal.weights.Queen.from_dataframe(gdf)
        else:
            # For state level, use distance band weights
            # Extract centroids from the data
            coords = np.array(list(zip(gdf['c_lon'], gdf['c_lat'])))

            # Compute distance matrix
            distance_matrix = squareform(pdist(coords))

            # Find each state's closest neighbor's distance (ignoring self)
            min_distances = np.min(distance_matrix + np.eye(len(gdf)) * 1e6, axis=1)

            # Max nearest-neighbor distance across all states
            max_nn_distance = max(min_distances)

            # Define threshold (20% above max nearest-neighbor distance)
            distance_threshold = max_nn_distance * 1.2

            # Create distance band weights
            w = libpysal.weights.DistanceBand.from_array(
                coords,
                threshold=distance_threshold,
                binary=True
            )

        # Handle islands (locations with no neighbors)
        if not w.islands:
            w.transform = 'r'  # Row-standardize weights
        else:
            # If there are islands, we need to handle them
            logger.warning("%d locations have no neighbors", len(w.islands))
            knn = libpysal.weights.KNN.from_dataframe(gdf, k=1)
            w = libpysal.weights.util.attach_islands(w, knn)
            w.transform = 'r'

        # Calculate global Moran's I with fixed number of permutations
        moran = Moran(gdf['value'], w, permutations=999)
        logger.debug("Moran's I: %s, p-value: %s", moran.I, moran.p_sim)

        # Get the metric name for better descriptions
        metric_info = get_metric_info(dataset)
        metric_name = metric_info.name

        # Interpret the results and provide simple response
        if moran.p_sim < 0.1:  # Statistically significant
            if moran.I > 0:
                scope = f"in {state_filter}" if state_filter else "across the United States"
                response = {
                    'pattern': 'clustered',
                    'description': f"Yes, there is a clustered pattern of {metric_name} {scope}. Similar values tend to be located near each other."
                }
            else:
                scope = f"in {state_filter}" if state_filter else "across the United States"
                response = {
                    'pattern': 'dispersed',
                    'description': f"Yes, there is a dispersed pattern of {metric_name} {scope}. Dissimilar values tend to be located near each other."
                }
        else:
            scope = f"in {state_filter}" if state_filter else "in this map"
            response = {
                'pattern': 'random',
                'description': f"No, there is no obvious spatial pattern of {metric_name} {scope}."
            }

        return response

    except Exception as e:
        logger.error("Error analyzing global pattern: %s\n%s", e, traceback.format_exc())
        return {
            'pattern': 'error',
            'description': "I couldn't analyze the spatial pattern due to a technical issue."
        }

#09_describe_pattern
def get_lisa_clusters(dataset, state_filter=None):
    """Analyze spatial patterns using Local Moran's I and return cluster classifications"""
    try:
        # Set random seed for reproducibility
        np.random.seed(123)

        # Determine which table to use based on state_filter
        table_name = 'county' if state_filter else 'state'

        # Build WHERE clause - simpler approach
        where_clause = f"{dataset} IS NOT NULL"
        if state_filter:
            where_clause += f" AND LOWER(state_name) = LOWER('{state_filter}')"

        # Get geometries and data for the specified dataset
        query = f"""
            SELECT
                {'county_nam as name' if state_filter else '"state_name" as "name"'},
                {dataset} as value,
                ST_AsText(geom) as geometry,
                c_lat, c_lon
            FROM {table_name}
            WHERE {where_clause}
        """
        result = con.execute(query).fetchdf()

        if result.empty:
            return {
                'HH': [],
                'LL': [],
                'HL': [],
                'LH': []
            }

        # Convert to GeoDataFrame
        gdf = gpd.GeoDataFrame(
            result,
            geometry=gpd.GeoSeries.from_wkt(result['geometry'])
        )

        # Create spatial weights matrix based on geography level
        if state_filter:
            # For county level, use Queen contiguity weights
            w = libpysal.weights.Queen.from_dataframe(gdf)
        else:
            # For state level, use distance band weights
            # Extract centroids from the data
            coords = np.array(list(zip(gdf['c_lon'], gdf['c_lat'])))

            # Compute distance matrix
            distance_matrix = squareform(pdist(coords))

            # Find each state's closest neighbor's distance (ignoring self)
            min_distances = np.min(distance_matrix + np.eye(len(gdf)) * 1e6, axis=1)

            # Max nearest-neighbor distance across all states
            max_nn_distance = max(min_distances)

            # Define threshold (20% above max nearest-neighbor distance)
            distance_threshold = max_nn_distance * 1.2

            # Create distance band weights
            w = libpysal.weights.DistanceBand.from_array(
                coords,
                threshold=distance_threshold,
                binary=True
            )

        # Handle islands (locations with no neighbors)
        if not w.islands:
            w.transform = 'r'  # Row-standardize weights
        else:
            # If there are islands, we need to handle them
            logger.warning("%d locations have no neighbors in LISA analysis", len(w.islands))
            knn = libpysal.weights.KNN.from_dataframe(gdf, k=1)
            w = libpysal.weights.util.attach_islands(w, knn)
            w.transform = 'r'

        # Calculate local Moran's I with fixed number of permutations
        moran = Moran_Local(gdf['value'], w, permutations=999)

        # Add LISA statistics to the dataframe
        gdf['LISA_P'] = moran.p_sim

        # Assign cluster categories where p < 0.05
        significant = gdf['LISA_P'] < 0.05

        # Create lists of locations in each category
        hh_locations = gdf[significant & (moran.q == 1)]['name'].tolist()
        lh_locations = gdf[significant & (moran.q == 2)]['name'].tolist()
        ll_locations = gdf[significant & (moran.q == 3)]['name'].tolist()
        hl_locations = gdf[significant & (moran.q == 4)]['name'].tolist()

        return {
            'HH': hh_locations,
            'LL': ll_locations,
            'HL': hl_locations,
            'LH': lh_locations
        }

    except Exception as e:
        logger.error("Error analyzing spatial patterns: %s\n%s", e, traceback.format_exc())
        return {
            'HH': [],
            'LL': [],
            'HL': [],
            'LH': []
        }

def get_gpt_spatial_pattern_summary(lisa_clusters, dataset, state_filter=None):
    """Get a natural language summary of spatial patterns using GPT"""
    try:
        metric_info = get_metric_info(dataset)
        metric_name = metric_info.name

        # Check if we have any significant clusters
        has_clusters = any(len(cluster) > 0 for cluster in lisa_clusters.values())
        if not has_clusters:
            if state_filter:
                return f"There are no statistically significant clusters or outliers of {metric_name} among counties in {state_filter}."
            else:
                return f"There are no statistically significant clusters or outliers of {metric_name} among states."

        # Create description from LISA clusters
        description = []
        location_type = "counties" if state_filter else "states"

        if lisa_clusters['HH']:
            description.append(f"High-High clusters ({location_type} with high {metric_name} surrounded by high-{metric_name} neighbors): {', '.join(lisa_clusters['HH'])}")
        if lisa_clusters['LL']:
            description.append(f"Low-Low clusters ({location_type} with low {metric_name} surrounded by low-{metric_name} neighbors): {', '.join(lisa_clusters['LL'])}")
        if lisa_clusters['HL']:
            description.append(f"High-Low outliers ({location_type} with high {metric_name} surrounded by low-{metric_name} neighbors): {', '.join(lisa_clusters['HL'])}")
        if lisa_clusters['LH']:
            description.append(f"Low-High outliers ({location_type} with low {metric_name} surrounded by high-{metric_name} neighbors): {', '.join(lisa_clusters['LH'])}")

        raw_description = '. '.join(description)

        scope = f"in {state_filter}" if state_filter else "across the United States"
        prompt = f"""
        Summarize the following {metric_name} patterns {scope} in a single, concise paragraph following this structure:
        1. First mention high-value clusters with 1-2 example {location_type}
        2. Then mention low-value clusters with 1-2 example {location_type}
        3. Finally, mention any notable outliers (high values surrounded by low or vice versa)

        Keep the summary brief and focused on the most significant patterns.

        Raw analysis:
        {raw_description}
        """

        response = chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": f"""You are a spatial analysis expert who provides concise summaries for the general public.
                    Focus on the most significant patterns and use clear geographic references.
                    Keep responses to within 50 words and always include example {location_type}.
                    Pick examples that makes the most sense for the metric."""
                },
                {"role": "user", "content": prompt}
            ]
        )

        return response.choices[0].message.content

    except Exception as e:
        logger.error("Error getting GPT summary: %s", e)
        if state_filter:
            return f"I found some patterns in {metric_name} among counties in {state_filter}, but couldn't generate a detailed summary."
        else:
            return f"I found some patterns in {metric_name} across states, but couldn't generate a detailed summary."

#10_find_outliers
def find_outliers(lisa_results, dataset, place_type='states'):
    """Format outlier results from LISA analysis with natural language description (max 3 examples)"""
    try:
        metric_info = get_metric_info(dataset)

        if not (lisa_results['HL'] or lisa_results['LH']):
            return f"No significant outliers found in {metric_info.name}."

        parts = []
        if lisa_results['HL']:
            states = ', '.join(lisa_results['HL'][:3])
            if len(lisa_results['HL']) > 3:
                states
            parts.append(f"{states}, where {metric_info.name} is relatively high compared to its neighbors")

        if lisa_results['LH']:
            states = ', '.join(lisa_results['LH'][:3])
            if len(lisa_results['LH']) > 3:
                states
            parts.append(f"{states}, where {metric_info.name} is relatively low compared to its neighbors")

        if len(parts) == 2:
            return f"Outliers include {place_type} like {parts[0]}. There are also {parts[1]}."
        else:
            return f"Outliers include {place_type} like {parts[0]}."

    except Exception as e:
        logger.error("Error formatting outliers: %s", e)
        return None

#11_compare_urban_rural_heating_fuels
def compare_urban_rural_heating_fuels(state_name=None):
    """Compare urban and rural counties' predominant heating fuel types within a specific state"""
    try:
        # Handle state_name if it's a list or other non-string type
        if state_name:
            if isinstance(state_name, list):
                # Take the first element if it's a list
                state_name = state_name[0] if state_name else None
            # Convert to string to ensure SQL safety
            state_name = str(state_name)

        # Add state filter if provided
        state_filter = f"AND LOWER(state_name) = LOWER('{state_name}')" if state_name else ""

        # Query to get county data with urban/rural classification and predominant fuel
        query = f"""
        SELECT
            rural,  -- 'Rural' or 'Not rural'
            main_fuel,
            COUNT(*) as count
        FROM county
        WHERE rural IS NOT NULL AND main_fuel IS NOT NULL
        {state_filter}
        GROUP BY rural, main_fuel
        ORDER BY rural, main_fuel
        """

        result = con.execute(query).fetchdf()

        if result.empty:
            return f"I couldn't find data on urban and rural counties' heating fuel usage{' in ' + state_name if state_name else ''}."

        # Create a contingency table
        contingency_table = result.pivot(index='rural', columns='main_fuel', values='count').fillna(0)

        # Check if we have both rural and non-rural counties
        if 'Rural' not in contingency_table.index or 'Not rural' not in contingency_table.index:
            return f"I couldn't compare urban and rural counties in {state_name} because there aren't enough counties of both types."

        # Calculate percentages for each fuel type
        urban_total = contingency_table.loc['Not rural'].sum()
        rural_total = contingency_table.loc['Rural'].sum()

        urban_percentages = (contingency_table.loc['Not rural'] / urban_total * 100).round(1)
        rural_percentages = (contingency_table.loc['Rural'] / rural_total * 100).round(1)

        # Prepare the response with the new first sentence
        state_phrase = f" in {state_name}" if state_name else ""
        response = f"Here's a breakdown of predominantly used heating fuels{state_phrase}.\n\n"

        # Add detailed breakdown for urban counties
        urban_breakdown = []
        for fuel_type in contingency_table.columns:
            if urban_percentages[fuel_type] > 0:
                urban_breakdown.append(f"{urban_percentages[fuel_type]}% predominantly use {fuel_type}")

        if urban_breakdown:
            response += f"For urban counties: {', '.join(urban_breakdown)}.\n"

        # Add detailed breakdown for rural counties
        rural_breakdown = []
        for fuel_type in contingency_table.columns:
            if rural_percentages[fuel_type] > 0:
                rural_breakdown.append(f"{rural_percentages[fuel_type]}% predominantly use {fuel_type}")

        if rural_breakdown:
            response += f"For rural counties: {', '.join(rural_breakdown)}."

        return response

    except Exception as e:
        logger.error("Error comparing urban and rural heating fuels: %s", e)
        # Format the state name for error message
        state_display = state_name if isinstance(state_name, str) else str(state_name)
        state_phrase = f" in {state_display}" if state_name else ""
        return f"I couldn't analyze the difference between urban and rural counties{state_phrase} due to a technical issue."

#12_compare_neighbors
def compare_with_neighbors(state, dataset):
    """Compare a state's value with its neighbors' values"""
    try:
        # First get the value and neighbors for the reference state
        query = f"""
            SELECT state_name,
                   COALESCE({dataset}, 0) as value,
                   a_neighbor
            FROM state
            WHERE LOWER(state_name) = LOWER(?)
        """

        ref_result = con.execute(query, [state]).fetchone()
        if not ref_result:
            return {
                'result': f"Could not find state: {state.title()}",
                'state': state.title()
            }

        state_name, state_value, neighbors = ref_result

        # Parse neighbors from the array string
        neighbors = parse_neighbors(neighbors)
        valid_neighbors = [n for n in neighbors if n]  # Filter out None values

        if not valid_neighbors:
            return {
                'result': f"{state_name} has no neighboring states in our database.",
                'state': state_name
            }

        # Get values for all neighbors
        placeholders = ','.join(['?' for _ in valid_neighbors])
        neighbor_query = f"""
            SELECT state_name,
                   COALESCE({dataset}, 0) as value
            FROM state
            WHERE state_name IN ({placeholders})
            ORDER BY value DESC
        """

        neighbor_results = con.execute(neighbor_query, valid_neighbors).fetchall()

        # Get metric information for formatting
        metric_info = get_metric_info(dataset)

        # Format the state's value
        state_value_formatted = metric_info.format_value(state_value)

        # Calculate average of neighbors
        neighbor_values = [r[1] for r in neighbor_results]
        neighbor_avg = sum(neighbor_values) / len(neighbor_values)

        # Determine if state is higher or lower than average
        comparison_to_avg = "higher than" if state_value > neighbor_avg else "lower than"

        # Format neighbor values with properly capitalized state names
        neighbor_details = [f"{r[0]} ({metric_info.format_value(r[1])})" for r in neighbor_results]

        # Create natural language response with properly capitalized state name
        description = '' if dataset in ('ppl_densit', 'state_tot_') else f" {metric_info.get_description()}"
        response = f"{state_name} has {state_value_formatted}{description}, which is {comparison_to_avg} the average of its neighbors. "

        # Add neighbor details
        if len(neighbor_details) > 1:
            response += f"From highest to lowest, its neighbors are {', '.join(neighbor_details[:-1])} and {neighbor_details[-1]}."
        else:
            response += f"Its only neighbor is {neighbor_details[0]}."

        return {
            'result': response,
            'state': state_name
        }

    except Exception as e:
        logger.error("Error comparing with neighbors: %s", e)
        return {
            'result': f"Error comparing {state.title()} with its neighbors",
            'state': state.title()
        }

#13_neighbors
def get_neighbors(state, county=None):
    """Names of the states next to a state, or of the counties next to a county.
    The county list has one neighbor per direction, so it can be incomplete"""
    if county:
        row = con.execute("SELECT neighbors_ FROM county WHERE LOWER(county_nam) = LOWER(?) AND LOWER(state_name) = LOWER(?)",
                          [county, state]).fetchone()
    else:
        row = con.execute("SELECT a_neighbor FROM state WHERE LOWER(state_name) = LOWER(?)", [state]).fetchone()
    return list(dict.fromkeys(name for name in parse_neighbors(row[0]) if name)) if row else []

def connected_states(dataset, size, is_highest=True, start=None):
    """Build a group of connected states with high or low values, adding the best neighbor each time"""
    values = dict(con.execute(f"SELECT state_name, {dataset} FROM state").fetchall())
    best = max if is_highest else min
    group = [start or best(values, key=values.get)]
    while len(group) < size:
        neighbors = {name for state in group for name in get_neighbors(state)} - set(group)
        if not neighbors:
            break
        group.append(best(sorted(neighbors), key=values.get))
    metric_info = get_metric_info(dataset)
    names = [f"{state} ({metric_info.format_value(values[state])})" for state in group]
    return (f"One group of {len(group)} connected states with a {'high' if is_highest else 'low'} {metric_label(dataset)} is "
            f"{', '.join(names[:-1])} and {names[-1]}. I started with {group[0]} and added the "
            f"{'highest' if is_highest else 'lowest'} neighboring state each time.")

def get_state_names():
    """Every state on the map, and whether it has county data"""
    return dict(con.execute("""
        SELECT state_name, state_name IN (SELECT DISTINCT state_name FROM county) FROM state
    """).fetchall())
