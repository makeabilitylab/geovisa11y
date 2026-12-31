"""Turn a question into one structured request, using a single model call.

This only describes what the user asked. question_service.py checks it against the database,
decides which places it covers, and answers it.
"""
import json

from services.openai_client import chat_completion

# Name used by the model: (state column, county column, how to say it)
METRICS = {
    'population_density': ('ppl_densit', 'ppl_densit', 'population density'),
    'population': ('state_tot_', 'county_tot', 'population'),
    'underserved_percent': ('pct_tot_co', 'pct_tot_co', 'underserved population'),
    'no_broadband_percent': ('pct_no_bb_', 'pct_no_bb_', 'people lacking broadband or computer access'),
    'gas_households': ('gas', 'gas', 'households using gas heating'),
    'electricity_households': ('electricit', 'electricit', 'households using electric heating'),
    'oil_households': ('oil', 'oil', 'households using oil heating'),
    'gas_percent': ('pct_gas', 'pct_gas', 'percentage of households using gas heating'),
    'electricity_percent': ('pct_electr', 'pct_electr', 'percentage of households using electric heating'),
    'oil_percent': ('pct_oil', 'pct_oil', 'percentage of households using oil heating'),
}

INTENTS = {
    'navigate': 'Move the map to a place ("go to", "zoom to", "take me to", "show me Ohio").',
    'retrieve': 'The value of any metric in the list below for one or more places, even if it is not the one on the map. '
                '"How many people live in Ohio?" asks for population.',
    'compare': 'Compare a metric between two or more places.',
    'compare_neighbors': 'Compare a metric between one state and its neighbors.',
    'list_neighbors': 'Which states or counties border a place.',
    'extremum': 'The single highest or lowest state or county for a metric. Also when it asks which place is '
                'highest on two metrics at once: list both metrics, and each one is answered.',
    'rank': 'An ordered list of the highest or lowest states or counties. '
            'Also "which states have low X" without a number. Not for where named places rank, '
            'or for which places use a fuel: use other_calculation.',
    'average': 'The mean of a metric.',
    'range': 'The minimum and maximum of a metric across states.',
    'filter': 'States or counties where a metric is above, below or equal to a number given in the question.',
    'similar': 'States with a value close to that of one state.',
    'connected_group': 'A group of a given number of states that all connect, with high or low values. Put the number in limit.',
    'pattern': 'Whether a metric has a spatial pattern, clusters, or hot and cold spots, or a description of it, '
               'across the country or in one state. For a region such as the South, use other_calculation.',
    'outliers': 'Places that stand out from their neighbors.',
    'urban_rural': 'Difference in heating fuel between urban and rural counties.',
    'legend': 'What the colors, dots or outlines on the map mean. Not why there are more of them somewhere.',
    'other_calculation': 'Needs these metrics but none of the operations above fits: a median, total or count, a '
                         'filter against another place\'s value or an average, a filter with several conditions, the rank of '
                         'named places, which places use or mainly use a fuel or something other than it, or a region such as the South.',
    'knowledge': 'An explanation, definition, reason, capital, or the shape of a place ("what does it look like"). Also any fact '
                 'about a city, and whether two things are related, even if one of them is not in the metrics list.',
    'missing_data': 'Asks for values, a ranking or a comparison of something that is not in the metrics list below, '
                    'such as income or age. Never use this for population, which is in the list, '
                    'or for whether or why things are related, which is knowledge.',
    'unsupported_action': 'Asks to change how the map looks, make a new map or layer, or do something else the map can\'t.',
}

MAPS = {
    'ppl_densit': 'population density, shaded by state (metric: population_density)',
    'pct_tot_co': 'underserved population, shaded by state (metric: underserved_percent)',
    'pct_no_bb_': 'people lacking broadband or computer access, shaded by state (metric: no_broadband_percent)',
}
FUEL_MAP = 'home heating fuel, one dot per group of households using gas, electricity or oil'

PROMPT = """You interpret questions for a map of the United States used by screen reader users. Fill in every field. Do not answer the question.

intent:
{intents}

metrics: what the question is about, from this list. Several are allowed.
- If it doesn't name a metric, use the one from the conversation it follows up on, or else the one on the map.
- For heating fuels, use *_households for "how many" and *_percent for a percentage, share, ratio, how common a fuel is, or why one is used more than another.
- For knowledge questions, list the metrics whose values or meaning would help. Leave empty for shapes, capitals and other questions they don't help with.
- "Population" means the number of people. "Population density" is a different metric.

places: only places named in the question, or in the conversation if the question follows up on it ("what about Ohio?" names Ohio).
- Correct typos and spell out abbreviations. Give full state names. Washington DC is the state "District of Columbia".
- For a county, leave out "County" or "Parish", and give the state only if it is mentioned.
- For a city, always give the state, and coordinates when the intent is navigate.
- Never add the focused place here. Use points_to_focus instead.

points_to_focus: true only when words such as "here", "this state", "this county", "it", "its" or "my" mean the place the user has focused. False when no place is mentioned at all.

level: "county" when it asks about counties or this county, "state" when it asks about states, this state, or the whole country, otherwise null.

direction: "lowest" for the lowest, least, fewest or smallest, "highest" for the opposite, otherwise null. Think about the metric: the best broadband access is the lowest no_broadband_percent, and low access is the highest.

limit: how many places a ranking asks for, otherwise null.

condition: the operator and number for a filter, otherwise null. Percentages are 0 to 100. If the limit is another place's value or an average instead of a number in the question, put that in compared_with and use null for the value.

subject: for missing_data, a short name for what is missing, such as "median income". Otherwise null.

standalone_question: the question rewritten so it makes sense alone. Fill in the focused place or the topic of the conversation only where the question depends on it. Leave a general question as it is."""

NULLABLE_STRING = {'type': ['string', 'null']}


def _object(properties, nullable=False):
    return {'type': ['object', 'null'] if nullable else 'object', 'properties': properties,
            'required': list(properties), 'additionalProperties': False}


SCHEMA = _object({
    'standalone_question': {'type': 'string'},
    'metrics': {'type': 'array', 'items': {'type': 'string', 'enum': list(METRICS)}},
    'intent': {'type': 'string', 'enum': list(INTENTS)},
    'places': {'type': 'array', 'items': _object({
        'type': {'type': 'string', 'enum': ['state', 'county', 'city']},
        'name': {'type': 'string'},
        'state': NULLABLE_STRING,
        'longitude': {'type': ['number', 'null']},
        'latitude': {'type': ['number', 'null']},
    })},
    'points_to_focus': {'type': 'boolean'},
    'level': {'type': ['string', 'null'], 'enum': ['state', 'county', None]},
    'direction': {'type': ['string', 'null'], 'enum': ['highest', 'lowest', None]},
    'limit': {'type': ['integer', 'null']},
    'condition': _object({
        'operator': {'type': 'string', 'enum': ['<', '<=', '>', '>=', '=']},
        'value': {'type': ['number', 'null']},
        'compared_with': NULLABLE_STRING,
    }, nullable=True),
    'subject': NULLABLE_STRING,
})

SYSTEM_PROMPT = PROMPT.format(intents='\n'.join(f'- {name}: {meaning}' for name, meaning in INTENTS.items()))


def describe_focus(view):
    states = ' and '.join(view['states'])
    if view['county']:
        return f"{view['county']} County, {states}"
    return states or 'nothing'


def interpret(question, view):
    """Return the fields in SCHEMA for a question. view has dataset, states, county, showing_counties and history."""
    context = [
        f"Map: {MAPS.get(view['dataset'], FUEL_MAP)}",
        f"Focused place: {describe_focus(view)}",
        f"Counties showing: {'yes' if view['showing_counties'] else 'no'}",
    ]
    history = view['history'][-6:]
    if history:
        context.append('Conversation so far:\n' + '\n'.join(str(message)[:500] for message in history))

    response = chat_completion(
        messages=[
            {'role': 'system', 'content': SYSTEM_PROMPT},
            {'role': 'user', 'content': '\n'.join(context) + f'\n\nQuestion: {question}'},
        ],
        temperature=0,
        max_completion_tokens=500,
        response_format={'type': 'json_schema',
                         'json_schema': {'name': 'interpretation', 'strict': True, 'schema': SCHEMA}},
    )
    return json.loads(response.choices[0].message.content)
